"""
Automated unit & integration tests for WeatherMate AI Platform.
All external network calls (SMTP, Groq, Open-Meteo, RSS) are mocked;
no real emails are sent during testing.
"""

from datetime import datetime, timedelta
import os
import smtplib
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
import requests

import agent
import app as app_module
import database as db
import email_service
import github_weather_email
import news_service
import scheduler_service as sched
import weather


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    db_file = tmp_path / "test_weathermate.db"
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")

    monkeypatch.setenv("WEATHERMATE_DB_PATH", str(db_file))
    monkeypatch.setattr(agent, "ENV_FILE_PATH", str(env_file))
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("EMAIL_ADDRESS", "")
    monkeypatch.setenv("EMAIL_APP_PASSWORD", "")

    sched.shutdown_scheduler()
    db.init_db()
    yield tmp_path
    sched.shutdown_scheduler()


# --- Gmail Tests ---

def test_gmail_unauthorized_recipient_rejected(isolated_env, monkeypatch):
    monkeypatch.setenv("EMAIL_ADDRESS", "sender@gmail.com")
    monkeypatch.setenv("EMAIL_APP_PASSWORD", "abcd1234efgh5678")
    res = email_service.test_gmail_connection("stranger@example.com")
    assert res["success"] is False
    assert "not in the authorized" in res["message"].lower()


def test_gmail_valid_mocked_send_and_auth_failure(isolated_env, monkeypatch):
    monkeypatch.setenv("EMAIL_ADDRESS", "sender@gmail.com")
    monkeypatch.setenv("EMAIL_APP_PASSWORD", "abcd1234efgh5678")
    db.add_authorized_email("auth@example.com", "Primary", True)

    with patch("email_service.smtplib.SMTP") as mock_smtp:
        instance = mock_smtp.return_value.__enter__.return_value
        ok = email_service.test_gmail_connection("auth@example.com", send_test_email=True)
        assert ok["success"] is True
        assert ok["status"] == "Gmail connected"
        instance.login.assert_called_once()
        instance.sendmail.assert_called_once()

    with patch("email_service.smtplib.SMTP") as mock_smtp:
        instance = mock_smtp.return_value.__enter__.return_value
        instance.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Bad credentials abcd1234efgh5678")
        fail = email_service.test_gmail_connection("auth@example.com", send_test_email=True)
        assert fail["success"] is False
        assert fail["status"] == "Authentication failed"
        assert "abcd1234efgh5678" not in fail["message"]

    with patch("email_service.smtplib.SMTP", side_effect=OSError("Connection refused")):
        down = email_service.test_gmail_connection("auth@example.com", send_test_email=True)
        assert down["success"] is False
        assert down["status"] == "SMTP server unavailable"


# --- Groq Tests ---

