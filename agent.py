"""
Groq-powered weather recommendation agent with deterministic safety warnings.
"""

import json
import os
from typing import Any, Dict, List, Optional
from dotenv import load_dotenv, set_key
from groq import Groq

REQUIRED_KEYS = (
    "clothing",
    "items_to_carry",
    "outdoor_activities",
    "weather_warnings",
    "preparation_advice",
)

DEFAULT_MODEL = "openai/gpt-oss-20b"
ENV_FILE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")


def generate_chat_response(
    message: str,
    weather_data: Optional[Dict[str, Any]] = None,
    history: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """Generate a contextual assistant reply grounded in supplied live weather data."""
    load_dotenv(ENV_FILE_PATH, override=False)
    api_key = (os.getenv("GROQ_API_KEY") or "").strip()
    if not api_key:
        return {"success": False, "error": "Groq API key is not configured."}

    model = (os.getenv("GROQ_MODEL") or DEFAULT_MODEL).strip()
    system_prompt = (
        "You are WeatherMate AI, a helpful weather assistant. "
        "Use only the supplied weather JSON for weather facts. "
        "Never invent observations or forecasts. If weather data is unavailable, say so clearly. "
        "Handle misspellings and ambiguous wording politely. "
        "For unrelated general questions, answer normally and distinguish that it is not weather data."
    )
    messages = [{"role": "system", "content": system_prompt}]
    for turn in (history or [])[-8:]:
        role = turn.get("role")
        content = (turn.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    messages.append({
        "role": "user",
        "content": (
            f"Latest weather data JSON:\n{json.dumps(weather_data or {'available': False}, ensure_ascii=False)}\n\n"
            f"User question:\n{message}"
        ),
    })
    try:
        client = Groq(api_key=api_key, timeout=20.0)
        completion = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.3,
            max_tokens=700,
        )
        reply = (completion.choices[0].message.content or "").strip()
        return {"success": bool(reply), "reply": reply or "No response was generated.", "model": model}
    except Exception as exc:
        err = str(exc).replace(api_key, "***")
        return {"success": False, "error": f"Groq request failed: {err}", "model": model}


def mask_secret(value: Optional[str], visible_prefix: int = 3) -> str:
    """Return a masked representation of a secret or email."""
    raw = (value or "").strip()
    if not raw:
        return "Not configured"
    if "@" in raw:
        local, domain = raw.split("@", 1)
        prefix = local[:2] if len(local) >= 2 else local[:1]
        return f"{prefix}***@{domain}"
    if len(raw) <= visible_prefix + 2:
        return "*" * len(raw)
    return f"{raw[:visible_prefix]}{'*' * 8}{raw[-2:]}"


def save_env_vars(updates: Dict[str, str]) -> None:
    """Persist secret configuration values into .env only (never SQLite)."""
    if not os.path.exists(ENV_FILE_PATH):
        with open(ENV_FILE_PATH, "w", encoding="utf-8") as f:
            f.write("")
    for key, val in updates.items():
        cleaned = val.strip()
        set_key(ENV_FILE_PATH, key, cleaned, quote_mode="never")
        os.environ[key] = cleaned


def compute_deterministic_warnings(weather_data: Dict[str, Any]) -> List[str]:
    """
    Generate deterministic Python safety warnings from actual weather metrics.
    These warnings cannot be overridden or removed by AI output.
    """
    warnings: List[str] = []

    temp = weather_data.get("temperature_c")
    feels_like = weather_data.get("apparent_temperature_c")
    wind = weather_data.get("wind_speed_kmh")
    precip = weather_data.get("precipitation_probability_pct")
    uv = weather_data.get("uv_index")
    code = weather_data.get("weather_code")

    effective_temp = feels_like if feels_like is not None else temp

    # Temperature checks
    if effective_temp is not None:
        if effective_temp >= 38:
            warnings.append(
                f"Extreme Heat Warning ({effective_temp:.1f}°C feels-like): "
                "High risk of heat exhaustion. Stay hydrated and avoid strenuous midday activity."
            )
        elif effective_temp >= 32:
            warnings.append(
                f"Heat Advisory ({effective_temp:.1f}°C feels-like): "
                "Wear breathable clothing and drink water regularly."
            )
        elif effective_temp <= 0:
            warnings.append(
                f"Freezing Cold Warning ({effective_temp:.1f}°C feels-like): "
                "Watch for icy surfaces and wear insulated thermal layers."
            )
        elif effective_temp <= 8:
            warnings.append(
                f"Cold Weather Advisory ({effective_temp:.1f}°C feels-like): "
                "Wear a warm coat and layer appropriately."
            )

    # Storm / Precipitation checks
    if code in (95, 96, 99):
        warnings.append(
            "Thunderstorm Warning: Avoid open areas, tall trees, and outdoor cycling or hiking."
        )
    elif code in (65, 67, 75, 82, 86):
        warnings.append(
            "Severe Precipitation Warning: Heavy rain or snow expected; plan indoor alternatives."
        )

    if precip is not None:
        if precip >= 70:
            warnings.append(
                f"High Rain Risk ({precip:.0f}% probability): "
                "Carry waterproof gear and expect wet or slippery roads."
            )
        elif precip >= 40:
            warnings.append(
                f"Moderate Rain Chance ({precip:.0f}% probability): "
                "Bring a compact umbrella or water-resistant outer layer."
            )

    # UV Index checks
    if uv is not None:
        if uv >= 8:
            warnings.append(
                f"Very High UV Warning (UV Index {uv:.1f}): "
                "Apply SPF 30+ sunscreen, wear UV-blocking sunglasses, and limit direct sun exposure."
            )
        elif uv >= 6:
            warnings.append(
                f"High UV Advisory (UV Index {uv:.1f}): "
                "Sunscreen, sunglasses, and a hat are recommended."
            )

    # Wind checks
    if wind is not None:
        if wind >= 50:
            warnings.append(
                f"Strong Wind Warning ({wind:.1f} km/h): "
                "Avoid cycling or exposed areas and watch for flying debris."
            )
        elif wind >= 30:
            warnings.append(
                f"Gusty Wind Advisory ({wind:.1f} km/h): "
                "Wear a windbreaker and secure loose items."
            )

    # Fog / Visibility check
    if code in (45, 48):
        warnings.append(
            "Fog Advisory: Reduced visibility; exercise caution when walking, cycling, or driving."
        )

    return warnings


def _validate_and_normalize_response(raw_text: str) -> Dict[str, List[str]]:
    """Parse and validate that the Groq JSON response contains all 5 string lists."""
    parsed = json.loads(raw_text)
    if not isinstance(parsed, dict):
        raise ValueError("AI response is not a JSON object.")

    normalized: Dict[str, List[str]] = {}
    for key in REQUIRED_KEYS:
        val = parsed.get(key)
        if not isinstance(val, list):
            raise ValueError(f"AI response field '{key}' must be a list.")
        normalized[key] = [str(item).strip() for item in val if str(item).strip()]
    return normalized


def _merge_warnings(
    deterministic: List[str], ai_warnings: List[str]
) -> List[str]:
    """Keep all deterministic warnings first, then append non-duplicate AI warnings."""
    merged = list(deterministic)
    seen = {w.lower() for w in deterministic}
    for warning in ai_warnings:
        if warning.lower() not in seen:
            merged.append(warning)
            seen.add(warning.lower())
    return merged


def _format_metric(value: Any, unit: str = "") -> str:
    """Format a weather metric, distinguishing None from 0."""
    if value is None:
        return "Unavailable"
    if unit:
        return f"{value} {unit}"
    return str(value)


def generate_recommendations(
    location_name: str, weather_data: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Generate structured weather recommendations using Groq AI,
    combined with deterministic Python safety warnings.

    Returns a dict with:
      - 'recommendations': dict with the 5 required lists (or None if AI failed)
      - 'deterministic_warnings': list of deterministic safety warnings
      - 'error': str or None
    """
    load_dotenv(ENV_FILE_PATH, override=False)
    deterministic_warnings = compute_deterministic_warnings(weather_data)

    api_key = (os.getenv("GROQ_API_KEY") or "").strip()
    if not api_key:
        return {
            "recommendations": None,
            "deterministic_warnings": deterministic_warnings,
            "error": "GROQ_API_KEY is missing. Add it to your .env file to enable AI analysis.",
        }

    weather_summary = {
        "location": location_name,
        "observation_time": weather_data.get("observation_time") or "Unavailable",
        "condition": weather_data.get("condition") or "Unavailable",
        "temperature_c": _format_metric(weather_data.get("temperature_c"), "°C"),
        "apparent_temperature_c": _format_metric(
            weather_data.get("apparent_temperature_c"), "°C"
        ),
        "humidity_pct": _format_metric(weather_data.get("humidity_pct"), "%"),
        "wind_speed_kmh": _format_metric(weather_data.get("wind_speed_kmh"), "km/h"),
        "precipitation_probability_pct": _format_metric(
            weather_data.get("precipitation_probability_pct"), "%"
        ),
        "uv_index": _format_metric(weather_data.get("uv_index")),
        "deterministic_safety_warnings": deterministic_warnings,
    }

    system_prompt = (
        "You are WeatherMate AI, a practical personal weather assistant. "
        "Analyze ONLY the exact weather data and location provided by the user. "
        "Never invent or assume weather values that are not in the input. "
        "If a metric is 'Unavailable', acknowledge uncertainty rather than guessing. "
        "Respond strictly with a valid JSON object containing exactly these 5 keys, "
        "each mapped to an array of 2 to 5 concise, actionable strings:\n"
        "- clothing: suitable outfit recommendations\n"
        "- items_to_carry: essential items to bring along\n"
        "- outdoor_activities: suitable activities (e.g., walking, cycling) or indoor alternatives if unsafe\n"
        "- weather_warnings: precautions for rain, heat, UV exposure, wind, or cold\n"
        "- preparation_advice: personalized practical preparation tips for the day"
    )

    user_prompt = (
        "Generate structured weather recommendations for the following real-time data:\n"
        f"{json.dumps(weather_summary, indent=2)}"
    )

    try:
        client = Groq(api_key=api_key, timeout=20.0)
        completion = client.chat.completions.create(
            model=(os.getenv("GROQ_MODEL") or DEFAULT_MODEL).strip(),
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.3,
            max_tokens=700,
            response_format={"type": "json_object"},
        )
        content = completion.choices[0].message.content or ""
        validated = _validate_and_normalize_response(content)
        validated["weather_warnings"] = _merge_warnings(
            deterministic_warnings, validated["weather_warnings"]
        )
        return {
            "recommendations": validated,
            "deterministic_warnings": deterministic_warnings,
            "error": None,
        }
    except (json.JSONDecodeError, ValueError) as exc:
        return {
            "recommendations": None,
            "deterministic_warnings": deterministic_warnings,
            "error": f"AI returned an invalid response format: {exc}",
        }
    except Exception as exc:
        return {
            "recommendations": None,
            "deterministic_warnings": deterministic_warnings,
            "error": f"Groq AI request failed: {exc}",
        }


def test_groq_connection(
    api_key: Optional[str] = None, model_name: Optional[str] = None
) -> Dict[str, Any]:
    """Validate Groq API key and model using a minimal completion request."""
    load_dotenv(ENV_FILE_PATH, override=False)
    key = (api_key or os.getenv("GROQ_API_KEY") or "").strip()
    model = (model_name or os.getenv("GROQ_MODEL") or DEFAULT_MODEL).strip()

    if not key:
        return {
            "success": False,
            "status": "Not Configured",
            "message": "GROQ_API_KEY is not configured.",
            "model": model,
        }

    try:
        client = Groq(api_key=key, timeout=15.0)
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "Reply with OK"}],
            max_tokens=5,
            temperature=0.0,
        )
        reply = (resp.choices[0].message.content or "").strip()
        return {
            "success": True,
            "status": "Connected",
            "message": f"Groq connected successfully using model '{model}'.",
            "model": model,
            "reply": reply,
        }
    except Exception as exc:
        err_str = str(exc).replace(key, "***")
        lower = err_str.lower()
        if "401" in lower or "invalid api key" in lower or "authentication" in lower:
            return {
                "success": False,
                "status": "Invalid API Key",
                "message": "Authentication failed: Invalid Groq API Key. Please verify your API key.",
                "model": model,
            }
        if "model" in lower and ("not found" in lower or "decommissioned" in lower or "does not exist" in lower):
            return {
                "success": False,
                "status": "Connection Failed",
                "message": f"Model '{model}' is unavailable. Please configure another supported Groq model.",
                "model": model,
            }
        return {
            "success": False,
            "status": "Connection Failed",
            "message": f"Groq connection failed: {err_str}",
            "model": model,
        }


def _compute_deterministic_activity_guard(current: Dict[str, Any]) -> Dict[str, str]:
    """
    Determine minimum safety status ('Suitable', 'Caution', 'Not Recommended')
    for walking and cycling so AI never claims dangerous weather is safe.
    """
    temp = current.get("apparent_temperature_c")
    if temp is None:
        temp = current.get("temperature_c")
    wind = current.get("wind_speed_kmh")
    precip = current.get("precipitation_probability_pct")
    precip_mm = current.get("precipitation_mm")
    uv = current.get("uv_index")
    vis_m = current.get("visibility_m")
    code = current.get("weather_code")

    walking = "Suitable"
    cycling = "Suitable"

    if code in (95, 96, 99, 65, 67, 75, 82, 86):
        return {"walking": "Not Recommended", "cycling": "Not Recommended"}

    if code in (45, 48):
        walking = "Caution"
        cycling = "Not Recommended" if (vis_m is not None and vis_m < 500) else "Caution"

    if vis_m is not None:
        if vis_m < 500:
            cycling = "Not Recommended"
            if walking == "Suitable":
                walking = "Caution"
        elif vis_m < 1500 and cycling == "Suitable":
            cycling = "Caution"

    if wind is not None:
        if wind >= 45:
            cycling = "Not Recommended"
            if walking == "Suitable":
                walking = "Caution"
        elif wind >= 28 and cycling == "Suitable":
            cycling = "Caution"

    if precip is not None:
        if precip >= 70:
            cycling = "Not Recommended"
            if walking == "Suitable":
                walking = "Caution"
        elif precip >= 40:
            if cycling == "Suitable":
                cycling = "Caution"
            if walking == "Suitable":
                walking = "Caution"

    if precip_mm is not None:
        if precip_mm >= 5.0:
            cycling = "Not Recommended"
            if walking == "Suitable":
                walking = "Caution"
        elif precip_mm >= 1.0 and cycling == "Suitable":
            cycling = "Caution"

    if temp is not None:
        if temp >= 40 or temp <= -2:
            walking = "Not Recommended"
            cycling = "Not Recommended"
        elif temp >= 34 or temp <= 5:
            if walking == "Suitable":
                walking = "Caution"
            if cycling == "Suitable":
                cycling = "Caution"

    if uv is not None and uv >= 8:
        if walking == "Suitable":
            walking = "Caution"
        if cycling == "Suitable":
            cycling = "Caution"

    return {"walking": walking, "cycling": cycling}


def _normalize_activity_status(raw_status: str) -> str:
    lowered = (raw_status or "").strip().lower()
    if lowered == "suitable":
        return "Suitable"
    if lowered == "caution":
        return "Caution"
    if lowered in ("not recommended", "not_recommended", "unsafe"):
        return "Not Recommended"
    return ""


def _stricter_status(ai_status: str, guard_status: str) -> str:
    rank = {"Suitable": 0, "Caution": 1, "Not Recommended": 2}
    norm_guard = _normalize_activity_status(guard_status) or "Caution"
    norm_ai = _normalize_activity_status(ai_status) or norm_guard
    return norm_ai if rank[norm_ai] >= rank[norm_guard] else norm_guard


def analyze_best_outdoor_times(hourly: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    """
    Deterministically analyze today's hourly Open-Meteo forecast to find:
    - best_walking_time
    - best_cycling_time
    - avoid_times
    Returns a clear unavailable message if hourly data is missing.
    """
    valid_hours = [h for h in (hourly or []) if isinstance(h, dict) and h.get("time")]
    if not valid_hours:
        msg = "Hourly forecast data is unavailable, so a reliable time recommendation cannot be made."
        return {
            "available": False,
            "best_walking_time": "Unavailable (hourly forecast missing)",
            "best_cycling_time": "Unavailable (hourly forecast missing)",
            "avoid_times": "Unavailable (hourly forecast missing)",
            "window": "Hourly forecast unavailable",
            "reason": msg,
        }

    # Restrict to the next 24 hours / today's horizon
    horizon = valid_hours[:24]
    avoid_labels: List[str] = []
    walking_candidates: List[tuple] = []
    cycling_candidates: List[tuple] = []

    for h in horizon:
        hhmm = str(h["time"])[11:16] or str(h["time"])
        temp = h.get("apparent_temperature_c")
        if temp is None:
            temp = h.get("temperature_c")
        rain_prob = h.get("precipitation_probability_pct")
        rain_mm = h.get("precipitation_mm")
        wind = h.get("wind_speed_kmh")
        uv = h.get("uv_index")
        vis_m = h.get("visibility_m")
        code = h.get("weather_code")

        guard = _compute_deterministic_activity_guard(h)
        is_hazard = (
            guard["walking"] == "Not Recommended"
            or guard["cycling"] == "Not Recommended"
            or (uv is not None and uv >= 8)
            or (rain_prob is not None and rain_prob >= 65)
            or (wind is not None and wind >= 35)
        )
        if is_hazard:
            avoid_labels.append(hhmm)

        if guard["walking"] != "Not Recommended":
            score = 100.0
            if temp is not None:
                score -= abs(temp - 22.0) * 1.6
            if rain_prob is not None:
                score -= rain_prob * 0.6
            if rain_mm is not None:
                score -= rain_mm * 10.0
            if wind is not None:
                score -= max(0.0, wind - 12.0) * 1.0
            if uv is not None and uv >= 6:
                score -= (uv - 5.0) * 5.0
            walking_candidates.append((score, hhmm, h))

        if guard["cycling"] != "Not Recommended":
            score = 100.0
            if temp is not None:
                score -= abs(temp - 21.0) * 1.5
            if rain_prob is not None:
                score -= rain_prob * 0.8
            if rain_mm is not None:
                score -= rain_mm * 15.0
            if wind is not None:
                score -= max(0.0, wind - 10.0) * 1.8
            if uv is not None and uv >= 6:
                score -= (uv - 5.0) * 4.0
            if vis_m is not None and vis_m < 3000:
                score -= 20.0
            cycling_candidates.append((score, hhmm, h))

    def _format_best(cands: List[tuple], activity: str) -> str:
        if not cands:
            return f"Not recommended during upcoming forecast hours due to hazardous weather for {activity}."
        cands.sort(key=lambda x: x[0], reverse=True)
        best_score, best_hhmm, best_row = cands[0]
        cond = best_row.get("condition") or "Clear"
        t_val = best_row.get("temperature_c")
        t_str = f"{t_val}°C" if t_val is not None else "mild temp"
        return f"Around {best_hhmm} ({cond}, {t_str})"

    best_walk = _format_best(walking_candidates, "walking")
    best_cycle = _format_best(cycling_candidates, "cycling")
    if avoid_labels:
        preview = ", ".join(avoid_labels[:5])
        suffix = f" (+{len(avoid_labels) - 5} more)" if len(avoid_labels) > 5 else ""
        avoid_str = f"Avoid {preview}{suffix} due to rain/wind/heat/UV risks"
    else:
        avoid_str = "No high-risk hours detected in the next 24 hours."

    return {
        "available": True,
        "best_walking_time": best_walk,
        "best_cycling_time": best_cycle,
        "avoid_times": avoid_str,
        "window": best_walk,
        "reason": f"Walking: {best_walk} | Cycling: {best_cycle} | {avoid_str}",
    }


def generate_lifestyle_advice(
    location_name: str,
    full_weather: Dict[str, Any],
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generate detailed Daily Lifestyle Advisor JSON using actual Open-Meteo data:
    what_to_wear, weather_precautions, walking_advisor, cycling_advisor, best_outdoor_time.
    """
    load_dotenv(ENV_FILE_PATH, override=False)
    current = full_weather.get("current") or full_weather
    hourly = full_weather.get("hourly") or []
    deterministic_warnings = compute_deterministic_warnings(current)
    activity_guard = _compute_deterministic_activity_guard(current)
    hourly_analysis = analyze_best_outdoor_times(hourly)

    api_key = (os.getenv("GROQ_API_KEY") or "").strip()
    model = (model_name or os.getenv("GROQ_MODEL") or DEFAULT_MODEL).strip()
    if not api_key:
        return {
            "advice": None,
            "deterministic_warnings": deterministic_warnings,
            "activity_guard": activity_guard,
            "hourly_analysis": hourly_analysis,
            "error": "GROQ_API_KEY is not configured. Configure it in AI Configuration.",
        }

    hourly_preview = hourly[:12]
    prompt_payload = {
        "location": location_name,
        "current_weather": {
            "condition": current.get("condition") or "Unavailable",
            "temperature_c": _format_metric(current.get("temperature_c"), "°C"),
            "apparent_temperature_c": _format_metric(current.get("apparent_temperature_c"), "°C"),
            "humidity_pct": _format_metric(current.get("humidity_pct"), "%"),
            "wind_speed_kmh": _format_metric(current.get("wind_speed_kmh"), "km/h"),
            "precipitation_probability_pct": _format_metric(current.get("precipitation_probability_pct"), "%"),
            "precipitation_mm": _format_metric(current.get("precipitation_mm"), "mm"),
            "uv_index": _format_metric(current.get("uv_index")),
            "visibility_km": _format_metric(current.get("visibility_km"), "km"),
        },
        "today_forecast": full_weather.get("today"),
        "tomorrow_forecast": full_weather.get("tomorrow"),
        "next_12h_hourly": hourly_preview,
        "hourly_time_analysis": hourly_analysis,
        "deterministic_safety_warnings": deterministic_warnings,
        "minimum_safety_levels": activity_guard,
    }

    system_prompt = (
        "You are WeatherMate AI's Daily Lifestyle Advisor. "
        "Base all advice strictly on the provided Open-Meteo weather measurements. "
        "Never invent weather data or claim conditions are safe when warnings exist. "
        "For 'what_to_wear', give practical, beginner-friendly suggestions covering: "
        "shirt or T-shirt, pants or shorts, shoes/footwear, jacket/sweater if needed, "
        "raincoat/umbrella if needed, and cap/sunglasses if needed. "
        "Respond strictly with valid JSON containing these exact keys:\n"
        "{\n"
        '  "what_to_wear": ["..."],\n'
        '  "weather_precautions": ["..."],\n'
        '  "walking_advisor": {\n'
        '    "status": "Suitable | Caution | Not Recommended",\n'
        '    "best_time": "...",\n'
        '    "suggested_duration": "...",\n'
        '    "precautions": ["..."]\n'
        "  },\n"
        '  "cycling_advisor": {\n'
        '    "status": "Suitable | Caution | Not Recommended",\n'
        '    "best_time": "...",\n'
        '    "suggested_duration": "...",\n'
        '    "precautions": ["..."]\n'
        "  },\n"
        '  "best_outdoor_time": {\n'
        '    "best_walking_time": "...",\n'
        '    "best_cycling_time": "...",\n'
        '    "avoid_times": "...",\n'
        '    "window": "...",\n'
        '    "reason": "..."\n'
        "  }\n"
        "}"
    )

    try:
        client = Groq(api_key=api_key, timeout=20.0)
        completion = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(prompt_payload, indent=2)},
            ],
            temperature=0.3,
            max_tokens=1000,
            response_format={"type": "json_object"},
        )
        parsed = json.loads(completion.choices[0].message.content or "{}")

        wear = [str(x).strip() for x in (parsed.get("what_to_wear") or []) if str(x).strip()]
        precautions = _merge_warnings(
            deterministic_warnings,
            [str(x).strip() for x in (parsed.get("weather_precautions") or []) if str(x).strip()],
        )

        walk_raw = parsed.get("walking_advisor") or {}
        walk_status = _stricter_status(
            str(walk_raw.get("status", "")).strip(), activity_guard["walking"]
        )
        walking_advisor = {
            "status": walk_status,
            "best_time": str(
                walk_raw.get("best_time")
                or hourly_analysis["best_walking_time"]
            ),
            "suggested_duration": str(
                walk_raw.get("suggested_duration")
                or ("Avoid outdoor walking" if walk_status == "Not Recommended" else "20-30 minutes")
            ),
            "precautions": [str(x).strip() for x in (walk_raw.get("precautions") or []) if str(x).strip()],
        }

        cycle_raw = parsed.get("cycling_advisor") or {}
        cycle_status = _stricter_status(
            str(cycle_raw.get("status", "")).strip(), activity_guard["cycling"]
        )
        cycling_advisor = {
            "status": cycle_status,
            "best_time": str(
                cycle_raw.get("best_time")
                or hourly_analysis["best_cycling_time"]
            ),
            "suggested_duration": str(
                cycle_raw.get("suggested_duration")
                or ("Avoid cycling" if cycle_status == "Not Recommended" else "30-45 minutes")
            ),
            "precautions": [str(x).strip() for x in (cycle_raw.get("precautions") or []) if str(x).strip()],
        }

        if not hourly_analysis["available"]:
            best_outdoor_time = {
                "best_walking_time": hourly_analysis["best_walking_time"],
                "best_cycling_time": hourly_analysis["best_cycling_time"],
                "avoid_times": hourly_analysis["avoid_times"],
                "window": hourly_analysis["window"],
                "reason": hourly_analysis["reason"],
            }
        else:
            best_raw = parsed.get("best_outdoor_time") or {}
            best_walk_t = str(best_raw.get("best_walking_time") or hourly_analysis["best_walking_time"])
            best_cycle_t = str(best_raw.get("best_cycling_time") or hourly_analysis["best_cycling_time"])
            avoid_t = str(best_raw.get("avoid_times") or hourly_analysis["avoid_times"])
            best_outdoor_time = {
                "best_walking_time": best_walk_t,
                "best_cycling_time": best_cycle_t,
                "avoid_times": avoid_t,
                "window": str(best_raw.get("window") or best_walk_t),
                "reason": str(best_raw.get("reason") or hourly_analysis["reason"]),
            }

        return {
            "advice": {
                "what_to_wear": wear,
                "weather_precautions": precautions,
                "walking_advisor": walking_advisor,
                "cycling_advisor": cycling_advisor,
                "best_outdoor_time": best_outdoor_time,
            },
            "deterministic_warnings": deterministic_warnings,
            "activity_guard": activity_guard,
            "hourly_analysis": hourly_analysis,
            "error": None,
        }
    except Exception as exc:
        err_str = str(exc).replace(api_key, "***")
        return {
            "advice": None,
            "deterministic_warnings": deterministic_warnings,
            "activity_guard": activity_guard,
            "hourly_analysis": hourly_analysis,
            "error": f"Groq AI request failed: {err_str}",
        }
