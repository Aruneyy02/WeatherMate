"""
WeatherMate AI – Smart Weather, Lifestyle & Email Automation Platform
Flask backend, REST API, CSRF protection, and APScheduler lifecycle.
Run with: python app.py
"""

from datetime import datetime
import os
import secrets
from typing import Any, Dict
from zoneinfo import ZoneInfo, available_timezones

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, session

from agent import (
    DEFAULT_MODEL,
    compute_deterministic_warnings,
    generate_chat_response,
    generate_lifestyle_advice,
    generate_recommendations,
    mask_secret,
    save_env_vars,
    test_groq_connection,
)
import database as db
from email_service import (
    is_valid_email,
    send_advanced_weather_report,
    test_gmail_connection,
)
from news_service import fetch_latest_news
import scheduler_service as sched
from weather import fetch_full_weather, reverse_geocode_details, search_city

load_dotenv(override=False)


def create_app(start_scheduler_on_boot: bool = True) -> Flask:
    app = Flask(__name__)
    app.secret_key = (
        os.getenv("FLASK_SECRET_KEY")
        or os.urandom(32).hex()
    )
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    db.init_db()
    if start_scheduler_on_boot and (
        not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true"
    ):
        sched.start_scheduler()

    def _get_csrf_token() -> str:
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_hex(32)
        return session["csrf_token"]

    @app.before_request
    def _verify_csrf() -> Any:
        if app.config.get("TESTING") and request.headers.get("X-Skip-CSRF") == "1":
            return None
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
            expected = session.get("csrf_token") or ""
            if not expected or not secrets.compare_digest(sent, expected):
                return jsonify({"error": "Invalid or missing CSRF token. Refresh the page and try again."}), 403
        return None

    def _safe_status_payload() -> Dict[str, Any]:
        """Return masked connection statuses without ever exposing secrets."""
        load_dotenv(override=False)
        gmail_addr = (os.getenv("EMAIL_ADDRESS") or "").strip()
        gmail_pass = (os.getenv("EMAIL_APP_PASSWORD") or "").strip()
        groq_key = (os.getenv("GROQ_API_KEY") or "").strip()
        groq_model = db.get_setting("groq_model") or os.getenv("GROQ_MODEL") or DEFAULT_MODEL
        default_tz = db.get_setting("default_timezone") or "Asia/Kolkata"

        active_loc = db.get_active_location()
        saved_locs = db.list_saved_locations()
        auth_emails = db.list_authorized_emails()
        jobs = db.list_automation_jobs()
        active_jobs = [j for j in jobs if j["status"] == "ACTIVE"]
        next_job = sched.get_next_scheduled_summary()

        gmail_configured = bool(gmail_addr and gmail_pass)
        groq_configured = bool(groq_key)
        gmail_status = (
            db.get_setting("gmail_connection_status") or "Configured"
            if gmail_configured
            else "Not Configured"
        )
        groq_status = (
            db.get_setting("groq_connection_status") or "Configured"
            if groq_configured
            else "Not Configured"
        )

        return {
            "gmail": {
                "configured": gmail_configured,
                "status": gmail_status,
                "masked_address": mask_secret(gmail_addr) if gmail_addr else "Not configured",
                "has_app_password": bool(gmail_pass),
            },
            "groq": {
                "configured": groq_configured,
                "status": groq_status,
                "masked_key": mask_secret(groq_key, 4) if groq_key else "Not configured",
                "model": groq_model,
            },
            "automation": {
                "scheduler_running": sched.get_scheduler().running,
                "active_count": len(active_jobs),
                "total_count": len(jobs),
                "next_scheduled": next_job,
            },
            "active_location": active_loc,
            "saved_locations": saved_locs,
            "authorized_emails": auth_emails,
            "primary_recipient": db.get_primary_authorized_email(),
            "default_timezone": default_tz,
        }

    @app.route("/")
    def index():
        return render_template("index.html", csrf_token=_get_csrf_token())

    @app.route("/api/overview", methods=["GET"])
    def api_overview():
        status = _safe_status_payload()
        weather_res = None
        if status["active_location"]:
            loc = status["active_location"]
            weather_res = fetch_full_weather(loc["latitude"], loc["longitude"])
            if weather_res.get("data") and weather_res["data"].get("current"):
                weather_res["deterministic_warnings"] = compute_deterministic_warnings(
                    weather_res["data"]["current"]
                )
        return jsonify({"status": status, "weather": weather_res})

    @app.route("/api/weather", methods=["GET"])
    def api_weather():
        loc = db.get_active_location()
        lat = request.args.get("lat", type=float)
        lon = request.args.get("lon", type=float)
        if lat is None or lon is None:
            if not loc:
                return jsonify({"error": "No active location selected."}), 400
            lat, lon = loc["latitude"], loc["longitude"]
        res = fetch_full_weather(lat, lon)
        if res.get("data") and res["data"].get("current"):
            res["deterministic_warnings"] = compute_deterministic_warnings(res["data"]["current"])
        return jsonify(res)

    # --- Location APIs ---
    @app.route("/api/location/search", methods=["POST"])
    def api_location_search():
        data = request.get_json(silent=True) or {}
        query = (data.get("city") or "").strip()
        return jsonify(search_city(query, count=6))

    @app.route("/api/location/reverse", methods=["POST"])
    def api_location_reverse():
        data = request.get_json(silent=True) or {}
        try:
            lat = float(data["latitude"])
            lon = float(data["longitude"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "Invalid latitude or longitude."}), 400
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return jsonify({"error": "Coordinates out of range."}), 400
        details = reverse_geocode_details(lat, lon)
        weather_res = fetch_full_weather(lat, lon)
        tz_name = (
            (weather_res.get("data") or {}).get("current", {}).get("timezone")
            or db.get_setting("default_timezone")
            or "Asia/Kolkata"
        )
        return jsonify(
            {
                "location": {
                    **details,
                    "latitude": lat,
                    "longitude": lon,
                    "timezone": tz_name,
                    "location_mode": "automatic",
                },
                "weather": weather_res,
            }
        )

    @app.route("/api/location/save", methods=["POST"])
    def api_location_save():
        data = request.get_json(silent=True) or {}
        try:
            lat = float(data["latitude"])
            lon = float(data["longitude"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "Valid latitude and longitude are required."}), 400

        city = (data.get("city") or data.get("name") or "").strip()
        display_name = (data.get("display_name") or city).strip()
        if not city or not display_name:
            return jsonify({"error": "Location name is required."}), 400

        tz_name = (data.get("timezone") or "").strip()
        if not tz_name:
            w = fetch_full_weather(lat, lon)
            tz_name = (w.get("data") or {}).get("current", {}).get("timezone") or "Asia/Kolkata"

        saved = db.save_location(
            city=city,
            state=(data.get("state") or data.get("admin1") or "").strip(),
            country=(data.get("country") or "").strip(),
            display_name=display_name,
            latitude=lat,
            longitude=lon,
            timezone_name=tz_name,
            location_mode=(data.get("location_mode") or "manual").strip(),
            set_active=True,
        )
        return jsonify({"location": saved, "saved_locations": db.list_saved_locations()})

    @app.route("/api/location/activate/<int:location_id>", methods=["POST"])
    def api_location_activate(location_id: int):
        loc = db.activate_location(location_id)
        if not loc:
            return jsonify({"error": "Location not found."}), 404
        return jsonify({"location": loc, "saved_locations": db.list_saved_locations()})

    # --- AI & Lifestyle APIs ---
    @app.route("/api/ai/assistant", methods=["POST"])
    def api_ai_assistant():
        loc = db.get_active_location()
        if not loc:
            return jsonify({"error": "Select a location first."}), 400
        weather_res = fetch_full_weather(loc["latitude"], loc["longitude"])
        if not weather_res.get("data"):
            return jsonify({"error": weather_res.get("error") or "Weather unavailable."}), 502
        current = weather_res["data"]["current"]
        rec_res = generate_recommendations(loc["display_name"], current)
        return jsonify(rec_res)

    @app.route("/api/ai/lifestyle", methods=["POST"])
    def api_ai_lifestyle():
        loc = db.get_active_location()
        if not loc:
            return jsonify({"error": "Select a location first."}), 400
        weather_res = fetch_full_weather(loc["latitude"], loc["longitude"])
        if not weather_res.get("data"):
            return jsonify({"error": weather_res.get("error") or "Weather unavailable."}), 502
        model_name = db.get_setting("groq_model") or os.getenv("GROQ_MODEL") or DEFAULT_MODEL
        advice_res = generate_lifestyle_advice(
            loc["display_name"], weather_res["data"], model_name=model_name
        )
        advice_res["weather"] = weather_res["data"]
        advice_res["is_cached"] = weather_res.get("is_cached", False)
        advice_res["location_name"] = loc["display_name"]
        advice_res["last_updated"] = datetime.now(ZoneInfo("Asia/Kolkata")).strftime(
            "%Y-%m-%d %H:%M:%S IST"
        )
        return jsonify(advice_res)

    @app.route("/api/ai/chat", methods=["POST"])
    def api_ai_chat():
        data = request.get_json(silent=True) or {}
        message = (data.get("message") or "").strip()
        if not message:
            return jsonify({"error": "Enter a message."}), 400
        history = data.get("history") if isinstance(data.get("history"), list) else []
        loc = db.get_active_location()
        weather_res = fetch_full_weather(
            loc["latitude"], loc["longitude"], use_cache_on_error=False
        ) if loc else {"data": None, "error": "No active location selected."}
        weather_payload = {
            "available": bool(weather_res.get("data")),
            "location": loc.get("display_name") if loc else None,
            "weather": weather_res.get("data"),
            "error": weather_res.get("error"),
        }
        result = generate_chat_response(message, weather_payload, history)
        code = 200 if result.get("success") else 502
        return jsonify(result), code

    # --- Gmail Config & Email APIs ---
    @app.route("/api/config/gmail/save", methods=["POST"])
    def api_gmail_save():
        data = request.get_json(silent=True) or {}
        sender = (data.get("sender_email") or "").strip()
        app_pw = (data.get("app_password") or "").strip().replace(" ", "")
        recipient = (data.get("recipient_email") or "").strip()

        if not sender and not app_pw and not recipient:
            return jsonify({"error": "Enter a Gmail address, App Password, or recipient email to save."}), 400
        if sender and (
            "\n" in sender
            or "\r" in sender
            or not is_valid_email(sender)
            or not sender.lower().endswith("@gmail.com")
        ):
            return jsonify({"error": "Please enter a valid Gmail address."}), 400
        if app_pw and ("\n" in app_pw or "\r" in app_pw or "*" in app_pw or len(app_pw) != 16):
            return jsonify({"error": "Google App Password must be 16 characters (spaces ignored)."}), 400

        updates: Dict[str, str] = {}
        if sender:
            updates["EMAIL_ADDRESS"] = sender
        if app_pw:
            updates["EMAIL_APP_PASSWORD"] = app_pw
        if updates:
            save_env_vars(updates)
            db.set_setting("gmail_connection_status", "Configured")

        if recipient:
            if not is_valid_email(recipient):
                return jsonify({"error": "Please enter a valid authorized recipient email."}), 400
            db.add_authorized_email(recipient, label="Primary", make_primary=True)

        return jsonify({"message": "Gmail configuration saved securely.", "status": _safe_status_payload()})

    @app.route("/api/config/gmail/authorized", methods=["POST"])
    def api_authorized_email_add():
        data = request.get_json(silent=True) or {}
        email = (data.get("email") or "").strip()
        label = (data.get("label") or "").strip()
        make_primary = bool(data.get("is_primary"))
        if not is_valid_email(email):
            return jsonify({"error": "Please enter a valid email address."}), 400
        added = db.add_authorized_email(email, label=label, make_primary=make_primary)
        return jsonify({"authorized_email": added, "authorized_emails": db.list_authorized_emails()})

    @app.route("/api/config/gmail/authorized/<int:email_id>", methods=["DELETE"])
    def api_authorized_email_delete(email_id: int):
        if not db.remove_authorized_email(email_id):
            return jsonify({"error": "Authorized email not found."}), 404
        return jsonify({"authorized_emails": db.list_authorized_emails()})

    @app.route("/api/config/gmail/test", methods=["POST"])
    def api_gmail_test():
        data = request.get_json(silent=True) or {}
        send_test_email = bool(data.get("send_test_email"))
        recipient = (data.get("recipient_email") or db.get_primary_authorized_email() or "").strip()
        if not send_test_email:
            recipient = ""
        res = test_gmail_connection(recipient, send_test_email=bool(send_test_email))
        db.set_setting("gmail_connection_status", res.get("status") or "Gmail connection failed")
        res["app_status"] = _safe_status_payload()
        code = 200 if res["success"] else 400
        return jsonify(res), code

    @app.route("/api/email/send-now", methods=["POST"])
    def api_email_send_now():
        data = request.get_json(silent=True) or {}
        recipient = (data.get("recipient_email") or db.get_primary_authorized_email() or "").strip()
        report_type = (data.get("report_type") or "Full Weather and AI Advisor Report").strip()
        loc = db.get_active_location()
        if not loc:
            return jsonify({"error": "Please select an active location first."}), 400

        weather_res = fetch_full_weather(loc["latitude"], loc["longitude"], use_cache_on_error=False)
        if not weather_res.get("data"):
            return jsonify({"error": weather_res.get("error") or "Live weather unavailable. Email not sent."}), 502

        full_weather = weather_res["data"]
        det_warnings = compute_deterministic_warnings(full_weather["current"])
        model_name = db.get_setting("groq_model") or os.getenv("GROQ_MODEL") or DEFAULT_MODEL
        ai_res = generate_lifestyle_advice(loc["display_name"], full_weather, model_name=model_name)
        news_data = fetch_latest_news(limit_per_category=2)

        send_res = send_advanced_weather_report(
            recipient_email=recipient,
            location_name=loc["display_name"],
            full_weather=full_weather,
            advice=ai_res.get("advice"),
            deterministic_warnings=det_warnings,
            news_data=news_data,
            report_type=report_type,
        )
        code = 200 if send_res["success"] else 400
        return jsonify(send_res), code

    # --- Groq Config APIs ---
    @app.route("/api/config/groq/save", methods=["POST"])
    def api_groq_save():
        data = request.get_json(silent=True) or {}
        api_key = (data.get("api_key") or "").strip()
        model_name = (data.get("model") or "").strip()

        if not api_key and not model_name:
            return jsonify({"error": "Enter a Groq API Key or model name to save."}), 400

        if api_key:
            if any(ch.isspace() for ch in api_key) or "*" in api_key or len(api_key) < 10:
                return jsonify({"error": "Please enter a valid Groq API Key (without spaces or masking characters)."}), 400
            save_env_vars({"GROQ_API_KEY": api_key})
            db.set_setting("groq_connection_status", "Configured")
        if model_name:
            if "\n" in model_name or "\r" in model_name:
                return jsonify({"error": "Invalid Groq model name."}), 400
            save_env_vars({"GROQ_MODEL": model_name})
            db.set_setting("groq_model", model_name)

        return jsonify({"message": "Groq configuration saved securely.", "status": _safe_status_payload()})

    @app.route("/api/config/groq/test", methods=["POST"])
    def api_groq_test():
        data = request.get_json(silent=True) or {}
        model_name = (
            data.get("model")
            or db.get_setting("groq_model")
            or os.getenv("GROQ_MODEL")
            or DEFAULT_MODEL
        ).strip()
        res = test_groq_connection(model_name=model_name)
        db.set_setting("groq_connection_status", res.get("status") or "Connection Failed")
        res["app_status"] = _safe_status_payload()
        code = 200 if res["success"] else 400
        return jsonify(res), code

    # --- News API ---
    @app.route("/api/news", methods=["GET"])
    def api_news():
        return jsonify(fetch_latest_news(limit_per_category=2))

    # --- Scheduler APIs ---
    @app.route("/api/scheduler/jobs", methods=["GET"])
    def api_scheduler_list():
        return jsonify(
            {
                "jobs": db.list_automation_jobs(),
                "schedule_types": list(sched.SCHEDULE_TYPES),
                "report_types": list(sched.REPORT_TYPES),
                "next_scheduled": sched.get_next_scheduled_summary(),
            }
        )

    @app.route("/api/scheduler/jobs", methods=["POST"])
    def api_scheduler_create():
        data = request.get_json(silent=True) or {}
        try:
            created = sched.save_automation(data)
            return jsonify({"job": created, "message": "Automation scheduled successfully."}), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/scheduler/jobs/<job_id>", methods=["PUT"])
    def api_scheduler_edit(job_id: str):
        data = request.get_json(silent=True) or {}
        try:
            updated = sched.edit_automation(job_id, data)
            return jsonify({"job": updated, "message": "Automation updated successfully."})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/scheduler/jobs/<job_id>/pause", methods=["POST"])
    def api_scheduler_pause(job_id: str):
        try:
            updated = sched.pause_automation(job_id)
            return jsonify({"job": updated, "message": "Automation paused."})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/scheduler/jobs/<job_id>/resume", methods=["POST"])
    def api_scheduler_resume(job_id: str):
        try:
            updated = sched.resume_automation(job_id)
            return jsonify({"job": updated, "message": "Automation resumed."})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/scheduler/jobs/<job_id>/stop", methods=["POST"])
    def api_scheduler_stop(job_id: str):
        try:
            updated = sched.stop_automation(job_id)
            return jsonify({"job": updated, "message": "Automation stopped."})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/scheduler/jobs/<job_id>", methods=["DELETE"])
    def api_scheduler_delete(job_id: str):
        try:
            sched.delete_automation(job_id)
            return jsonify({"message": "Automation deleted. Historical logs preserved."})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    # --- Activity History & Settings APIs ---
    @app.route("/api/history", methods=["GET"])
    def api_history():
        filter_mode = (request.args.get("filter") or "all").lower()
        executions = db.list_execution_history(
            filter_mode if filter_mode in ("successful", "failed") else "all"
        )
        upcoming = [
            j
            for j in db.list_automation_jobs()
            if j["status"] == "ACTIVE" and j.get("next_execution")
        ]
        emails = db.list_email_delivery_history()
        return jsonify(
            {
                "executions": executions,
                "upcoming": upcoming,
                "email_deliveries": emails,
            }
        )

    @app.route("/api/settings", methods=["POST"])
    def api_settings_save():
        data = request.get_json(silent=True) or {}
        tz_name = (data.get("default_timezone") or "").strip()
        if tz_name:
            if tz_name not in available_timezones():
                return jsonify({"error": f"Invalid timezone: {tz_name}"}), 400
            db.set_setting("default_timezone", tz_name)
        return jsonify({"message": "Settings updated.", "status": _safe_status_payload()})

    return app


if __name__ == "__main__":
    application = create_app(start_scheduler_on_boot=True)
    port = int(os.getenv("PORT", "5000"))
    # use_reloader=False ensures APScheduler starts only once (prevents duplicate emails)
    application.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)