def test_groq_connection_variants(isolated_env, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_secret_123456")

    with patch("agent.Groq") as mock_groq:
        mock_msg = MagicMock()
        mock_msg.choices = [MagicMock(message=MagicMock(content="OK"))]
        mock_groq.return_value.chat.completions.create.return_value = mock_msg
        res = agent.test_groq_connection(api_key="gsk_test_secret_123456")
        assert res["success"] is True

    with patch("agent.Groq") as mock_groq:
        mock_groq.return_value.chat.completions.create.side_effect = Exception("401 Invalid API Key gsk_test_secret_123456")
        res = agent.test_groq_connection(api_key="gsk_test_secret_123456")
        assert res["success"] is False
        assert "authentication failed" in res["message"].lower()
        assert "gsk_test_secret_123456" not in res["message"]

    with patch("agent.Groq") as mock_groq:
        mock_groq.return_value.chat.completions.create.side_effect = Exception("Model decommissioned")
        res = agent.test_groq_connection(api_key="gsk_test_secret_123456", model_name="old-model")
        assert res["success"] is False
        assert "unavailable" in res["message"].lower()

    with patch("agent.Groq") as mock_groq:
        mock_groq.return_value.chat.completions.create.side_effect = TimeoutError("Request timed out")
        res = agent.test_groq_connection(api_key="gsk_test_secret_123456")
        assert res["success"] is False


def test_deterministic_activity_guard_never_overridden(isolated_env, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    storm_weather = {
        "current": {
            "temperature_c": 29.0,
            "apparent_temperature_c": 31.0,
            "humidity_pct": 90,
            "wind_speed_kmh": 55.0,
            "precipitation_probability_pct": 85,
            "uv_index": 2.0,
            "weather_code": 95,
            "condition": "Thunderstorm",
        },
        "hourly": [],
    }
    fake_ai_json = (
        '{"what_to_wear":["Raincoat"],'
        '"weather_precautions":[],'
        '"walking_advisor":{"status":"Suitable","best_time":"Now","suggested_duration":"30m","precautions":[]},'
        '"cycling_advisor":{"status":"Suitable","precautions":[]},'
        '"best_outdoor_time":{"window":"10:00","reason":"Clear"}}'
    )
    with patch("agent.Groq") as mock_groq:
        mock_groq.return_value.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content=fake_ai_json))]
        )
        res = agent.generate_lifestyle_advice("Coimbatore", storm_weather)
        assert res["advice"]["walking_advisor"]["status"] == "Not Recommended"
        assert res["advice"]["cycling_advisor"]["status"] == "Not Recommended"
        assert len(res["advice"]["weather_precautions"]) >= 2


# --- Location & Weather Tests ---

def test_location_search_and_reverse(isolated_env):
    assert weather.search_city("")["error"] == "Please enter a city name."

    mock_resp = MagicMock()
    mock_resp.json.return_value = {
        "results": [
            {"name": "Coimbatore", "admin1": "Tamil Nadu", "country": "India", "latitude": 11.01, "longitude": 76.96}
        ]
    }
    mock_resp.raise_for_status.return_value = None
    with patch("weather.requests.get", return_value=mock_resp):
        res = weather.search_city("Coimbatore")
        assert res["error"] is None
        assert res["results"][0]["name"] == "Coimbatore"

    rev_resp = MagicMock()
    rev_resp.json.return_value = {
        "address": {"city": "Coimbatore", "state": "Tamil Nadu", "country": "India"}
    }
    rev_resp.raise_for_status.return_value = None
    with patch("weather.requests.get", return_value=rev_resp):
        det = weather.reverse_geocode_details(11.01, 76.96)
        assert det["city"] == "Coimbatore"
        assert det["country"] == "India"


def test_weather_fetch_and_cache_fallback(isolated_env):
    api_resp = MagicMock()
    api_resp.raise_for_status.return_value = None
    api_resp.json.return_value = {
        "latitude": 11.01,
        "longitude": 76.96,
        "timezone": "Asia/Kolkata",
        "current": {
            "time": "2026-12-19T10:00",
            "temperature_2m": 28.5,
            "apparent_temperature": 30.0,
            "relative_humidity_2m": 60,
            "precipitation": 0.0,
            "weather_code": 1,
            "wind_speed_10m": 10.0,
            "precipitation_probability": 0,
            "uv_index": 5.2,
        },
        "hourly": {
            "time": ["2026-12-19T10:00"],
            "temperature_2m": [28.5],
            "apparent_temperature": [30.0],
            "precipitation_probability": [0],
            "precipitation": [0.0],
            "wind_speed_10m": [10.0],
            "uv_index": [5.2],
            "weather_code": [1],
        },
        "daily": {
            "time": ["2026-12-19", "2026-12-20"],
            "weather_code": [1, 2],
            "temperature_2m_max": [31.0, 30.5],
            "temperature_2m_min": [21.0, 20.5],
            "precipitation_probability_max": [10, 20],
            "uv_index_max": [7.0, 6.5],
            "sunrise": ["06:30", "06:31"],
            "sunset": ["18:00", "18:01"],
        },
    }
    with patch("weather.requests.get", return_value=api_resp):
        live = weather.fetch_full_weather(11.01, 76.96)
        assert live["error"] is None
        assert live["is_cached"] is False
        assert live["data"]["current"]["precipitation_probability_pct"] == 0

    with patch("weather.requests.get", side_effect=requests.Timeout("Timed out")):
        cached_res = weather.fetch_full_weather(11.01, 76.96, use_cache_on_error=True)
        assert cached_res["is_cached"] is True
        assert cached_res["data"]["current"]["temperature_2m"] if "temperature_2m" in cached_res["data"]["current"] else cached_res["data"]["current"]["temperature_c"] == 28.5

        no_cache = weather.fetch_full_weather(55.0, 55.0, use_cache_on_error=True)
        assert no_cache["data"] is None
        assert "timed out" in no_cache["error"].lower()


