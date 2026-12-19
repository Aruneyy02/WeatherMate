"""
APScheduler automation engine backed by SQLite persistence.
Supports One-time, Daily, Weekly, and Custom recurring schedules,
pause/resume/stop/edit/delete lifecycle, timezone & DST handling,
and automatic weather + AI + news email execution.
"""

from datetime import datetime, timedelta, timezone
import os
import threading
from typing import Any, Dict, List, Optional
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from dotenv import load_dotenv

from agent import compute_deterministic_warnings, generate_lifestyle_advice
import database as db
from email_service import (
    ADVANCED_EMAIL_SUBJECT,
    is_valid_email,
    send_advanced_weather_report,
)
from news_service import fetch_latest_news
from weather import fetch_full_weather

SCHEDULE_TYPES = ("One-time", "Daily", "Weekly", "Custom recurring")
REPORT_TYPES = (
    "Today's Weather",
    "Tomorrow's Weather",
    "Weather and Lifestyle Report",
    "Full Weather and AI Advisor Report",
)

_scheduler_lock = threading.RLock()
_scheduler: Optional[BackgroundScheduler] = None


def get_scheduler() -> BackgroundScheduler:
    """Return the singleton BackgroundScheduler instance."""
    global _scheduler
    with _scheduler_lock:
        if _scheduler is None:
            _scheduler = BackgroundScheduler(
                job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300}
            )
        return _scheduler


def start_scheduler() -> BackgroundScheduler:
    """Start APScheduler once and restore all ACTIVE jobs from SQLite."""
    sched = get_scheduler()
    with _scheduler_lock:
        if not sched.running:
            sched.start()
        restore_active_jobs()
    return sched


def shutdown_scheduler() -> None:
    """Gracefully shut down APScheduler."""
    global _scheduler
    with _scheduler_lock:
        if _scheduler is not None and _scheduler.running:
            _scheduler.shutdown(wait=False)
        _scheduler = None


def _parse_schedule_datetime(
    start_date: str, start_time: str, tz_name: str
) -> datetime:
    """Parse date, time, and IANA timezone into an aware datetime."""
    try:
        tz = ZoneInfo((tz_name or "Asia/Kolkata").strip())
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Invalid timezone '{tz_name}'.") from exc

    try:
        naive = datetime.strptime(f"{start_date.strip()} {start_time.strip()}", "%Y-%m-%d %H:%M")
    except ValueError as exc:
        raise ValueError("Invalid date or time format. Use YYYY-MM-DD and HH:MM.") from exc

    return naive.replace(tzinfo=tz)


def _build_trigger(
    schedule_type: str,
    run_dt: datetime,
    tz: ZoneInfo,
    custom_interval_hours: int = 24,
):
    if schedule_type == "One-time":
        return DateTrigger(run_date=run_dt, timezone=tz)
    if schedule_type == "Daily":
        return CronTrigger(hour=run_dt.hour, minute=run_dt.minute, timezone=tz)
    if schedule_type == "Weekly":
        return CronTrigger(
            day_of_week=run_dt.weekday(),
            hour=run_dt.hour,
            minute=run_dt.minute,
            timezone=tz,
        )
    if schedule_type == "Custom recurring":
        hours = max(1, int(custom_interval_hours or 24))
        now_tz = datetime.now(tz)
        effective_start = run_dt if run_dt > now_tz else now_tz + timedelta(minutes=1)
        return IntervalTrigger(hours=hours, start_date=effective_start, timezone=tz)
    raise ValueError(f"Unsupported schedule type: {schedule_type}")


def _register_apscheduler_job(job_row: Dict[str, Any]) -> Optional[str]:
    """Register or replace an APScheduler job for a database row, returning next_run ISO."""
    sched = get_scheduler()
    if not sched.running:
        sched.start()

    tz = ZoneInfo(job_row["timezone"])
    run_dt = _parse_schedule_datetime(
        job_row["start_date"], job_row["start_time"], job_row["timezone"]
    )
    now_tz = datetime.now(tz)

    if job_row["schedule_type"] == "One-time" and run_dt <= now_tz:
        raise ValueError("One-time schedule date and time must be in the future.")

    trigger = _build_trigger(
        job_row["schedule_type"],
        run_dt,
        tz,
        int(job_row.get("custom_interval_hours") or 24),
    )

    ap_job = sched.add_job(
        execute_automation_job,
        trigger=trigger,
        args=[job_row["job_id"]],
        id=job_row["job_id"],
        name=job_row["name"],
        replace_existing=True,
    )
    next_run = ap_job.next_run_time.isoformat() if ap_job.next_run_time else None
    db.update_automation_job(job_row["job_id"], {"next_execution": next_run})
    return next_run


def _remove_apscheduler_job(job_id: str) -> None:
    sched = get_scheduler()
    if sched.get_job(job_id) is not None:
        sched.remove_job(job_id)


