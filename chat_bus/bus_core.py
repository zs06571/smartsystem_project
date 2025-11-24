# bus_core.py
# ------------------------------------------------------------------
# Core logic extracted from 5.py so that other programs (e.g. Telegram bot)
# can call:
#   - load GTFS
#   - find nearby stops
#   - compute ETA for a stop (with weather delay)
#   - resolve place name → coordinates
# ------------------------------------------------------------------

import re
import datetime as dt
import pathlib
import random
import os

import pandas as pd
import requests

# ====================== CONFIG ======================

# Folder containing GTFS txt files (same as in your 5.py)
GTFS_DIR = r"D:\Study File\smartSystem\project\data"

# Weather API key (you can reuse the same one from 5.py)
OPENWEATHER_API_KEY = os.getenv(
    "OPENWEATHER_API_KEY",
    "99530154f2272c78511392246fc797f3"  # you can change this if needed
)

# LUT University Lahti campus coordinates
LUT_LAT = 61.00625278532741
LUT_LON = 25.664194225511782

DEFAULT_LAT = LUT_LAT
DEFAULT_LON = LUT_LON


# ================== Utility Functions ==================

def haversine(lat1, lon1, lat2, lon2):
    """Distance between two lat/lon points (meters)."""
    R = 6371000
    from math import radians, sin, cos, atan2, sqrt
    phi1, phi2 = radians(lat1), radians(lat2)
    dphi = phi2 - phi1
    dl = radians(lon2 - lon1)
    a = sin(dphi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(dl / 2) ** 2
    return 2 * R * atan2(sqrt(a), sqrt(1 - a))


def gtfs_time_to_sec(t: str) -> int:
    """Convert GTFS HH:MM:SS → seconds (supports 24+ hours)."""
    if pd.isna(t):
        return 0
    parts = str(t).split(":")
    if len(parts) != 3:
        return 0
    h, m, s = map(int, parts)
    return h * 3600 + m * 60 + s


def current_seconds() -> int:
    """Seconds since midnight."""
    now = dt.datetime.now().time()
    return now.hour * 3600 + now.minute * 60 + now.second


# ================== Weather Delay Model ==================

delay_prob_map = {
    "clear": 0.05,
    "clouds": 0.10,
    "mist": 0.25, "fog": 0.25, "haze": 0.25,
    "drizzle": 0.40, "rain": 0.40,
    "snow": 0.60,
    "thunderstorm": 0.80,
    "extreme": 0.95,
}

delay_range_map = {
    "clear": (0, 2),
    "clouds": (0, 3),
    "mist": (1, 6), "fog": (1, 6), "haze": (1, 6),
    "drizzle": (3, 10), "rain": (3, 10),
    "snow": (5, 15),
    "thunderstorm": (5, 20),
    "extreme": (8, 25),
}


def predict_weather_delay(weather_main):
    """
    Return (delay probability %, delay minutes) based on weather main string.
    """
    if not weather_main:
        return 5, 0
    key = weather_main.lower()
    prob = delay_prob_map.get(key, 0.10)
    rng = delay_range_map.get(key, (0, 3))
    delay_min = random.randint(rng[0], rng[1])
    return int(prob * 100), delay_min


def fetch_weather(lat: float, lon: float):
    """
    Fetch current weather from OpenWeatherMap.
    Returns: (main, description, icon, temp_c)
    or (None, None, None, None) on failure.
    """
    if not OPENWEATHER_API_KEY:
        return None, None, None, None

    url = (
        "https://api.openweathermap.org/data/2.5/weather"
        f"?lat={lat}&lon={lon}&appid={OPENWEATHER_API_KEY}&units=metric"
    )
    try:
        r = requests.get(url, timeout=5)
        data = r.json()
        return (
            data["weather"][0]["main"],
            data["weather"][0]["description"],
            data["weather"][0]["icon"],
            data["main"]["temp"],
        )
    except Exception:
        return None, None, None, None


# ================== GTFS Loading ==================

_stops = None
_routes = None
_trips = None
_stop_times = None


def load_gtfs():
    """
    Load GTFS files into global DataFrames (only once).
    """
    global _stops, _routes, _trips, _stop_times
    if _stops is not None:
        return _stops, _routes, _trips, _stop_times

    base = pathlib.Path(GTFS_DIR)

    def read(name: str):
        return pd.read_csv(base / name, dtype=str)

    stops = read("stops.txt")
    routes = read("routes.txt")
    trips = read("trips.txt")
    stop_times = read("stop_times.txt")

    stops["stop_lat"] = stops["stop_lat"].astype(float)
    stops["stop_lon"] = stops["stop_lon"].astype(float)

    _stops, _routes, _trips, _stop_times = stops, routes, trips, stop_times
    return _stops, _routes, _trips, _stop_times


# ================== Geocoding ==================

def parse_coordinates(text: str):
    """Extract two floats from text."""
    nums = re.findall(r"[-]?\d+\.\d+", text)
    if len(nums) >= 2:
        return float(nums[0]), float(nums[1])
    return None, None


def geocode_place(name: str):
    """
    Smart geocoder:
      1) LUT keywords → LUT Lahti campus
      2) Coordinates in text → parse directly
      3) Nominatim search (Lahti, Finland)
    """
    text = name.lower().strip()

    lut_keywords = [
        "lut", "lut university", "lut lahti", "lut campus",
        "lahti lut", "university of technology lahti",
        "lappeenranta university of technology",
    ]

    for kw in lut_keywords:
        if kw in text:
            return LUT_LAT, LUT_LON

    lat, lon = parse_coordinates(text)
    if lat is not None:
        return lat, lon

    url = "https://nominatim.openstreetmap.org/search"
    params = {
        "q": name + ", Lahti, Finland",
        "format": "json",
        "limit": 1,
    }
    headers = {"User-Agent": "SmartSystemProject/1.0"}

    try:
        r = requests.get(url, params=params, headers=headers, timeout=6)
        data = r.json()
        if data:
            return float(data[0]["lat"]), float(data[0]["lon"])
    except Exception:
        pass

    return None, None


# ================== Main Public Functions ==================

def find_nearby_stops(lat: float, lon: float, radius_m: int = 800, max_results: int = 10):
    """
    Find nearby stops within radius (meters).
    Returns a list of dicts:
      [
        {
          "stop_id": ...,
          "stop_name": ...,
          "distance_m": ...,
          "lat": ...,
          "lon": ...
        },
        ...
      ]
    """
    stops, routes, trips, stop_times = load_gtfs()

    df = stops.copy()
    df["distance"] = df.apply(
        lambda r: haversine(lat, lon, r["stop_lat"], r["stop_lon"]),
        axis=1,
    )
    nearby = df[df["distance"] <= radius_m].sort_values("distance")
    if nearby.empty:
        return []

    nearby = nearby.head(max_results).copy()
    results = []
    for _, row in nearby.iterrows():
        results.append(
            {
                "stop_id": row["stop_id"],
                "stop_name": row["stop_name"],
                "distance_m": float(row["distance"]),
                "lat": float(row["stop_lat"]),
                "lon": float(row["stop_lon"]),
            }
        )
    return results


def get_stop_eta(stop_id: str, lat_for_weather: float = None, lon_for_weather: float = None):
    """
    Compute ETA for all routes serving the given stop.
    Includes weather-based delay.
    Returns a dict:
      {
        "weather_main": ...,
        "weather_desc": ...,
        "temp_c": ...,
        "delay_prob_percent": ...,
        "delay_min": ...,
        "routes": [
          {
            "route_name": ...,
            "scheduled_arrival": "HH:MM:SS",
            "eta_raw_min": float,
            "eta_weather_min": float
          },
          ...
        ]
      }
    """
    stops, routes, trips, stop_times = load_gtfs()

    # Weather
    if lat_for_weather is None or lon_for_weather is None:
        lat_for_weather, lon_for_weather = DEFAULT_LAT, DEFAULT_LON

    main, desc, icon, temp = fetch_weather(lat_for_weather, lon_for_weather)
    delay_prob, delay_min = predict_weather_delay(main)
    weather_delay_sec = delay_min * 60

    # Timetable for this stop
    stimes = stop_times[stop_times["stop_id"] == stop_id].copy()
    if stimes.empty:
        return {
            "weather_main": main,
            "weather_desc": desc,
            "temp_c": temp,
            "delay_prob_percent": delay_prob,
            "delay_min": delay_min,
            "routes": [],
        }

    # Merge trips and routes
    stimes = stimes.merge(trips, on="trip_id").merge(routes, on="route_id")

    now_sec = current_seconds()
    stimes["arr_sec"] = stimes["arrival_time"].apply(gtfs_time_to_sec)
    stimes["eta_raw_sec"] = (stimes["arr_sec"] - now_sec + 86400) % 86400
    stimes["eta_adj_sec"] = stimes["eta_raw_sec"] + weather_delay_sec

    stimes["eta_raw_min"] = stimes["eta_raw_sec"] / 60.0
    stimes["eta_adj_min"] = stimes["eta_adj_sec"] / 60.0

    stimes["route_name"] = stimes["route_short_name"].fillna(stimes["route_id"])

    # For each route, keep only the soonest arrival
    table = (
        stimes.sort_values("eta_adj_sec")
        .groupby("route_name")
        .first()
        .reset_index()
    )

    routes_out = []
    for _, row in table.iterrows():
        routes_out.append(
            {
                "route_name": row["route_name"],
                "scheduled_arrival": row["arrival_time"],
                "eta_raw_min": float(row["eta_raw_min"]),
                "eta_weather_min": float(row["eta_adj_min"]),
            }
        )

    return {
        "weather_main": main,
        "weather_desc": desc,
        "temp_c": temp,
        "delay_prob_percent": delay_prob,
        "delay_min": delay_min,
        "routes": routes_out,
    }


if __name__ == "__main__":
    # Simple manual test
    print("Loading GTFS and testing nearby stops around LUT...")
    nearby = find_nearby_stops(LUT_LAT, LUT_LON, radius_m=1000)
    print("Nearby stops:", nearby[:3])

    if nearby:
        first_stop = nearby[0]["stop_id"]
        eta_info = get_stop_eta(first_stop, LUT_LAT, LUT_LON)
        print("ETA for stop", first_stop)
        print(eta_info)