# --- Scheduler Tests ---

def test_scheduler_full_lifecycle_and_restart_persistence(isolated_env, monkeypatch):
    monkeypatch.setenv("EMAIL_ADDRESS", "sender@gmail.com")
    monkeypatch.setenv("EMAIL_APP_PASSWORD", "abcd1234efgh5678")
    db.add_authorized_email("auth@example.com", "Primary", True)

    sched.start_scheduler()
    future_dt = datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=1)

    job = sched.save_automation(
        {
            "name": "Morning Coimbatore",
            "location_name": "Coimbatore, India",
            "latitude": 11.01,
            "longitude": 76.96,
            "recipient_email": "auth@example.com",
            "start_date": future_dt.strftime("%Y-%m-%d"),
            "start_time": future_dt.strftime("%H:%M"),
            "timezone": "Asia/Kolkata",
            "schedule_type": "Daily",
            "report_type": "Full Weather and AI Advisor Report",
        }
    )
    job_id = job["job_id"]
    assert job["status"] == "ACTIVE"
    assert sched.get_scheduler().get_job(job_id) is not None

    paused = sched.pause_automation(job_id)
    assert paused["status"] == "PAUSED"
    assert sched.get_scheduler().get_job(job_id) is None

    resumed = sched.resume_automation(job_id)
    assert resumed["status"] == "ACTIVE"
    assert sched.get_scheduler().get_job(job_id) is not None

    edited = sched.edit_automation(
        job_id,
        {
            "name": "Edited Coimbatore",
            "location_name": "Coimbatore, India",
            "latitude": 11.01,
            "longitude": 76.96,
            "recipient_email": "auth@example.com",
            "start_date": future_dt.strftime("%Y-%m-%d"),
            "start_time": future_dt.strftime("%H:%M"),
            "timezone": "Asia/Kolkata",
            "schedule_type": "Weekly",
            "report_type": "Today's Weather",
        },
    )
    assert edited["name"] == "Edited Coimbatore"
    assert edited["schedule_type"] == "Weekly"

    # Restart persistence check
    sched.shutdown_scheduler()
    sched.start_scheduler()
    assert sched.get_scheduler().get_job(job_id) is not None

    stopped = sched.stop_automation(job_id)
    assert stopped["status"] == "STOPPED"
    assert sched.get_scheduler().get_job(job_id) is None

    assert sched.delete_automation(job_id) is True
    assert db.get_automation_job(job_id) is None