def restore_active_jobs() -> None:
    """Restore all ACTIVE jobs from SQLite on application startup."""
    jobs = db.list_automation_jobs()
    for job in jobs:
        if job["status"] != "ACTIVE":
            continue
        try:
            _register_apscheduler_job(job)
        except ValueError as exc:
            # e.g. One-time job whose scheduled time passed while server was offline
            db.update_automation_job(
                job["job_id"],
                {
                    "status": "FAILED",
                    "next_execution": None,
                    "last_error": f"Missed scheduled execution while app was offline: {exc}",
                },
            )


def execute_automation_job(job_id: str) -> Dict[str, Any]:
    """
    Execute a scheduled weather + lifestyle + news email automation job.
    Marks COMPLETED (one-time) only after SMTP succeeds, or FAILED on error.
    """
    job = db.get_automation_job(job_id)
    if not job:
        return {"success": False, "error": "Automation job not found."}
    if job["status"] in ("PAUSED", "STOPPED"):
        return {"success": False, "error": f"Job is {job['status']}."}

    actual_time = datetime.now(timezone.utc).isoformat()
    weather_res = fetch_full_weather(job["latitude"], job["longitude"], use_cache_on_error=False)
    if weather_res["error"] or not weather_res["data"]:
        err = weather_res["error"] or "Failed to fetch Open-Meteo weather data."
        db.update_automation_job(
            job_id,
            {"status": "FAILED", "last_execution": actual_time, "last_error": err},
        )
        db.record_execution_history(
            {
                "job_id": job_id,
                "automation_name": job["name"],
                "scheduled_time": job.get("next_execution") or f"{job['start_date']} {job['start_time']}",
                "actual_execution_time": actual_time,
                "location_name": job["location_name"],
                "recipient_email": job["recipient_email"],
                "email_subject": ADVANCED_EMAIL_SUBJECT,
                "delivery_result": "FAILED",
                "error_message": err,
                "report_summary": "Weather retrieval failed.",
            }
        )
        return {"success": False, "error": err}

    full_weather = weather_res["data"]
    current = full_weather.get("current") or {}
    det_warnings = compute_deterministic_warnings(current)

    advice = None
    if job["report_type"] in (
        "Weather and Lifestyle Report",
        "Full Weather and AI Advisor Report",
    ):
        model_name = db.get_setting("groq_model")
        ai_res = generate_lifestyle_advice(job["location_name"], full_weather, model_name=model_name)
        advice = ai_res.get("advice")

    news_data = fetch_latest_news(limit_per_category=2)

    send_res = send_advanced_weather_report(
        recipient_email=job["recipient_email"],
        location_name=job["location_name"],
        full_weather=full_weather,
        advice=advice,
        deterministic_warnings=det_warnings,
        news_data=news_data,
        report_type=job["report_type"],
    )

    if send_res["success"]:
        sched = get_scheduler()
        ap_job = sched.get_job(job_id)
        next_run = ap_job.next_run_time.isoformat() if (ap_job and ap_job.next_run_time) else None
        new_status = "COMPLETED" if job["schedule_type"] == "One-time" else "ACTIVE"
        db.update_automation_job(
            job_id,
            {
                "status": new_status,
                "last_execution": actual_time,
                "next_execution": None if new_status == "COMPLETED" else next_run,
                "last_error": None,
            },
        )
        db.record_execution_history(
            {
                "job_id": job_id,
                "automation_name": job["name"],
                "scheduled_time": job.get("next_execution") or f"{job['start_date']} {job['start_time']}",
                "actual_execution_time": actual_time,
                "location_name": job["location_name"],
                "recipient_email": job["recipient_email"],
                "email_subject": ADVANCED_EMAIL_SUBJECT,
                "delivery_result": "SUCCESS",
                "error_message": "",
                "report_summary": f"{job['report_type']} ({current.get('condition', 'Weather')}, {current.get('temperature_c', 'N/A')}°C)",
            }
        )
        return {"success": True, "message": send_res["message"]}

    err_msg = send_res.get("message") or "Email delivery failed."
    db.update_automation_job(
        job_id,
        {
            "status": "FAILED",
            "last_execution": actual_time,
            "last_error": err_msg,
        },
    )
    db.record_execution_history(
        {
            "job_id": job_id,
            "automation_name": job["name"],
            "scheduled_time": job.get("next_execution") or f"{job['start_date']} {job['start_time']}",
            "actual_execution_time": actual_time,
            "location_name": job["location_name"],
            "recipient_email": job["recipient_email"],
            "email_subject": ADVANCED_EMAIL_SUBJECT,
            "delivery_result": "FAILED",
            "error_message": err_msg,
            "report_summary": "Email delivery failed.",
        }
    )
    return {"success": False, "error": err_msg}


