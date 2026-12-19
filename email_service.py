"""
Gmail SMTP email service for sending formatted WeatherMate AI reports.
"""

from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import html
import os
import re
import smtplib
import socket
from typing import Any, Dict, List, Optional
from dotenv import load_dotenv

SMTP_SERVER = "smtp.gmail.com"
SMTP_PORT = 587
ADVANCED_EMAIL_SUBJECT = "Your Daily Weather, Clothing & Outdoor Activity Report"
EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def is_valid_email(email: str) -> bool:
    """Validate an email address format."""
    return bool(EMAIL_REGEX.match((email or "").strip()))


def _fmt(value: Any, unit: str = "") -> str:
    """Format a metric value safely, distinguishing None from 0."""
    if value is None:
        return "Unavailable"
    return f"{value}{unit}" if unit else str(value)


def _sanitize_error(message: str, secrets: List[str]) -> str:
    """Ensure no credentials are leaked in error messages."""
    cleaned = str(message)
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


def build_report_bodies(
    location_name: str,
    weather_data: Dict[str, Any],
    recommendations: Optional[Dict[str, List[str]]],
    deterministic_warnings: Optional[List[str]] = None,
) -> Dict[str, str]:
    """Build both plain-text and HTML versions of the weather preparation report."""
    recs = recommendations or {}
    warnings = recs.get("weather_warnings") or deterministic_warnings or []
    clothing = recs.get("clothing") or []
    items = recs.get("items_to_carry") or []
    activities = recs.get("outdoor_activities") or []
    advice = recs.get("preparation_advice") or []

    temp = _fmt(weather_data.get("temperature_c"), " °C")
    feels = _fmt(weather_data.get("apparent_temperature_c"), " °C")
    condition = weather_data.get("condition") or "Unavailable"
    humidity = _fmt(weather_data.get("humidity_pct"), "%")
    wind = _fmt(weather_data.get("wind_speed_kmh"), " km/h")
    rain = _fmt(weather_data.get("precipitation_probability_pct"), "%")
    uv = _fmt(weather_data.get("uv_index"))
    obs_time = weather_data.get("observation_time") or "Unavailable"

    def text_section(title: str, entries: List[str]) -> str:
        if not entries:
            return f"{title}:\n  - None available\n"
        lines = "\n".join(f"  - {item}" for item in entries)
        return f"{title}:\n{lines}\n"

    plain_text = (
        f"WeatherMate AI - Personal Weather Preparation Report\n"
        f"Location: {location_name}\n"
        f"Observation Time: {obs_time}\n\n"
        f"Current Weather:\n"
        f"  - Condition: {condition}\n"
        f"  - Temperature: {temp} (Feels like: {feels})\n"
        f"  - Humidity: {humidity}\n"
        f"  - Wind Speed: {wind}\n"
        f"  - Rain Probability: {rain}\n"
        f"  - UV Index: {uv}\n\n"
        + text_section("Weather Warnings", warnings)
        + "\n"
        + text_section("Recommended Clothing", clothing)
        + "\n"
        + text_section("Items to Carry", items)
        + "\n"
        + text_section("Outdoor Activities", activities)
        + "\n"
        + text_section("Preparation Advice", advice)
    )

    def html_list(title: str, entries: List[str], accent: str = "#38bdf8") -> str:
        if not entries:
            items_html = "<li>No specific items listed.</li>"
        else:
            items_html = "".join(f"<li>{html.escape(item)}</li>" for item in entries)
        return (
            f'<div style="margin-bottom:16px;padding:14px;background:#1e293b;'
            f'border-left:4px solid {accent};border-radius:8px;">'
            f'<h3 style="margin:0 0 8px 0;color:#f8fafc;font-size:15px;">{html.escape(title)}</h3>'
            f'<ul style="margin:0;padding-left:18px;color:#cbd5e1;font-size:14px;">{items_html}</ul>'
            f"</div>"
        )

    html_body = f"""
    <html>
      <body style="margin:0;padding:24px;background:#0f172a;font-family:Arial,sans-serif;color:#e2e8f0;">
        <div style="max-width:640px;margin:0 auto;background:#111827;border:1px solid #334155;border-radius:12px;padding:24px;">
          <h1 style="margin:0 0 4px 0;color:#38bdf8;font-size:22px;">WeatherMate AI</h1>
          <p style="margin:0 0 18px 0;color:#94a3b8;font-size:13px;">
            Personal Weather Report for <strong style="color:#f8fafc;">{html.escape(location_name)}</strong>
            &bull; Observed: {html.escape(str(obs_time))}
          </p>

          <div style="background:#1e293b;border-radius:8px;padding:14px;margin-bottom:18px;">
            <h2 style="margin:0 0 10px 0;color:#f8fafc;font-size:16px;">Current Weather: {html.escape(condition)}</h2>
            <table style="width:100%;border-collapse:collapse;color:#cbd5e1;font-size:14px;">
              <tr><td style="padding:4px 0;"><strong>Temperature:</strong> {html.escape(temp)}</td>
                  <td style="padding:4px 0;"><strong>Feels Like:</strong> {html.escape(feels)}</td></tr>
              <tr><td style="padding:4px 0;"><strong>Humidity:</strong> {html.escape(humidity)}</td>
                  <td style="padding:4px 0;"><strong>Wind Speed:</strong> {html.escape(wind)}</td></tr>
              <tr><td style="padding:4px 0;"><strong>Rain Probability:</strong> {html.escape(rain)}</td>
                  <td style="padding:4px 0;"><strong>UV Index:</strong> {html.escape(uv)}</td></tr>
            </table>
          </div>

          {html_list("Weather Warnings", warnings, "#f87171")}
          {html_list("Recommended Clothing", clothing, "#38bdf8")}
          {html_list("Items to Carry", items, "#34d399")}
          {html_list("Outdoor Activities", activities, "#a78bfa")}
          {html_list("Preparation Advice", advice, "#fbbf24")}

          <p style="margin:18px 0 0 0;color:#64748b;font-size:12px;text-align:center;">
            Generated by WeatherMate AI &bull; Data from Open-Meteo
          </p>
        </div>
      </body>
    </html>
    """

    return {"text": plain_text, "html": html_body}