def test_scheduler_one_time_execution_marks_failed_on_smtp_error(isolated_env, monkeypatch):
    monkeypatch.setenv("EMAIL_ADDRESS", "sender@gmail.com")
    monkeypatch.setenv("EMAIL_APP_PASSWORD", "abcd1234efgh5678")
    db.add_authorized_email("auth@example.com", "Primary", True)

    sched.start_scheduler()
    future_dt = datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(hours=2)
    job = sched.save_automation(
        {
            "name": "One-Time Fail Test",
            "location_name": "Coimbatore, India",
            "latitude": 11.01,
            "longitude": 76.96,
            "recipient_email": "auth@example.com",
            "start_date": future_dt.strftime("%Y-%m-%d"),
            "start_time": future_dt.strftime("%H:%M"),
            "timezone": "Asia/Kolkata",
            "schedule_type": "One-time",
            "report_type": "Today's Weather",
        }
    )

    fake_weather = {
        "data": {
            "current": {"condition": "Clear sky", "temperature_c": 26.0},
            "today": {},
            "tomorrow": {},
            "hourly": [],
        },
        "error": None,
    }
    fake_news = {"international": [], "india": [], "retrieved_at": "now"}

    with patch("scheduler_service.fetch_full_weather", return_value=fake_weather), \
         patch("scheduler_service.fetch_latest_news", return_value=fake_news), \
         patch("scheduler_service.send_advanced_weather_report", return_value={"success": False, "message": "SMTP down"}):
        res = sched.execute_automation_job(job["job_id"])
        assert res["success"] is False

    updated = db.get_automation_job(job["job_id"])
    assert updated["status"] == "FAILED"
    hist = db.list_execution_history("failed")
    assert len(hist) == 1


# --- News & Flask Security Tests ---

