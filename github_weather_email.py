"""
GitHub Actions entry point for a single daily WeatherMate AI report.

This script intentionally does not start Flask or APScheduler.
"""

import os
import sys
import tempfile

import agent
import database as db
import email_service
from news_service import fetch_latest_news
from weather import fetch_full_weather


DEFAULT_LOCATION = {
    "name": "Coimbatore, Tamil Nadu, India",
    "latitude": 11.0168,
    "longitude": 76.9558,
}


def _required_environment() -> tuple[dict[str, str], list[str]]:
    required = (
        "GROQ_API_KEY",
        "EMAIL_ADDRESS",
        "EMAIL_APP_PASSWORD",
        "RECIPIENT_EMAIL",
    )
    values = {name: (os.getenv(name) or "").strip() for name in required}
    missing = [name for name in required if not values[name]]
    return values, missing


def run() -> int:
    values, missing = _required_environment()
    if missing:
        print(f"Daily weather report failed: missing environment variables: {', '.join(missing)}")
        return 1

    if not email_service.is_valid_email(values["RECIPIENT_EMAIL"]):
        print("Daily weather report failed: recipient email is invalid.")
        return 1

    if not os.getenv("WEATHERMATE_DB_PATH"):
        os.environ["WEATHERMATE_DB_PATH"] = os.path.join(
            tempfile.gettempdir(), "weathermate-actions.db"
        )

    db.init_db()
    db.add_authorized_email(
        values["RECIPIENT_EMAIL"],
        label="GitHub Actions recipient",
        make_primary=True,
    )

    weather = fetch_full_weather(
        DEFAULT_LOCATION["latitude"],
        DEFAULT_LOCATION["longitude"],
        use_cache_on_error=False,
    )
    if not weather.get("data"):
        print("Daily weather report failed: fresh weather data is unavailable.")
        return 1

    model = (os.getenv("GROQ_MODEL") or agent.DEFAULT_MODEL).strip()
    advice = agent.generate_lifestyle_advice(
        DEFAULT_LOCATION["name"],
        weather["data"],
        model_name=model,
    )
    news = fetch_latest_news(limit_per_category=2)
    warnings = agent.compute_deterministic_warnings(weather["data"].get("current") or {})

    result = email_service.send_advanced_weather_report(
        recipient_email=values["RECIPIENT_EMAIL"],
        location_name=DEFAULT_LOCATION["name"],
        full_weather=weather["data"],
        advice=advice.get("advice"),
        deterministic_warnings=warnings,
        news_data=news,
        report_type="Full Weather and AI Advisor Report",
    )
    if not result.get("success"):
        print("Daily weather report failed: email delivery was not confirmed.")
        return 1

    print("Daily weather report sent successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(run())