def _validate_job_inputs(payload: Dict[str, Any]) -> Dict[str, Any]:
    name = (payload.get("name") or "").strip()
    if not name:
        raise ValueError("Automation name is required.")

    location_name = (payload.get("location_name") or "").strip()
    if not location_name:
        raise ValueError("Selected location is required.")

    try:
        lat = float(payload["latitude"])
        lon = float(payload["longitude"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Valid location coordinates are required.") from exc

    recipient = (payload.get("recipient_email") or "").strip()
    if not is_valid_email(recipient):
        raise ValueError("Please enter a valid recipient email address.")
    if not db.is_email_authorized(recipient):
        raise ValueError("Recipient email must be in the authorized emails list.")

    load_dotenv(override=False)
    if not (os.getenv("EMAIL_ADDRESS") or "").strip() or not (os.getenv("EMAIL_APP_PASSWORD") or "").strip():
        raise ValueError("Gmail sender credentials must be configured before scheduling.")

    schedule_type = (payload.get("schedule_type") or "").strip()
    if schedule_type not in SCHEDULE_TYPES:
        raise ValueError("Invalid schedule type.")

    report_type = (payload.get("report_type") or "").strip()
    if report_type not in REPORT_TYPES:
        raise ValueError("Invalid report type.")

    tz_name = (payload.get("timezone") or "Asia/Kolkata").strip()
    start_date = (payload.get("start_date") or "").strip()
    start_time = (payload.get("start_time") or "").strip()
    run_dt = _parse_schedule_datetime(start_date, start_time, tz_name)

    if schedule_type == "One-time" and run_dt <= datetime.now(ZoneInfo(tz_name)):
        raise ValueError("One-time schedule date and time must be in the future.")

    interval_hours = int(payload.get("custom_interval_hours") or 24)
    if schedule_type == "Custom recurring" and interval_hours < 1:
        raise ValueError("Custom recurring interval must be at least 1 hour.")

    return {
        "name": name,
        "location_name": location_name,
        "latitude": lat,
        "longitude": lon,
        "recipient_email": recipient,
        "start_date": start_date,
        "start_time": start_time,
        "timezone": tz_name,
        "schedule_type": schedule_type,
        "custom_interval_hours": interval_hours,
        "report_type": report_type,
    }


def save_automation(payload: Dict[str, Any]) -> Dict[str, Any]:
    validated = _validate_job_inputs(payload)
    job_id = f"wm_{uuid.uuid4().hex[:12]}"
    validated["job_id"] = job_id
    validated["status"] = "ACTIVE"
    created = db.create_automation_job(validated)
    try:
        next_run = _register_apscheduler_job(created)
        created["next_execution"] = next_run
    except Exception as exc:
        db.delete_automation_job(job_id)
        raise ValueError(f"Failed to register scheduler job: {exc}") from exc
    return db.get_automation_job(job_id) or created


def pause_automation(job_id: str) -> Dict[str, Any]:
    job = db.get_automation_job(job_id)
    if not job:
        raise ValueError("Automation job not found.")
    _remove_apscheduler_job(job_id)
    return db.update_automation_job(
        job_id, {"status": "PAUSED", "next_execution": None}
    )


def resume_automation(job_id: str) -> Dict[str, Any]:
    job = db.get_automation_job(job_id)
    if not job:
        raise ValueError("Automation job not found.")
    if job["status"] == "COMPLETED":
        raise ValueError("Completed one-time automations cannot be resumed; edit or create a new schedule.")
    _register_apscheduler_job(job)
    return db.update_automation_job(job_id, {"status": "ACTIVE", "last_error": None})


def stop_automation(job_id: str) -> Dict[str, Any]:
    job = db.get_automation_job(job_id)
    if not job:
        raise ValueError("Automation job not found.")
    _remove_apscheduler_job(job_id)
    return db.update_automation_job(
        job_id, {"status": "STOPPED", "next_execution": None}
    )


def edit_automation(job_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    existing = db.get_automation_job(job_id)
    if not existing:
        raise ValueError("Automation job not found.")
    validated = _validate_job_inputs(payload)
    updated = db.update_automation_job(job_id, validated)
    if existing["status"] == "ACTIVE":
        _register_apscheduler_job(updated)
    return db.get_automation_job(job_id) or updated


def delete_automation(job_id: str) -> bool:
    existing = db.get_automation_job(job_id)
    if not existing:
        raise ValueError("Automation job not found.")
    _remove_apscheduler_job(job_id)
    return db.delete_automation_job(job_id)


def get_next_scheduled_summary() -> Optional[Dict[str, Any]]:
    """Return the earliest upcoming ACTIVE automation job."""
    jobs = [j for j in db.list_automation_jobs() if j["status"] == "ACTIVE" and j.get("next_execution")]
    if not jobs:
        return None
    jobs.sort(key=lambda j: j["next_execution"])
    return jobs[0]