def test_news_rss_parsing_and_deduplication():
    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item><title>Global Summit Opens</title><link>https://example.com/1</link><description>&lt;p&gt;Leaders meet.&lt;/p&gt;</description><pubDate>Sat, 19 Dec 2026 05:00:00 GMT</pubDate></item>
      <item><title>Global Summit Opens</title><link>https://example.com/1</link><description>Duplicate</description><pubDate>Sat, 19 Dec 2026 05:00:00 GMT</pubDate></item>
      <item><title>Climate Accord Signed</title><link>https://example.com/2</link><description>New pact.</description><pubDate>Sat, 19 Dec 2026 06:00:00 GMT</pubDate></item>
    </channel></rss>"""
    mock_resp = MagicMock()
    mock_resp.content = rss_xml
    mock_resp.raise_for_status.return_value = None

    with patch("news_service.requests.get", return_value=mock_resp):
        res = news_service.fetch_latest_news(limit_per_category=2)
        assert len(res["international"]) == 2
        assert res["international"][0]["title"] == "Climate Accord Signed"


def test_flask_csrf_and_no_secret_exposure(isolated_env, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_super_secret_key_9999")
    monkeypatch.setenv("EMAIL_ADDRESS", "mysecret@gmail.com")
    monkeypatch.setenv("EMAIL_APP_PASSWORD", "1234567890abcdef")

    flask_app = app_module.create_app(start_scheduler_on_boot=False)
    flask_app.config["TESTING"] = True
    client = flask_app.test_client()

    # CSRF blocks POST without token
    resp_no_csrf = client.post("/api/settings", json={"default_timezone": "Asia/Kolkata"})
    assert resp_no_csrf.status_code == 403

    # Overview never leaks secrets
    ov = client.get("/api/overview")
    assert ov.status_code == 200
    body = ov.get_data(as_text=True)
    assert "gsk_super_secret_key_9999" not in body
    assert "1234567890abcdef" not in body
    assert "mysecret@gmail.com" not in body
    assert "my***@gmail.com" in body


def test_config_save_endpoints_mask_secrets(isolated_env, monkeypatch):
    flask_app = app_module.create_app(start_scheduler_on_boot=False)
    flask_app.config["TESTING"] = True
    client = flask_app.test_client()
    headers = {"X-Skip-CSRF": "1"}

    groq_key = "gsk_dashboard_test_secret"

    def save_groq(updates):
        for key, value in updates.items():
            os.environ[key] = value

    monkeypatch.setattr(app_module, "save_env_vars", save_groq)
    groq_response = client.post(
        "/api/config/groq/save",
        json={"api_key": groq_key},
        headers=headers,
    )
    assert groq_response.status_code == 200
    assert groq_key not in groq_response.get_data(as_text=True)

    gmail_password = "abcd1234efgh5678"

    def save_gmail(updates):
        for key, value in updates.items():
            os.environ[key] = value

    monkeypatch.setattr(app_module, "save_env_vars", save_gmail)
    gmail_response = client.post(
        "/api/config/gmail/save",
        json={
            "sender_email": "sender@gmail.com",
            "app_password": gmail_password,
        },
        headers=headers,
    )
    assert gmail_response.status_code == 200
    gmail_body = gmail_response.get_data(as_text=True)
    assert gmail_password not in gmail_body
    assert "sender@gmail.com" not in gmail_body


def test_simplified_navigation_and_ai_chat_route(isolated_env, monkeypatch):
    flask_app = app_module.create_app(start_scheduler_on_boot=False)
    flask_app.config["TESTING"] = True
    client = flask_app.test_client()

    page = client.get("/")
    html = page.get_data(as_text=True)
    assert page.status_code == 200
    for label in ("Dashboard", "AI Assistant", "Email Configuration", "Automation Scheduler"):
        assert label in html
    for removed in ("Weather Forecast", "Daily Lifestyle Advisor", "Location Settings", "Activity History"):
        assert removed not in html

    monkeypatch.setattr(
        app_module,
        "generate_chat_response",
        lambda message, weather, history: {
            "success": True,
            "reply": "It is suitable for a walk.",
        },
    )
    with client.session_transaction() as sess:
        csrf = sess["csrf_token"]
    response = client.post(
        "/api/ai/chat",
        json={"message": "Is walking suitable?", "history": []},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert "suitable" in response.get_data(as_text=True).lower()


def test_github_actions_daily_email_mocked(isolated_env, monkeypatch, tmp_path):
    db_path = tmp_path / "actions.db"
    monkeypatch.setenv("WEATHERMATE_DB_PATH", str(db_path))
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("GROQ_MODEL", "test-model")
    monkeypatch.setenv("EMAIL_ADDRESS", "sender@example.com")
    monkeypatch.setenv("EMAIL_APP_PASSWORD", "test-app-password")
    monkeypatch.setenv("RECIPIENT_EMAIL", "recipient@example.com")

    monkeypatch.setattr(
        github_weather_email,
        "fetch_full_weather",
        lambda *args, **kwargs: {
            "data": {
                "current": {
                    "temperature_c": 25,
                    "humidity_pct": 60,
                    "wind_speed_kmh": 10,
                    "precipitation_probability_pct": 20,
                    "condition": "Partly cloudy",
                }
            },
            "error": None,
        },
    )
    monkeypatch.setattr(
        github_weather_email.agent,
        "generate_lifestyle_advice",
        lambda *args, **kwargs: {"advice": {"what_to_wear": ["Light clothes"]}},
    )
    monkeypatch.setattr(
        github_weather_email,
        "fetch_latest_news",
        lambda **kwargs: {"international": [], "india": []},
    )

    def fake_send(**kwargs):
        assert db.is_email_authorized(kwargs["recipient_email"])
        return {"success": True}

    monkeypatch.setattr(
        github_weather_email.email_service,
        "send_advanced_weather_report",
        fake_send,
    )
    assert github_weather_email.run() == 0


def test_github_actions_daily_email_delivery_failure(isolated_env, monkeypatch, tmp_path):
    monkeypatch.setenv("WEATHERMATE_DB_PATH", str(tmp_path / "actions.db"))
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("GROQ_MODEL", "test-model")
    monkeypatch.setenv("EMAIL_ADDRESS", "sender@example.com")
    monkeypatch.setenv("EMAIL_APP_PASSWORD", "test-app-password")
    monkeypatch.setenv("RECIPIENT_EMAIL", "recipient@example.com")
    monkeypatch.setattr(
        github_weather_email,
        "fetch_full_weather",
        lambda *args, **kwargs: {"data": {"current": {}}, "error": None},
    )
    monkeypatch.setattr(
        github_weather_email.agent,
        "generate_lifestyle_advice",
        lambda *args, **kwargs: {"advice": None},
    )
    monkeypatch.setattr(
        github_weather_email,
        "fetch_latest_news",
        lambda **kwargs: {"international": [], "india": []},
    )
    monkeypatch.setattr(
        github_weather_email.email_service,
        "send_advanced_weather_report",
        lambda **kwargs: {"success": False},
    )
    assert github_weather_email.run() != 0


def test_cycling_visibility_and_best_outdoor_time_analysis(isolated_env, monkeypatch):
    # Unavailable hourly forecast must report unreliable time recommendation
    missing_hourly = agent.analyze_best_outdoor_times([])
    assert missing_hourly["available"] is False
    assert "unavailable" in missing_hourly["reason"].lower()

    # Valid hourly forecast selects safest hour and flags hazardous hours
    hourly = [
        {
            "time": "2026-12-19T07:00",
            "temperature_c": 22.0,
            "apparent_temperature_c": 22.0,
            "precipitation_probability_pct": 5,
            "precipitation_mm": 0.0,
            "wind_speed_kmh": 8.0,
            "uv_index": 1.5,
            "visibility_m": 10000,
            "weather_code": 1,
            "condition": "Mainly clear",
        },
        {
            "time": "2026-12-19T14:00",
            "temperature_c": 37.0,
            "apparent_temperature_c": 39.0,
            "precipitation_probability_pct": 80,
            "precipitation_mm": 6.0,
            "wind_speed_kmh": 42.0,
            "uv_index": 9.5,
            "visibility_m": 400,
            "weather_code": 95,
            "condition": "Thunderstorm",
        },
    ]
    analyzed = agent.analyze_best_outdoor_times(hourly)
    assert analyzed["available"] is True
    assert "07:00" in analyzed["best_walking_time"]
    assert "07:00" in analyzed["best_cycling_time"]
    assert "14:00" in analyzed["avoid_times"]

    # Poor visibility must block cycling even if AI says Suitable
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    fog_weather = {
        "current": {
            "temperature_c": 20.0,
            "apparent_temperature_c": 20.0,
            "humidity_pct": 95,
            "wind_speed_kmh": 10.0,
            "precipitation_probability_pct": 10,
            "precipitation_mm": 0.0,
            "uv_index": 1.0,
            "visibility_m": 300,
            "visibility_km": 0.3,
            "weather_code": 45,
            "condition": "Fog",
        },
        "hourly": hourly,
    }
    fake_ai_json = (
        '{"what_to_wear":["Cotton shirt","Sneakers"],'
        '"weather_precautions":["Carry water"],'
        '"walking_advisor":{"status":"Suitable","best_time":"07:00","suggested_duration":"30m","precautions":["Stay visible"]},'
        '"cycling_advisor":{"status":"Suitable","best_time":"07:00","suggested_duration":"45m","precautions":["Use lights"]},'
        '"best_outdoor_time":{"best_walking_time":"07:00","best_cycling_time":"07:00","avoid_times":"14:00","window":"07:00","reason":"Mild morning"}}'
    )
    with patch("agent.Groq") as mock_groq:
        mock_groq.return_value.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content=fake_ai_json))]
        )
        res = agent.generate_lifestyle_advice("Coimbatore", fog_weather)
        assert res["advice"]["cycling_advisor"]["status"] == "Not Recommended"
        assert res["advice"]["cycling_advisor"]["best_time"] == "07:00"
        assert res["advice"]["cycling_advisor"]["suggested_duration"] == "45m"


def test_advanced_email_html_rendering_and_subject(isolated_env):
    assert email_service.ADVANCED_EMAIL_SUBJECT == "Your Daily Weather, Clothing & Outdoor Activity Report"
    full_weather = {
        "current": {
            "temperature_c": 27.0,
            "apparent_temperature_c": 29.0,
            "condition": "Partly cloudy",
            "humidity_pct": 65,
            "wind_speed_kmh": 12.0,
            "precipitation_probability_pct": 20,
            "precipitation_mm": 0.0,
            "uv_index": 5.0,
            "visibility_km": 10.0,
        },
        "today": {
            "temp_min_c": 22.0,
            "temp_max_c": 31.0,
            "condition": "Partly cloudy",
            "precipitation_sum_mm": 0.5,
            "sunrise": "06:30",
            "sunset": "18:05",
        },
        "tomorrow": {
            "temp_min_c": 21.0,
            "temp_max_c": 30.0,
            "condition": "Clear sky",
            "rain_prob_max_pct": 10,
            "precipitation_sum_mm": 0.0,
            "uv_index_max": 6.0,
        },
    }
    advice = {
        "weather_precautions": ["Carry water bottle."],
        "what_to_wear": ["Breathable cotton T-shirt", "Light trousers", "Running shoes"],
        "walking_advisor": {
            "status": "Suitable",
            "best_time": "07:00 - 08:00",
            "suggested_duration": "30 minutes",
            "precautions": ["Wear comfortable shoes."],
        },
        "cycling_advisor": {
            "status": "Suitable",
            "best_time": "06:30 - 07:30",
            "suggested_duration": "45 minutes",
            "precautions": ["Wear a helmet."],
        },
        "best_outdoor_time": {
            "best_walking_time": "07:00",
            "best_cycling_time": "06:30",
            "avoid_times": "12:00 - 15:00",
            "window": "07:00",
            "reason": "Cooler morning temperature.",
        },
    }
    news_data = {
        "international": [
            {
                "title": "Global Renewable Milestone",
                "summary": "Solar capacity rises.",
                "source": "BBC World News",
                "published_at": "2026-12-19 05:00 UTC",
                "url": "https://bbc.co.uk/news/1",
            }
        ],
        "india": [
            {
                "title": "ISRO Announces New Mission",
                "summary": "Satellite launch set.",
                "source": "The Hindu",
                "published_at": "2026-12-19 05:10 UTC",
                "url": "https://thehindu.com/news/1",
            }
        ],
        "retrieved_at": "2026-12-19 05:15:00 UTC",
    }
    bodies = email_service.build_advanced_report_bodies(
        "Coimbatore, India", full_weather, advice, news_data=news_data
    )
    html_out = bodies["html"]
    assert "1. Today's Weather Report" in html_out
    assert "2. Weather Precautions" in html_out
    assert "3. Clothing Recommendations" in html_out
    assert "4. Walking Recommendation" in html_out
    assert "5. Cycling Recommendation" in html_out
    assert "6. Best Outdoor Activity Time" in html_out
    assert "7. International News" in html_out
    assert "8. India News" in html_out
    assert "9. Tomorrow's Weather Preview" in html_out
    assert "Global Renewable Milestone" in html_out
    assert "ISRO Announces New Mission" in html_out


def test_daily_9am_ist_scheduler_configuration(isolated_env, monkeypatch):
    monkeypatch.setenv("EMAIL_ADDRESS", "sender@gmail.com")
    monkeypatch.setenv("EMAIL_APP_PASSWORD", "abcd1234efgh5678")
    db.add_authorized_email("first@example.com", "Primary", True)

    sched.start_scheduler()
    job = sched.save_automation(
        {
            "name": "Daily 9AM IST Report",
            "location_name": "Coimbatore, India",
            "latitude": 11.01,
            "longitude": 76.96,
            "recipient_email": db.get_primary_authorized_email(),
            "start_date": "2026-12-20",
            "start_time": "09:00",
            "timezone": "Asia/Kolkata",
            "schedule_type": "Daily",
            "report_type": "Full Weather and AI Advisor Report",
        }
    )
    assert job["start_time"] == "09:00"
    assert job["timezone"] == "Asia/Kolkata"
    assert job["recipient_email"] == "first@example.com"
    ap_job = sched.get_scheduler().get_job(job["job_id"])
    assert ap_job is not None
    assert ap_job.next_run_time.tzinfo.key == "Asia/Kolkata"
    assert ap_job.next_run_time.hour == 9
    assert ap_job.next_run_time.minute == 0
