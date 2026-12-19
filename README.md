# WeatherMate AI – Smart Weather, Lifestyle & Email Automation Platform

## Simplified Interface
The application uses four main modules:
1. **Dashboard** — live Open-Meteo weather for search or browser-selected locations.
2. **AI Assistant** — contextual Groq chat grounded in the latest available weather data.
3. **Email Configuration** — Gmail SMTP credentials, authorized recipient, test email and daily report sending.
4. **Automation Scheduler** — persistent daily report schedule in Asia/Kolkata.

Location, lifestyle, forecast and history capabilities are integrated where needed rather than presented as separate sidebar modules.

A full-stack Python & Flask web application providing real-time Open-Meteo weather forecasts, Groq AI lifestyle & activity guidance, deterministic weather safety warnings, live International & India news headlines, and a persistent APScheduler Gmail automation engine.

---

## 1. Project Overview
WeatherMate AI integrates real-time weather telemetry, AI-powered lifestyle planning, RSS news briefings, and scheduled HTML email delivery behind a responsive dark-theme Bootstrap 5 dashboard.

## 2. Features
- **Professional Dark Dashboard**: 9-section sidebar (`Dashboard`, `Weather Forecast`, `AI Weather Assistant`, `Daily Lifestyle Advisor`, `Email Configuration`, `Automation Scheduler`, `Location Settings`, `Activity History`, `Settings`).
- **Dual Location Modes**: Browser Geolocation API (with explicit consent before saving) and Manual City Search via Open-Meteo Geocoding, plus multi-location switching.
- **Real-Time & Forecast Weather**: Current metrics, today & tomorrow daily forecasts, 24-hour hourly table, Chart.js temperature/rain visualization, and SQLite cache fallback when offline.
- **AI Weather & Lifestyle Advisor**: Groq AI recommendations (`What to Wear Today?`, `Weather Precautions`, `Walking Advisor` & `Cycling Advisor` with status/best time/duration/safety precautions, and hourly `Best Outdoor Time` for walking, cycling, and times to avoid) protected by non-overridable deterministic Python safety guards (including rainfall & visibility checks). Includes **Generate Today's Advice**, **Send Daily Email**, **Refresh Weather**, and last-updated timestamp.
- **International & India News**: Official RSS feeds parsed with BeautifulSoup4/ElementTree (top 2 International + top 2 India headlines, deduplicated and sorted newest first).
- **Gmail App Password Setup**: Guided 2-Step Verification & App Password configuration, masked status (`ar***@gmail.com`), authorized recipient allowlist, and explicit **Test Gmail Connection** button.
- **Advanced Automation Scheduler**: One-time, Daily, Weekly, and Custom recurring schedules with `Asia/Kolkata` (or any IANA timezone), Save, Pause, Resume, Stop, Edit, Delete, and SQLite restart persistence.
- **Activity History**: Filterable execution logs (`All`, `Successful`, `Failed`, `Upcoming`) and email delivery records.

## 3. Technology Stack
- **Backend**: Python, Flask, REST API, SQLite (`weathermate.db`), APScheduler
- **Frontend**: HTML5, CSS3, JavaScript, Bootstrap 5, Bootstrap Icons, Chart.js
- **AI**: Groq API (`llama-3.3-70b-versatile` configurable)
- **Weather & Geocoding**: Open-Meteo Weather & Geocoding APIs, Nominatim reverse geocoding
- **News**: Requests + BeautifulSoup4 (official RSS feeds)
- **Email**: Python `smtplib` (`smtp.gmail.com:587` STARTTLS)

## 4. Installation Instructions
```bash
cd "d:\internship project\weathermate"
python -m pip install -r requirements.txt
```

## 5. Virtual Environment Setup (Optional)
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## 6. Environment Variable Setup
You may copy `.env.example` to `.env` for initial startup, but credentials can also be saved securely from **Settings** in the dashboard. The dashboard writes only to the local `.env` file and never stores credentials in SQLite. Never commit `.env` to Git:
```env
GROQ_API_KEY=
GROQ_MODEL=llama-3.3-70b-versatile
EMAIL_ADDRESS=
EMAIL_APP_PASSWORD=
FLASK_SECRET_KEY=
```

