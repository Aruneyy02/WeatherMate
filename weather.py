"""
Weather and location data services using Open-Meteo APIs.
"""

from typing import Any, Dict, List, Optional
import requests

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
REVERSE_GEOCODING_URL = "https://nominatim.openstreetmap.org/reverse"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
REQUEST_TIMEOUT = 10

WMO_WEATHER_CODES: Dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow fall",
    73: "Moderate snow fall",
    75: "Heavy snow fall",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def decode_weather_code(code: Optional[int]) -> str:
    """Convert a WMO weather code into a human-readable description."""
    if code is None:
        return "Unavailable"
    return WMO_WEATHER_CODES.get(int(code), f"Unknown condition (code {code})")


def search_city(city_name: str, count: int = 5) -> Dict[str, Any]:
    """
    Search for a city using the Open-Meteo Geocoding API.
    Returns a dict with 'results' (list) and 'error' (str or None).
    """
    query = (city_name or "").strip()
    if not query:
        return {"results": [], "error": "Please enter a city name."}

    try:
        resp = requests.get(
            GEOCODING_URL,
            params={"name": query, "count": count, "language": "en", "format": "json"},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        raw_results = data.get("results") or []
        if not raw_results:
            return {"results": [], "error": f"No locations found for '{query}'."}

        formatted: List[Dict[str, Any]] = []
        for item in raw_results:
            parts = [item.get("name")]
            if item.get("admin1"):
                parts.append(item["admin1"])
            if item.get("country"):
                parts.append(item["country"])
            display_name = ", ".join(p for p in parts if p)
            formatted.append(
                {
                    "name": item.get("name", query),
                    "display_name": display_name,
                    "latitude": item.get("latitude"),
                    "longitude": item.get("longitude"),
                    "country": item.get("country"),
                    "admin1": item.get("admin1"),
                }
            )
        return {"results": formatted, "error": None}
    except requests.Timeout:
        return {"results": [], "error": "Location search timed out. Please try again."}
    except requests.RequestException as exc:
        return {"results": [], "error": f"Network error during location search: {exc}"}
    except ValueError:
        return {"results": [], "error": "Invalid response from geocoding service."}


def reverse_geocode_details(latitude: float, longitude: float) -> Dict[str, str]:
    """
    Convert latitude and longitude into structured city, state, country, and display_name.
    """
    fallback = f"Coordinates ({latitude:.4f}, {longitude:.4f})"
    try:
        resp = requests.get(
            REVERSE_GEOCODING_URL,
            params={
                "lat": latitude,
                "lon": longitude,
                "format": "jsonv2",
                "zoom": 10,
            },
            headers={"User-Agent": "WeatherMateAI/1.0"},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        address = data.get("address") or {}
        city = (
            address.get("city")
            or address.get("town")
            or address.get("village")
            or address.get("suburb")
            or address.get("county")
            or address.get("state_district")
            or ""
        )
        state = address.get("state") or ""
        country = address.get("country") or ""
        parts = [p for p in (city, state, country) if p]
        display_name = ", ".join(parts) if parts else (data.get("display_name") or fallback)
        return {
            "city": city or display_name,
            "state": state,
            "country": country,
            "display_name": str(display_name),
        }
    except (requests.RequestException, ValueError):
        return {
            "city": fallback,
            "state": "",
            "country": "",
            "display_name": fallback,
        }


def reverse_geocode(latitude: float, longitude: float) -> str:
    """
    Convert latitude and longitude into a readable city/location name.
    Falls back to formatted coordinates if reverse geocoding is unavailable.
    """
    fallback = f"Coordinates ({latitude:.4f}, {longitude:.4f})"
    try:
        resp = requests.get(
            REVERSE_GEOCODING_URL,
            params={
                "lat": latitude,
                "lon": longitude,
                "format": "jsonv2",
                "zoom": 10,
            },
            headers={"User-Agent": "WeatherMateAI/1.0"},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        address = data.get("address") or {}
        city = (
            address.get("city")
            or address.get("town")
            or address.get("village")
            or address.get("suburb")
            or address.get("county")
            or address.get("state_district")
        )
        state = address.get("state")
        country = address.get("country")
        parts = [p for p in (city, state, country) if p]
        if parts:
            return ", ".join(parts)
        display_name = data.get("display_name")
        if display_name:
            return str(display_name)
        return fallback
    except requests.RequestException:
        return fallback
    except ValueError:
        return fallback


def _extract_current_hourly_value(
    hourly: Dict[str, Any], field: str, current_time: Optional[str]
) -> Optional[float]:
    """
    Extract a value from Open-Meteo hourly arrays matching current_time,
    or the first available non-null entry if exact match is missing.
    Distinguishes 0 / 0.0 from None.
    """
    times = hourly.get("time") or []
    values = hourly.get(field) or []
    if not values:
        return None

    if current_time and current_time in times:
        idx = times.index(current_time)
        if idx < len(values):
            return values[idx]

    # Fallback to matching hour prefix (YYYY-MM-DDTHH)
    if current_time and len(current_time) >= 13:
        prefix = current_time[:13]
        for idx, t in enumerate(times):
            if str(t).startswith(prefix) and idx < len(values):
                return values[idx]

    return values[0] if values else None


def fetch_weather(latitude: float, longitude: float) -> Dict[str, Any]:
    """
    Fetch real-time weather data from Open-Meteo Weather API.
    Returns a dict with 'data' (dict or None) and 'error' (str or None).
    Clearly distinguishes None (unavailable) from 0 / 0.0.
    """
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "current": ",".join(
            [
                "temperature_2m",
                "apparent_temperature",
                "relative_humidity_2m",
                "weather_code",
                "wind_speed_10m",
                "precipitation_probability",
                "uv_index",
            ]
        ),
        "hourly": "precipitation_probability,uv_index",
        "forecast_days": 1,
        "timezone": "auto",
    }

    try:
        resp = requests.get(WEATHER_URL, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()
    except requests.Timeout:
        return {"data": None, "error": "Weather API request timed out. Please try again."}
    except requests.RequestException as exc:
        return {"data": None, "error": f"Failed to fetch weather data: {exc}"}
    except ValueError:
        return {"data": None, "error": "Invalid JSON received from Open-Meteo."}

    current = payload.get("current")
    if not isinstance(current, dict):
        return {"data": None, "error": "Weather data is missing from the API response."}

    hourly = payload.get("hourly") or {}
    current_time = current.get("time")

    precip_prob = current.get("precipitation_probability")
    if precip_prob is None:
        precip_prob = _extract_current_hourly_value(
            hourly, "precipitation_probability", current_time
        )

    uv_index = current.get("uv_index")
    if uv_index is None:
        uv_index = _extract_current_hourly_value(hourly, "uv_index", current_time)

    weather_code = current.get("weather_code")
    weather_data = {
        "latitude": payload.get("latitude", latitude),
        "longitude": payload.get("longitude", longitude),
        "timezone": payload.get("timezone"),
        "observation_time": current_time,
        "temperature_c": current.get("temperature_2m"),
        "apparent_temperature_c": current.get("apparent_temperature"),
        "humidity_pct": current.get("relative_humidity_2m"),
        "wind_speed_kmh": current.get("wind_speed_10m"),
        "precipitation_probability_pct": precip_prob,
        "uv_index": uv_index,
        "weather_code": weather_code,
        "condition": decode_weather_code(weather_code),
    }

    return {"data": weather_data, "error": None}


def fetch_full_weather(latitude: float, longitude: float, use_cache_on_error: bool = True) -> Dict[str, Any]:
    """
    Fetch comprehensive Open-Meteo weather:
    - Current weather (temp, feels-like, humidity, wind, precipitation, weather_code, uv_index)
    - Today's & Tomorrow's daily forecast (max/min temp, rain prob, UV max, sunrise, sunset, condition)
    - Next 24h hourly forecast (for charts & best outdoor time analysis)
    Falls back to SQLite weather_cache ONLY if live request fails and cache exists,
    clearly marking data['is_cached'] = True.
    """
    from database import get_weather_cache, save_weather_cache

    params = {
        "latitude": latitude,
        "longitude": longitude,
        "current": ",".join(
            [
                "temperature_2m",
                "apparent_temperature",
                "relative_humidity_2m",
                "precipitation",
                "weather_code",
                "wind_speed_10m",
                "precipitation_probability",
                "uv_index",
            ]
        ),
        "hourly": "temperature_2m,apparent_temperature,precipitation_probability,precipitation,wind_speed_10m,uv_index,weather_code,visibility",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,uv_index_max,sunrise,sunset",
        "forecast_days": 3,
        "timezone": "auto",
    }

    error_msg: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None

    try:
        resp = requests.get(WEATHER_URL, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()
    except requests.Timeout:
        error_msg = "Weather API request timed out. Please check your connection and retry."
    except requests.RequestException as exc:
        error_msg = f"Weather API connection error: {exc}"
    except ValueError:
        error_msg = "Invalid JSON response received from Open-Meteo."

    if payload is None or not isinstance(payload.get("current"), dict):
        if use_cache_on_error:
            cached = get_weather_cache(latitude, longitude)
            if cached:
                return {
                    "data": cached,
                    "error": error_msg or "Live weather unavailable; showing cached data.",
                    "is_cached": True,
                }
        return {
            "data": None,
            "error": error_msg or "Weather data is missing from the API response.",
            "is_cached": False,
        }

    current = payload["current"]
    hourly_raw = payload.get("hourly") or {}
    daily_raw = payload.get("daily") or {}
    current_time = current.get("time")

    precip_prob = current.get("precipitation_probability")
    if precip_prob is None:
        precip_prob = _extract_current_hourly_value(hourly_raw, "precipitation_probability", current_time)

    uv_index = current.get("uv_index")
    if uv_index is None:
        uv_index = _extract_current_hourly_value(hourly_raw, "uv_index", current_time)

    visibility_m = _extract_current_hourly_value(hourly_raw, "visibility", current_time)
    visibility_km = round(float(visibility_m) / 1000.0, 1) if visibility_m is not None else None

    weather_code = current.get("weather_code")
    current_data = {
        "latitude": payload.get("latitude", latitude),
        "longitude": payload.get("longitude", longitude),
        "timezone": payload.get("timezone", "Asia/Kolkata"),
        "observation_time": current_time,
        "temperature_c": current.get("temperature_2m"),
        "apparent_temperature_c": current.get("apparent_temperature"),
        "humidity_pct": current.get("relative_humidity_2m"),
        "wind_speed_kmh": current.get("wind_speed_10m"),
        "precipitation_mm": current.get("precipitation"),
        "precipitation_probability_pct": precip_prob,
        "uv_index": uv_index,
        "visibility_m": visibility_m,
        "visibility_km": visibility_km,
        "weather_code": weather_code,
        "condition": decode_weather_code(weather_code),
    }

    # Parse daily forecasts (index 0 = today, index 1 = tomorrow)
    daily_list: List[Dict[str, Any]] = []
    d_times = daily_raw.get("time") or []
    for idx, date_str in enumerate(d_times):
        def _d(field: str) -> Any:
            arr = daily_raw.get(field) or []
            return arr[idx] if idx < len(arr) else None

        d_code = _d("weather_code")
        daily_list.append(
            {
                "date": date_str,
                "weather_code": d_code,
                "condition": decode_weather_code(d_code),
                "temp_max_c": _d("temperature_2m_max"),
                "temp_min_c": _d("temperature_2m_min"),
                "rain_prob_max_pct": _d("precipitation_probability_max"),
                "precipitation_sum_mm": _d("precipitation_sum"),
                "uv_index_max": _d("uv_index_max"),
                "sunrise": _d("sunrise"),
                "sunset": _d("sunset"),
            }
        )

    # Parse next 24 hours from current_time
    h_times = hourly_raw.get("time") or []
    start_idx = 0
    if current_time and len(current_time) >= 13:
        prefix = current_time[:13]
        for idx, t in enumerate(h_times):
            if str(t).startswith(prefix):
                start_idx = idx
                break

    hourly_list: List[Dict[str, Any]] = []
    for idx in range(start_idx, min(start_idx + 24, len(h_times))):
        def _h(field: str) -> Any:
            arr = hourly_raw.get(field) or []
            return arr[idx] if idx < len(arr) else None

        h_code = _h("weather_code")
        hourly_list.append(
            {
                "time": h_times[idx],
                "temperature_c": _h("temperature_2m"),
                "apparent_temperature_c": _h("apparent_temperature"),
                "precipitation_probability_pct": _h("precipitation_probability"),
                "precipitation_mm": _h("precipitation"),
                "wind_speed_kmh": _h("wind_speed_10m"),
                "uv_index": _h("uv_index"),
                "visibility_m": _h("visibility"),
                "weather_code": h_code,
                "condition": decode_weather_code(h_code),
            }
        )

    full_data = {
        "current": current_data,
        "today": daily_list[0] if len(daily_list) > 0 else None,
        "tomorrow": daily_list[1] if len(daily_list) > 1 else None,
        "daily": daily_list,
        "hourly": hourly_list,
        "is_cached": False,
        "cached_at": None,
    }

    try:
        save_weather_cache(latitude, longitude, full_data)
    except Exception:
        pass

    return {"data": full_data, "error": None, "is_cached": False}