def send_weather_report(
    recipient_email: str,
    location_name: str,
    weather_data: Dict[str, Any],
    recommendations: Optional[Dict[str, List[str]]],
    deterministic_warnings: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Send the weather preparation report via Gmail SMTP (STARTTLS on port 587).
    Returns {'success': bool, 'message': str}.
    """
    recipient = (recipient_email or "").strip()
    if not is_valid_email(recipient):
        return {
            "success": False,
            "message": "Please enter a valid recipient email address.",
        }

    load_dotenv(override=False)
    sender_email = (os.getenv("EMAIL_ADDRESS") or "").strip()
    app_password = (os.getenv("EMAIL_APP_PASSWORD") or "").strip()

    if not sender_email or not app_password:
        return {
            "success": False,
            "message": (
                "Gmail credentials are not configured. Set EMAIL_ADDRESS and "
                "EMAIL_APP_PASSWORD in your .env file."
            ),
        }

    bodies = build_report_bodies(
        location_name=location_name,
        weather_data=weather_data,
        recommendations=recommendations,
        deterministic_warnings=deterministic_warnings,
    )

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"WeatherMate AI Report - {location_name}"
    msg["From"] = sender_email
    msg["To"] = recipient
    msg.attach(MIMEText(bodies["text"], "plain", "utf-8"))
    msg.attach(MIMEText(bodies["html"], "html", "utf-8"))

    try:
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(sender_email, app_password)
            server.sendmail(sender_email, [recipient], msg.as_string())
        return {
            "success": True,
            "message": f"Weather report sent successfully to {recipient}.",
        }
    except smtplib.SMTPAuthenticationError as exc:
        safe_err = _sanitize_error(str(exc), [app_password])
        return {
            "success": False,
            "message": f"Gmail authentication failed. Check your Email and App Password. ({safe_err})",
        }
    except smtplib.SMTPException as exc:
        safe_err = _sanitize_error(str(exc), [app_password])
        return {
            "success": False,
            "message": f"SMTP error while sending email: {safe_err}",
        }
    except Exception as exc:
        safe_err = _sanitize_error(str(exc), [app_password])
        return {
            "success": False,
            "message": f"Failed to send email: {safe_err}",
        }


def test_gmail_connection(
    recipient_email: str = "", send_test_email: bool = False
) -> Dict[str, Any]:
    """
    Explicitly test Gmail SMTP authentication and optionally send a short test email
    to an authorized recipient ONLY when triggered by the user.
    """
    from database import is_email_authorized, record_email_delivery

    recipient = (recipient_email or "").strip()
    if send_test_email or recipient:
        if not is_valid_email(recipient):
            return {
                "success": False,
                "status": "Gmail connection failed",
                "message": "Please enter a valid recipient email address.",
            }
        if not is_email_authorized(recipient):
            return {
                "success": False,
                "status": "Gmail connection failed",
                "message": "Recipient email is not in the authorized emails list.",
            }

    load_dotenv(override=False)
    sender_email = (os.getenv("EMAIL_ADDRESS") or "").strip()
    app_password = (os.getenv("EMAIL_APP_PASSWORD") or "").strip()

    if not sender_email or not app_password:
        return {
            "success": False,
            "status": "Not Configured",
            "message": "Sender Gmail address or App Password is not configured.",
        }

    msg = MIMEMultipart("alternative")
    msg["Subject"] = "WeatherMate AI – Gmail Connection Test"
    msg["From"] = sender_email
    if send_test_email:
        msg["To"] = recipient
        text_body = (
            "WeatherMate AI Gmail Connection Test\n\n"
            "Your Gmail SMTP STARTTLS configuration is working properly."
        )
        html_body = (
            "<div style='font-family:Arial,sans-serif;padding:20px;background:#0f172a;color:#e2e8f0;'>"
            "<h2 style='color:#38bdf8;margin:0 0 8px 0;'>WeatherMate AI</h2>"
            "<p style='margin:0;'>Your Gmail SMTP STARTTLS connection test succeeded.</p></div>"
        )
        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(sender_email, app_password)
            if send_test_email:
                server.sendmail(sender_email, [recipient], msg.as_string())
        if send_test_email:
            record_email_delivery(
                recipient_email=recipient,
                subject=msg["Subject"],
                report_type="Connection Test",
                location_name="System",
                delivery_status="SUCCESS",
            )
            return {
                "success": True,
                "status": "Gmail connected",
                "message": f"Gmail connected. Test email delivered to {recipient}.",
            }
        return {
            "success": True,
            "status": "Gmail connected",
            "message": "Gmail SMTP authentication succeeded (no test email sent).",
        }
    except smtplib.SMTPAuthenticationError as exc:
        safe_err = _sanitize_error(str(exc), [app_password, sender_email])
        if send_test_email:
            record_email_delivery(
                recipient_email=recipient,
                subject=msg["Subject"],
                report_type="Connection Test",
                location_name="System",
                delivery_status="FAILED",
                error_message="Authentication failed",
            )
        return {
            "success": False,
            "status": "Authentication failed",
            "message": f"Authentication failed. Verify your Gmail address and 16-character App Password. ({safe_err})",
        }
    except (socket.gaierror, socket.timeout, OSError, smtplib.SMTPConnectError) as exc:
        safe_err = _sanitize_error(str(exc), [app_password, sender_email])
        if send_test_email:
            record_email_delivery(
                recipient_email=recipient,
                subject=msg["Subject"],
                report_type="Connection Test",
                location_name="System",
                delivery_status="FAILED",
                error_message="SMTP server unavailable",
            )
        return {
            "success": False,
            "status": "SMTP server unavailable",
            "message": f"SMTP server unavailable: {safe_err}",
        }
    except Exception as exc:
        safe_err = _sanitize_error(str(exc), [app_password, sender_email])
        if send_test_email:
            record_email_delivery(
                recipient_email=recipient,
                subject=msg["Subject"],
                report_type="Connection Test",
                location_name="System",
                delivery_status="FAILED",
                error_message=safe_err,
            )
        return {
            "success": False,
            "status": "Gmail connection failed",
            "message": f"Gmail connection failed: {safe_err}",
        }


def build_advanced_report_bodies(
    location_name: str,
    full_weather: Dict[str, Any],
    advice: Optional[Dict[str, Any]],
    deterministic_warnings: Optional[List[str]] = None,
    news_data: Optional[Dict[str, Any]] = None,
    report_type: str = "Full Weather and AI Advisor Report",
) -> Dict[str, str]:
    """
    Build mobile-responsive HTML and plain-text email report containing:
    1. Today's Weather Report
    2. Weather Precautions
    3. Clothing Recommendations
    4. Walking Recommendation
    5. Cycling Recommendation
    6. Best Outdoor Activity Time
    7. International News – Top 2 Headlines
    8. India News – Top 2 Headlines
    9. Tomorrow's Weather Preview
    """
    current = full_weather.get("current") or {}
    today = full_weather.get("today") or {}
    tomorrow = full_weather.get("tomorrow") or {}
    adv = advice or {}

    precautions = adv.get("weather_precautions") or deterministic_warnings or []
    wear = adv.get("what_to_wear") or []
    walking = adv.get("walking_advisor") or {}
    cycling = adv.get("cycling_advisor") or {}
    best_time = adv.get("best_outdoor_time") or {}

    news = news_data or {}
    intl_news = news.get("international") or []
    india_news = news.get("india") or []
    news_time = news.get("retrieved_at") or "Unavailable"

    report_date = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    temp = _fmt(current.get("temperature_c"), " °C")
    feels = _fmt(current.get("apparent_temperature_c"), " °C")
    condition = current.get("condition") or "Unavailable"
    humidity = _fmt(current.get("humidity_pct"), "%")
    wind = _fmt(current.get("wind_speed_kmh"), " km/h")
    rain_prob = _fmt(current.get("precipitation_probability_pct"), "%")
    rainfall = _fmt(current.get("precipitation_mm"), " mm")
    uv = _fmt(current.get("uv_index"))
    visibility = _fmt(current.get("visibility_km"), " km")
    sunrise = today.get("sunrise") or "Unavailable"
    sunset = today.get("sunset") or "Unavailable"

    today_range = (
        f"{_fmt(today.get('temp_min_c'), '°C')} – {_fmt(today.get('temp_max_c'), '°C')} "
        f"({today.get('condition') or 'Unavailable'}) | Rain Total: {_fmt(today.get('precipitation_sum_mm'), ' mm')}"
    )
    tomorrow_summary = (
        f"{tomorrow.get('condition') or 'Unavailable'} | "
        f"Low {_fmt(tomorrow.get('temp_min_c'), '°C')} / High {_fmt(tomorrow.get('temp_max_c'), '°C')} | "
        f"Rain Prob: {_fmt(tomorrow.get('rain_prob_max_pct'), '%')} | "
        f"Rainfall: {_fmt(tomorrow.get('precipitation_sum_mm'), ' mm')} | "
        f"UV Max: {_fmt(tomorrow.get('uv_index_max'))}"
    )

    walk_precautions = walking.get("precautions") or []
    cycle_precautions = cycling.get("precautions") or []

    def _news_text(label: str, items: List[Dict[str, Any]], warn_msg: Optional[str]) -> str:
        if not items:
            return f"{label}:\n  - {warn_msg or 'News could not be retrieved.'}\n"
        lines = []
        for idx, item in enumerate(items[:2], 1):
            lines.append(
                f"  {idx}. {item['title']}\n"
                f"     {item['summary']}\n"
                f"     Source: {item['source']} | Published: {item['published_at']}\n"
                f"     Link: {item['url']}"
            )
        return f"{label}:\n" + "\n".join(lines) + "\n"

    plain_text = (
        f"{ADVANCED_EMAIL_SUBJECT}\n"
        f"Report Type: {report_type}\n"
        f"Location: {location_name}\n"
        f"Date: {report_date}\n\n"
        f"1. Today's Weather Report:\n"
        f"   Condition: {condition} | Temp: {temp} (Feels: {feels})\n"
        f"   Humidity: {humidity} | Wind: {wind} | Rain Prob: {rain_prob} | Rainfall: {rainfall}\n"
        f"   UV: {uv} | Visibility: {visibility} | Sunrise: {sunrise} | Sunset: {sunset}\n"
        f"   Today's Range: {today_range}\n\n"
        f"2. Weather Precautions:\n"
        + ("\n".join(f"   - {p}" for p in precautions) if precautions else "   - No severe warnings.")
        + "\n\n3. Clothing Recommendations:\n"
        + ("\n".join(f"   - {w}" for w in wear) if wear else "   - Configure Groq AI for tailored outfit tips.")
        + f"\n\n4. Walking Recommendation: {walking.get('status', 'Check forecast')} "
        f"(Best time: {walking.get('best_time', 'N/A')}, Duration: {walking.get('suggested_duration', 'N/A')})\n"
        + ("\n".join(f"   - {p}" for p in walk_precautions) + "\n" if walk_precautions else "")
        + f"5. Cycling Recommendation: {cycling.get('status', 'Check forecast')} "
        f"(Best time: {cycling.get('best_time', 'N/A')}, Duration: {cycling.get('suggested_duration', 'N/A')})\n"
        + ("\n".join(f"   - {p}" for p in cycle_precautions) + "\n" if cycle_precautions else "")
        + f"6. Best Outdoor Activity Time:\n"
        f"   - Best Walking Time: {best_time.get('best_walking_time', best_time.get('window', 'Unavailable'))}\n"
        f"   - Best Cycling Time: {best_time.get('best_cycling_time', 'Unavailable')}\n"
        f"   - Times to Avoid: {best_time.get('avoid_times', 'Unavailable')}\n"
        f"   - Summary: {best_time.get('reason', '')}\n\n"
        + _news_text("7. International News - Top 2 Headlines", intl_news, news.get("international_warning"))
        + "\n"
        + _news_text("8. India News - Top 2 Headlines", india_news, news.get("india_warning"))
        + f"\n9. Tomorrow's Weather Preview:\n   {tomorrow_summary}\n"
    )

    def _html_bullets(items: List[str], empty_msg: str) -> str:
        if not items:
            return f"<p style='margin:0;color:#94a3b8;font-size:14px;'>{html.escape(empty_msg)}</p>"
        lis = "".join(f"<li style='margin-bottom:4px;'>{html.escape(i)}</li>" for i in items)
        return f"<ul style='margin:0;padding-left:18px;color:#cbd5e1;font-size:14px;'>{lis}</ul>"

    def _html_news(items: List[Dict[str, Any]], warn_msg: Optional[str]) -> str:
        if not items:
            return f"<p style='margin:0;color:#94a3b8;font-size:14px;'>{html.escape(warn_msg or 'News could not be retrieved.')}</p>"
        blocks = []
        for item in items[:2]:
            blocks.append(
                f"<div style='margin-bottom:10px;padding-bottom:10px;border-bottom:1px solid #334155;'>"
                f"<a href='{html.escape(item['url'])}' style='color:#38bdf8;font-weight:600;text-decoration:none;font-size:14px;'>{html.escape(item['title'])}</a>"
                f"<p style='margin:4px 0;color:#cbd5e1;font-size:13px;'>{html.escape(item['summary'])}</p>"
                f"<div style='color:#94a3b8;font-size:12px;'>{html.escape(item['source'])} &bull; {html.escape(item['published_at'])}</div>"
                f"</div>"
            )
        return "".join(blocks)

    html_body = f"""
    <html>
      <body style="margin:0;padding:16px;background:#0f172a;font-family:Arial,sans-serif;color:#e2e8f0;">
        <div style="max-width:680px;margin:0 auto;background:#111827;border:1px solid #334155;border-radius:12px;padding:24px;">
          <h1 style="margin:0 0 4px 0;color:#38bdf8;font-size:22px;">WeatherMate AI</h1>
          <p style="margin:0 0 18px 0;color:#94a3b8;font-size:13px;">
            {html.escape(report_type)} &bull; <strong style="color:#f8fafc;">{html.escape(location_name)}</strong> &bull; {html.escape(report_date)}
          </p>

          <div style="background:#1e293b;border-radius:8px;padding:14px;margin-bottom:14px;">
            <h3 style="margin:0 0 8px 0;color:#f8fafc;font-size:16px;">1. Today's Weather Report — {html.escape(condition)}</h3>
            <p style="margin:0 0 8px 0;color:#94a3b8;font-size:13px;">Daily Range: {html.escape(today_range)}</p>
            <table style="width:100%;border-collapse:collapse;color:#cbd5e1;font-size:14px;">
              <tr><td style="padding:3px 0;"><strong>Temperature:</strong> {html.escape(temp)}</td>
                  <td style="padding:3px 0;"><strong>Feels Like:</strong> {html.escape(feels)}</td></tr>
              <tr><td style="padding:3px 0;"><strong>Humidity:</strong> {html.escape(humidity)}</td>
                  <td style="padding:3px 0;"><strong>Wind:</strong> {html.escape(wind)}</td></tr>
              <tr><td style="padding:3px 0;"><strong>Rain Prob:</strong> {html.escape(rain_prob)}</td>
                  <td style="padding:3px 0;"><strong>Rainfall:</strong> {html.escape(rainfall)}</td></tr>
              <tr><td style="padding:3px 0;"><strong>UV Index:</strong> {html.escape(uv)}</td>
                  <td style="padding:3px 0;"><strong>Visibility:</strong> {html.escape(visibility)}</td></tr>
              <tr><td style="padding:3px 0;"><strong>Sunrise:</strong> {html.escape(str(sunrise))}</td>
                  <td style="padding:3px 0;"><strong>Sunset:</strong> {html.escape(str(sunset))}</td></tr>
            </table>
          </div>

          <div style="background:#1f1215;border-left:4px solid #ef4444;border-radius:8px;padding:14px;margin-bottom:14px;">
            <h3 style="margin:0 0 8px 0;color:#fca5a5;font-size:15px;">2. Weather Precautions &amp; Safety Tips</h3>
            {_html_bullets(precautions, "No severe weather precautions at this time.")}
          </div>

          <div style="background:#1e293b;border-left:4px solid #38bdf8;border-radius:8px;padding:14px;margin-bottom:14px;">
            <h3 style="margin:0 0 8px 0;color:#f8fafc;font-size:15px;">3. Clothing Recommendations (What to Wear Today)</h3>
            {_html_bullets(wear, "AI outfit recommendations unavailable.")}
          </div>

          <div style="background:#1e293b;border-radius:8px;padding:14px;margin-bottom:14px;">
            <h3 style="margin:0 0 8px 0;color:#f8fafc;font-size:15px;">4. Walking Recommendation</h3>
            <p style="margin:0 0 6px 0;color:#cbd5e1;font-size:14px;">
              <strong>Status:</strong> {html.escape(str(walking.get('status', 'Check forecast')))} &bull;
              <strong>Best Time:</strong> {html.escape(str(walking.get('best_time', 'N/A')))} &bull;
              <strong>Duration:</strong> {html.escape(str(walking.get('suggested_duration', 'N/A')))}
            </p>
            {_html_bullets(walk_precautions, "Follow general walking safety tips.")}
          </div>

          <div style="background:#1e293b;border-radius:8px;padding:14px;margin-bottom:14px;">
            <h3 style="margin:0 0 8px 0;color:#f8fafc;font-size:15px;">5. Cycling Recommendation</h3>
            <p style="margin:0 0 6px 0;color:#cbd5e1;font-size:14px;">
              <strong>Status:</strong> {html.escape(str(cycling.get('status', 'Check forecast')))} &bull;
              <strong>Best Time:</strong> {html.escape(str(cycling.get('best_time', 'N/A')))} &bull;
              <strong>Duration:</strong> {html.escape(str(cycling.get('suggested_duration', 'N/A')))}
            </p>
            {_html_bullets(cycle_precautions, "Follow general cycling safety tips and wear a helmet.")}
          </div>

          <div style="background:#1e293b;border-left:4px solid #34d399;border-radius:8px;padding:14px;margin-bottom:14px;">
            <h3 style="margin:0 0 6px 0;color:#f8fafc;font-size:15px;">6. Best Outdoor Activity Time</h3>
            <p style="margin:0 0 4px 0;color:#cbd5e1;font-size:14px;">
              <strong>Best Walking Time:</strong> {html.escape(str(best_time.get('best_walking_time', best_time.get('window', 'Unavailable'))))}
            </p>
            <p style="margin:0 0 4px 0;color:#cbd5e1;font-size:14px;">
              <strong>Best Cycling Time:</strong> {html.escape(str(best_time.get('best_cycling_time', 'Unavailable')))}
            </p>
            <p style="margin:0;color:#fca5a5;font-size:13px;">
              <strong>Times to Avoid:</strong> {html.escape(str(best_time.get('avoid_times', 'Unavailable')))}
            </p>
          </div>

          <div style="background:#1e293b;border-radius:8px;padding:14px;margin-bottom:14px;">
            <h3 style="margin:0 0 10px 0;color:#f8fafc;font-size:15px;">7. International News – Top 2 Headlines</h3>
            {_html_news(intl_news, news.get("international_warning"))}
          </div>

          <div style="background:#1e293b;border-radius:8px;padding:14px;margin-bottom:14px;">
            <h3 style="margin:0 0 10px 0;color:#f8fafc;font-size:15px;">8. India News – Top 2 Headlines</h3>
            {_html_news(india_news, news.get("india_warning"))}
          </div>

          <div style="background:#1e293b;border-left:4px solid #a78bfa;border-radius:8px;padding:14px;">
            <h3 style="margin:0 0 6px 0;color:#f8fafc;font-size:15px;">9. Tomorrow's Weather Preview</h3>
            <p style="margin:0;color:#cbd5e1;font-size:14px;">{html.escape(tomorrow_summary)}</p>
          </div>

          <p style="margin:16px 0 0 0;color:#64748b;font-size:12px;text-align:center;">
            WeatherMate AI &bull; Open-Meteo Weather &bull; News retrieved: {html.escape(news_time)}
          </p>
        </div>
      </body>
    </html>
    """
    return {"text": plain_text, "html": html_body}


def send_advanced_weather_report(
    recipient_email: str,
    location_name: str,
    full_weather: Dict[str, Any],
    advice: Optional[Dict[str, Any]],
    deterministic_warnings: Optional[List[str]] = None,
    news_data: Optional[Dict[str, Any]] = None,
    report_type: str = "Full Weather and AI Advisor Report",
) -> Dict[str, Any]:
    """
    Send the advanced HTML weather, lifestyle, and news report to an authorized recipient.
    Records delivery status in SQLite email_delivery_history.
    """
    from database import is_email_authorized, record_email_delivery

    recipient = (recipient_email or "").strip()
    if not is_valid_email(recipient):
        return {"success": False, "message": "Invalid recipient email address."}
    if not is_email_authorized(recipient):
        return {
            "success": False,
            "message": "Recipient email is not authorized. Add it in Email Configuration first.",
        }

    load_dotenv(override=False)
    sender_email = (os.getenv("EMAIL_ADDRESS") or "").strip()
    app_password = (os.getenv("EMAIL_APP_PASSWORD") or "").strip()
    if not sender_email or not app_password:
        msg_err = "Gmail credentials are not configured in .env."
        record_email_delivery(
            recipient, ADVANCED_EMAIL_SUBJECT, report_type, location_name, "FAILED", msg_err
        )
        return {"success": False, "message": msg_err}

    bodies = build_advanced_report_bodies(
        location_name=location_name,
        full_weather=full_weather,
        advice=advice,
        deterministic_warnings=deterministic_warnings,
        news_data=news_data,
        report_type=report_type,
    )

    msg = MIMEMultipart("alternative")
    msg["Subject"] = ADVANCED_EMAIL_SUBJECT
    msg["From"] = sender_email
    msg["To"] = recipient
    msg.attach(MIMEText(bodies["text"], "plain", "utf-8"))
    msg.attach(MIMEText(bodies["html"], "html", "utf-8"))

    try:
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(sender_email, app_password)
            server.sendmail(sender_email, [recipient], msg.as_string())
        record_email_delivery(
            recipient, ADVANCED_EMAIL_SUBJECT, report_type, location_name, "SUCCESS"
        )
        return {
            "success": True,
            "subject": ADVANCED_EMAIL_SUBJECT,
            "message": f"Report sent successfully to {recipient}.",
        }
    except smtplib.SMTPAuthenticationError as exc:
        safe_err = _sanitize_error(str(exc), [app_password, sender_email])
        record_email_delivery(
            recipient, ADVANCED_EMAIL_SUBJECT, report_type, location_name, "FAILED", "Authentication failed"
        )
        return {"success": False, "subject": ADVANCED_EMAIL_SUBJECT, "message": f"Authentication failed: {safe_err}"}
    except Exception as exc:
        safe_err = _sanitize_error(str(exc), [app_password, sender_email])
        record_email_delivery(
            recipient, ADVANCED_EMAIL_SUBJECT, report_type, location_name, "FAILED", safe_err
        )
        return {"success": False, "subject": ADVANCED_EMAIL_SUBJECT, "message": f"SMTP delivery failed: {safe_err}"}
