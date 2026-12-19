"""
SQLite database layer for WeatherMate AI.
Preserves existing records, performs safe schema migrations,
and never stores secret API keys or App Passwords.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
import sqlite3
from typing import Any, Dict, Iterator, List, Optional

DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "weathermate.db")


def get_db_path() -> str:
    return os.environ.get("WEATHERMATE_DB_PATH", DEFAULT_DB_PATH)


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(get_db_path(), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    """Create tables safely if they do not exist (preserving existing data)."""
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS authorized_emails (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                label TEXT DEFAULT '',
                is_primary INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS location_settings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city TEXT NOT NULL,
                state TEXT DEFAULT '',
                country TEXT DEFAULT '',
                display_name TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                timezone TEXT DEFAULT 'Asia/Kolkata',
                location_mode TEXT NOT NULL DEFAULT 'manual',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS application_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS automation_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                location_name TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                recipient_email TEXT NOT NULL,
                start_date TEXT NOT NULL,
                start_time TEXT NOT NULL,
                timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
                schedule_type TEXT NOT NULL,
                custom_interval_hours INTEGER DEFAULT 24,
                report_type TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                next_execution TEXT DEFAULT NULL,
                last_execution TEXT DEFAULT NULL,
                last_error TEXT DEFAULT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS automation_execution_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                automation_name TEXT NOT NULL,
                scheduled_time TEXT DEFAULT '',
                actual_execution_time TEXT NOT NULL,
                location_name TEXT NOT NULL,
                recipient_email TEXT NOT NULL,
                email_subject TEXT NOT NULL,
                delivery_result TEXT NOT NULL,
                error_message TEXT DEFAULT '',
                report_summary TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS email_delivery_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipient_email TEXT NOT NULL,
                subject TEXT NOT NULL,
                report_type TEXT NOT NULL,
                location_name TEXT NOT NULL,
                delivery_status TEXT NOT NULL,
                error_message TEXT DEFAULT '',
                sent_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS weather_cache (
                location_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                cached_at TEXT NOT NULL
            );
            """
        )

        # Seed default non-secret application settings if missing
        defaults = {
            "groq_model": os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
            "default_timezone": "Asia/Kolkata",
        }
        now = _utc_now_iso()
        for k, v in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO application_settings (key, value, updated_at) VALUES (?, ?, ?)",
                (k, v, now),
            )


# --- Application Settings (non-secret only) ---

def get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT value FROM application_settings WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO application_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, value, now),
        )


# --- Authorized Emails ---

def list_authorized_emails() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, email, label, is_primary, created_at FROM authorized_emails ORDER BY is_primary DESC, id ASC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_primary_authorized_email() -> Optional[str]:
    emails = list_authorized_emails()
    return emails[0]["email"] if emails else None


def is_email_authorized(email: str) -> bool:
    target = (email or "").strip().lower()
    if not target:
        return False
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM authorized_emails WHERE LOWER(email) = ?", (target,)
        ).fetchone()
        return row is not None


def add_authorized_email(email: str, label: str = "", make_primary: bool = False) -> Dict[str, Any]:
    cleaned = (email or "").strip()
    now = _utc_now_iso()
    with get_connection() as conn:
        existing_count = conn.execute("SELECT COUNT(*) FROM authorized_emails").fetchone()[0]
        primary_flag = 1 if (make_primary or existing_count == 0) else 0
        if primary_flag:
            conn.execute("UPDATE authorized_emails SET is_primary = 0")
        conn.execute(
            """
            INSERT INTO authorized_emails (email, label, is_primary, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(email) DO UPDATE SET
                label = COALESCE(NULLIF(excluded.label, ''), authorized_emails.label),
                is_primary = CASE WHEN excluded.is_primary = 1 THEN 1 ELSE authorized_emails.is_primary END
            """,
            (cleaned, label.strip(), primary_flag, now),
        )
        row = conn.execute(
            "SELECT id, email, label, is_primary, created_at FROM authorized_emails WHERE LOWER(email) = LOWER(?)",
            (cleaned,),
        ).fetchone()
        return dict(row)


def remove_authorized_email(email_id: int) -> bool:
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM authorized_emails WHERE id = ?", (email_id,))
        return cur.rowcount > 0


# --- Location Settings ---

def get_active_location() -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM location_settings WHERE is_active = 1 ORDER BY updated_at DESC, id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None