## 7. Gmail App Password Setup
1. Enable **2-Step Verification** on your Google Account.
2. Open [https://myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) and generate a 16-character App Password.
3. Open **Settings → Gmail Configuration**, enter the Gmail address and 16-character App Password, then click **Save Gmail Configuration**.
4. Add/select an authorized recipient. Use **Test Gmail Connection** for SMTP authentication; enable “Send test email” only if an actual test email is wanted.

## 8. Groq API Key Setup
1. Sign in at [https://console.groq.com](https://console.groq.com) and create an API key.
2. Open **Settings → Groq API Configuration**, enter the key and preferred model, then click **Save API Key**.
3. Click **Test Groq Connection** to make a real authenticated request.

Leave secret fields blank when saving a partial update to preserve existing values.

## 9. Location Configuration
- **Mode A (Automatic)**: Open **Location Settings**, click **Detect My Location**, grant browser permission, and click **Confirm & Save Location**.
- **Mode B (Manual)**: Search any city (e.g., `Coimbatore`, `Chennai`, `Tiruppur`, `Madurai`, `Bengaluru`, `Mumbai`) and click **Select & Save**.

## 10. Running the Application
```bash
python app.py
```
Open: `http://127.0.0.1:5000`

### Windows CMD
```bat
cd /d "D:\internship project\weathermate"
python -m pip install -r requirements.txt
python app.py
```

## 11. Scheduler Usage
- Navigate to **Automation Scheduler** (or click **Preset: Daily 9:00 AM IST** for a 9:00 AM `Asia/Kolkata` daily briefing).
- Fill in Automation Name, Location, Authorized Recipient, Date, Time, Timezone (`Asia/Kolkata`), Schedule Type, and Report Type.
- Use **Pause**, **Resume**, **Edit**, **Stop**, and **Delete** directly from the schedule table.
- Note on multi-worker deployments: `app.py` runs with `use_reloader=False` so a single APScheduler instance executes jobs. If deploying behind Gunicorn/uWSGI with multiple worker processes, run the scheduler in a dedicated single worker process to avoid duplicate emails.

## 12. Troubleshooting
- **Gmail Authentication Failed**: Ensure 2-Step Verification is enabled and you entered the 16-character App Password (not your regular Gmail password).
- **Groq Model Unavailable**: Update the model name in **Settings → Groq AI Configuration** and click **Test Groq Connection**.
- **Weather API Timeout / Offline**: The dashboard displays cached Open-Meteo data when available with a clear cached indicator and Retry button.

## 13. Security Instructions
- Never commit `.env`, `*.db`, or `*.zip` to version control (`.gitignore` excludes them).
- Secrets (`GROQ_API_KEY`, `EMAIL_APP_PASSWORD`) are stored only in `.env`, never in SQLite, HTML, JavaScript, or logs.
- All state-changing API endpoints require a valid session `X-CSRF-Token`.

## Running Automated Tests
```bash
python -m pytest -v
```

## GitHub Actions daily email

The repository includes `.github/workflows/daily-weather-email.yml`. It runs at 09:00 IST (03:30 UTC), and can also be started manually.

1. Create or open the GitHub repository and enable **Actions** in **Settings → Actions → General**.
2. Open **Settings → Secrets and variables → Actions → New repository secret**.
3. Add `GROQ_API_KEY`, `GROQ_MODEL`, `EMAIL_ADDRESS`, `EMAIL_APP_PASSWORD`, and `RECIPIENT_EMAIL`.
4. Run **Actions → Daily WeatherMate AI Email → Run workflow** for a manual test.
5. Open the run to inspect logs. Logs contain status only and do not print secret values or the recipient address.

The workflow uses a temporary SQLite database and explicitly authorizes `RECIPIENT_EMAIL` in that temporary allowlist. It does not upload the database or .env.

To change the scheduled time, edit the `cron` expression in the workflow. GitHub Actions uses UTC. For HH:MM IST, convert IST to UTC (subtract 5 hours 30 minutes). For example, 09:00 IST is `30 3 * * *`.

Local APScheduler remains available separately and is not started by GitHub Actions.