def list_saved_locations() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM location_settings ORDER BY is_active DESC, updated_at DESC, id DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def save_location(
    city: str,
    state: str,
    country: str,
    display_name: str,
    latitude: float,
    longitude: float,
    timezone_name: str = "Asia/Kolkata",
    location_mode: str = "manual",
    set_active: bool = True,
) -> Dict[str, Any]:
    now = _utc_now_iso()
    with get_connection() as conn:
        if set_active:
            conn.execute("UPDATE location_settings SET is_active = 0")
        cur = conn.execute(
            """
            INSERT INTO location_settings
            (city, state, country, display_name, latitude, longitude, timezone, location_mode, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                city,
                state or "",
                country or "",
                display_name,
                float(latitude),
                float(longitude),
                timezone_name or "Asia/Kolkata",
                location_mode,
                1 if set_active else 0,
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM location_settings WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return dict(row)


def activate_location(location_id: int) -> Optional[Dict[str, Any]]:
    now = _utc_now_iso()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM location_settings WHERE id = ?", (location_id,)
        ).fetchone()
        if not row:
            return None
        conn.execute("UPDATE location_settings SET is_active = 0")
        conn.execute(
            "UPDATE location_settings SET is_active = 1, updated_at = ? WHERE id = ?",
            (now, location_id),
        )
        updated = conn.execute(
            "SELECT * FROM location_settings WHERE id = ?", (location_id,)
        ).fetchone()
        return dict(updated)


# --- Weather Cache ---

def save_weather_cache(lat: float, lon: float, payload: Dict[str, Any]) -> None:
    key = f"{round(lat, 3)}:{round(lon, 3)}"
    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO weather_cache (location_key, payload_json, cached_at)
            VALUES (?, ?, ?)
            ON CONFLICT(location_key) DO UPDATE SET payload_json = excluded.payload_json, cached_at = excluded.cached_at
            """,
            (key, json.dumps(payload), now),
        )


def get_weather_cache(lat: float, lon: float) -> Optional[Dict[str, Any]]:
    key = f"{round(lat, 3)}:{round(lon, 3)}"
    with get_connection() as conn:
        row = conn.execute(
            "SELECT payload_json, cached_at FROM weather_cache WHERE location_key = ?",
            (key,),
        ).fetchone()
        if not row:
            return None
        data = json.loads(row["payload_json"])
        data["is_cached"] = True
        data["cached_at"] = row["cached_at"]
        return data


# --- Automation Jobs ---

def create_automation_job(job: Dict[str, Any]) -> Dict[str, Any]:
    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO automation_jobs (
                job_id, name, location_name, latitude, longitude, recipient_email,
                start_date, start_time, timezone, schedule_type, custom_interval_hours,
                report_type, status, next_execution, last_execution, last_error,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job["job_id"],
                job["name"],
                job["location_name"],
                float(job["latitude"]),
                float(job["longitude"]),
                job["recipient_email"],
                job["start_date"],
                job["start_time"],
                job["timezone"],
                job["schedule_type"],
                int(job.get("custom_interval_hours") or 24),
                job["report_type"],
                job.get("status", "ACTIVE"),
                job.get("next_execution"),
                job.get("last_execution"),
                job.get("last_error"),
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM automation_jobs WHERE job_id = ?", (job["job_id"],)
        ).fetchone()
        return dict(row)


def list_automation_jobs() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM automation_jobs ORDER BY created_at DESC, id DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_automation_job(job_id: str) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM automation_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        return dict(row) if row else None


def update_automation_job(job_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not fields:
        return get_automation_job(job_id)
    allowed = {
        "name",
        "location_name",
        "latitude",
        "longitude",
        "recipient_email",
        "start_date",
        "start_time",
        "timezone",
        "schedule_type",
        "custom_interval_hours",
        "report_type",
        "status",
        "next_execution",
        "last_execution",
        "last_error",
    }
    filtered = {k: v for k, v in fields.items() if k in allowed}
    if not filtered:
        return get_automation_job(job_id)
    filtered["updated_at"] = _utc_now_iso()
    assignments = ", ".join(f"{k} = ?" for k in filtered)
    values = list(filtered.values()) + [job_id]
    with get_connection() as conn:
        conn.execute(f"UPDATE automation_jobs SET {assignments} WHERE job_id = ?", values)
        row = conn.execute(
            "SELECT * FROM automation_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        return dict(row) if row else None


def delete_automation_job(job_id: str) -> bool:
    """Delete automation job while preserving historical execution and email records."""
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM automation_jobs WHERE job_id = ?", (job_id,))
        return cur.rowcount > 0


# --- History ---

def record_execution_history(entry: Dict[str, Any]) -> None:
    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO automation_execution_history (
                job_id, automation_name, scheduled_time, actual_execution_time,
                location_name, recipient_email, email_subject, delivery_result,
                error_message, report_summary, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry["job_id"],
                entry["automation_name"],
                entry.get("scheduled_time", ""),
                entry["actual_execution_time"],
                entry["location_name"],
                entry["recipient_email"],
                entry["email_subject"],
                entry["delivery_result"],
                entry.get("error_message", ""),
                entry.get("report_summary", ""),
                now,
            ),
        )


def list_execution_history(status_filter: str = "all") -> List[Dict[str, Any]]:
    query = "SELECT * FROM automation_execution_history"
    params: List[Any] = []
    if status_filter == "successful":
        query += " WHERE delivery_result = 'SUCCESS'"
    elif status_filter == "failed":
        query += " WHERE delivery_result = 'FAILED'"
    query += " ORDER BY id DESC LIMIT 100"
    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def record_email_delivery(
    recipient_email: str,
    subject: str,
    report_type: str,
    location_name: str,
    delivery_status: str,
    error_message: str = "",
) -> None:
    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO email_delivery_history (
                recipient_email, subject, report_type, location_name,
                delivery_status, error_message, sent_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                recipient_email,
                subject,
                report_type,
                location_name,
                delivery_status,
                error_message,
                now,
            ),
        )


def list_email_delivery_history() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM email_delivery_history ORDER BY id DESC LIMIT 100"
        ).fetchall()
        return [dict(r) for r in rows]
