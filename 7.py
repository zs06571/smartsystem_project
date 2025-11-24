# 5.py
# ------------------------------------------------------------------
# Lahti Nearby Bus Stops + Weather-Based ETA (Static GTFS Simulation)
#
# Features:
#   ✔ Auto GPS or manual location search (supports LUT name & coords)
#   ✔ Map showing current location + nearby stops
#   ✔ Select a stop → show routes serving that stop + ETA
#   ✔ Weather-based delay probability and delay-adjusted ETA
# ------------------------------------------------------------------

import re
import math
import datetime as dt
import pathlib
import random

import pandas as pd
import requests
import streamlit as st
import pydeck as pdk

# Try importing GPS module
try:
    from streamlit_js_eval import get_geolocation
    GEO_AVAILABLE = True
except Exception:
    GEO_AVAILABLE = False


# ------------------------------ CONFIG ------------------------------
GTFS_DIR = r"/Users/zhaoshuo/Downloads/学习文件/smartSystem/project/data"  # folder containing GTFS txt files
OPENWEATHER_API_KEY = "99530154f2272c78511392246fc797f3"  # optional — if empty, weather features degrade gracefully

# LUT University Lahti campus coordinates (you provided)
LUT_LAT = 61.00625278532741
LUT_LON = 25.664194225511782

DEFAULT_LAT = LUT_LAT
DEFAULT_LON = LUT_LON


# -------------------------- Utility Functions ------------------------
def haversine(lat1, lon1, lat2, lon2):
    """Distance between two lat/lon points (meters)."""
    R = 6371000
    from math import radians, sin, cos, atan2, sqrt
    phi1, phi2 = radians(lat1), radians(lat2)
    dphi = phi2 - phi1
    dl = radians(lon2 - lon1)
    a = sin(dphi / 2)**2 + cos(phi1) * cos(phi2) * sin(dl / 2)**2
    return 2 * R * atan2(sqrt(a), sqrt(1 - a))


def gtfs_time_to_sec(t: str) -> int:
    """Convert GTFS HH:MM:SS → seconds (supports 24+ hours)."""
    if pd.isna(t):
        return 0
    parts = t.split(":")
    if len(parts) != 3:
        return 0
    h, m, s = map(int, parts)
    return h * 3600 + m * 60 + s


def current_seconds() -> int:
    """Seconds since midnight."""
    now = dt.datetime.now().time()
    return now.hour * 3600 + now.minute * 60 + now.second


# --------------------- Weather Delay Model --------------------------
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
    """Return (delay probability %, delay minutes)."""
    if not weather_main:
        return 5, 0
    key = weather_main.lower()
    prob = delay_prob_map.get(key, 0.10)
    rng = delay_range_map.get(key, (0, 3))
    delay_min = random.randint(rng[0], rng[1])
    return int(prob * 100), delay_min


# ------------------------- Load GTFS --------------------------
@st.cache_data
def load_gtfs(dir_path: str):
    base = pathlib.Path(dir_path)

    def read(name: str):
        return pd.read_csv(base / name, dtype=str)

    stops = read("stops.txt")
    routes = read("routes.txt")
    trips = read("trips.txt")
    stop_times = read("stop_times.txt")

    stops["stop_lat"] = stops["stop_lat"].astype(float)
    stops["stop_lon"] = stops["stop_lon"].astype(float)

    return stops, routes, trips, stop_times


# ------------------------ Geocoding ---------------------------
def parse_coordinates(text: str):
    """Extract two floats from text."""
    nums = re.findall(r"[-]?\d+\.\d+", text)
    if len(nums) >= 2:
        return float(nums[0]), float(nums[1])
    return None, None


def geocode_place(name: str):
    """
    Smart geocoder:
    1) If text contains LUT keywords → return LUT Lahti campus
    2) If text contains coordinates → parse directly
    3) Otherwise query Nominatim (Lahti, Finland)
    """
    text = name.lower().strip()

    lut_keywords = [
        "lut", "lut university", "lut lahti", "lut campus",
        "lahti lut", "university of technology lahti",
        "lappeenranta university of technology"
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


# ------------------------- Weather ---------------------------
def fetch_weather(lat: float, lon: float):
    if not OPENWEATHER_API_KEY:
        return None, None, None, None

    url = (
        "https://api.openweathermap.org/data/2.5/weather"
        f"?lat={lat}&lon={lon}&appid={OPENWEATHER_API_KEY}&units=metric"
    )
    try:
        r = requests.get(url, timeout=5).json()
        return (
            r["weather"][0]["main"],
            r["weather"][0]["description"],
            r["weather"][0]["icon"],
            r["main"]["temp"],
        )
    except Exception:
        return None, None, None, None


# ----------------------- Streamlit App ------------------------
st.set_page_config(page_title="Lahti Bus Nearby + Weather ETA", layout="wide")
st.title("🚍 Lahti Bus Stop Finder + Weather-Based ETA")

# Load GTFS
try:
    stops, routes, trips, stop_times = load_gtfs(GTFS_DIR)
except Exception as e:
    st.error(f"Failed to load GTFS data. Check GTFS_DIR.\n\nError: {e}")
    st.stop()


# ------------------------- Location Mode -------------------------
st.subheader("1) Choose Location Mode")

location_mode = st.radio(
    "Location mode:",
    ["🔵 Automatic GPS", "🟢 Manual Location Search"],
    horizontal=True,
)

location_ready = False
location_lat, location_lon = DEFAULT_LAT, DEFAULT_LON

# Session-based optional location lock
if "locked_location" not in st.session_state:
    st.session_state.locked_location = None

# Clear lock button
if st.button("🔄 Clear locked location"):
    st.session_state.locked_location = None
    st.success("Locked location cleared.")

# Automatic GPS mode
if location_mode.startswith("🔵"):

    if not GEO_AVAILABLE:
        st.warning("streamlit-js-eval not installed — GPS unavailable.")
    else:
        gps_mode = st.radio(
            "GPS update method:",
            ["Update on every refresh", "One-time capture (lock)"],
            horizontal=True,
        )

        # Dynamic GPS
        if gps_mode == "Update on every refresh":
            geo = get_geolocation()
            if geo and geo.get("coords"):
                c = geo["coords"]
                location_lat, location_lon = c["latitude"], c["longitude"]
                location_ready = True
            else:
                st.warning("Browser returned no GPS data.")

        # One-time GPS lock
        else:
            if st.session_state.locked_location:
                location_lat, location_lon = st.session_state.locked_location
                location_ready = True
                st.info(f"Using locked location: {location_lat:.5f}, {location_lon:.5f}")
            else:
                if st.button("📍 Capture and lock current GPS location"):
                    geo = get_geolocation()
                    if geo and geo.get("coords"):
                        c = geo["coords"]
                        location_lat, location_lon = c["latitude"], c["longitude"]
                        st.session_state.locked_location = (location_lat, location_lon)
                        location_ready = True
                    else:
                        st.warning("Browser returned no GPS data.")

# Manual search mode
else:
    place = st.text_input("Enter a location name or coordinates:")
    if st.button("🔍 Search"):
        lat, lon = geocode_place(place)
        if lat is not None:
            location_lat, location_lon = lat, lon
            st.session_state.locked_location = (lat, lon)
            location_ready = True
            st.success(f"Location resolved: {lat:.6f}, {lon:.6f}")
        else:
            st.error("Could not resolve this location.")

# Fallback
if not location_ready:
    location_lat, location_lon = DEFAULT_LAT, DEFAULT_LON


st.markdown("---")
st.subheader("2) Current Weather & Delay Prediction")

main, desc, icon, temp = fetch_weather(location_lat, location_lon)
delay_prob, delay_min = predict_weather_delay(main)

if main:
    st.markdown(
        f"""
        <div style="font-size:18px;">
        🌡 Temperature: <b>{temp}°C</b><br>
        ☁ Weather: <b>{desc}</b> ({main})<br>
        <img src="http://openweathermap.org/img/wn/{icon}@2x.png">
        </div>
        """,
        unsafe_allow_html=True,
    )

st.info(
    f"""
### 🌦 Weather Delay Prediction
- Estimated delay probability: **{delay_prob}%**
- Possible delay: **{delay_min} minutes**
(All ETAs below already include this delay.)
"""
)

st.markdown("---")


# ------------------------- Nearby Stops -------------------------
st.subheader("3) Nearby Bus Stops + Map")

radius = st.slider("Search radius (meters)", 200, 3000, 1200, step=100)

stops["distance"] = stops.apply(
    lambda r: haversine(location_lat, location_lon, r["stop_lat"], r["stop_lon"]),
    axis=1,
)
nearby = stops[stops["distance"] <= radius].sort_values("distance")

# Map layers
layers = [
    pdk.Layer(
        "ScatterplotLayer",
        data=[{"lat": location_lat, "lon": location_lon}],
        get_position="[lon, lat]",
        get_radius=60,
        get_color=[0, 0, 255],
    )
]

if not nearby.empty:
    nm = nearby.rename(columns={"stop_lat": "lat", "stop_lon": "lon"})
    layers.append(
        pdk.Layer(
            "ScatterplotLayer",
            data=nm,
            get_position="[lon, lat]",
            get_radius=35,
            get_color=[255, 0, 0],
        )
    )

view_state = pdk.ViewState(latitude=location_lat, longitude=location_lon, zoom=13)
st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=view_state))

if nearby.empty:
    st.warning("No stops found in this radius.")
    st.stop()

# Choose stop
nearby["label"] = nearby.apply(
    lambda r: f"{r['stop_name']} ({int(r['distance'])} m)",
    axis=1,
)
selected_label = st.selectbox("Choose a stop:", nearby["label"])
selected_stop = nearby[nearby["label"] == selected_label].iloc[0]
sid = selected_stop["stop_id"]

st.markdown("---")


# ------------------------- Routes + ETA -------------------------
st.subheader(f"4) Routes at Stop: {selected_stop['stop_name']}")

stimes = stop_times[stop_times["stop_id"] == sid].copy()
if stimes.empty:
    st.warning("No timetable data for this stop.")
    st.stop()

stimes = stimes.merge(trips, on="trip_id").merge(routes, on="route_id")

now_sec = current_seconds()
stimes["arr_sec"] = stimes["arrival_time"].apply(gtfs_time_to_sec)
stimes["eta_raw_sec"] = (stimes["arr_sec"] - now_sec + 86400) % 86400

weather_delay_sec = delay_min * 60
stimes["eta_adj_sec"] = stimes["eta_raw_sec"] + weather_delay_sec

stimes["eta_raw_min"] = stimes["eta_raw_sec"] / 60.0
stimes["eta_adj_min"] = stimes["eta_adj_sec"] / 60.0

stimes["route_name"] = stimes["route_short_name"].fillna(stimes["route_id"])

table = (
    stimes.sort_values("eta_adj_sec")
    .groupby("route_name")
    .first()
    .reset_index()
)

table_display = pd.DataFrame({
    "Route": table["route_name"],
    "Scheduled Arrival": table["arrival_time"],
    "ETA (no weather, min)": table["eta_raw_min"].map(lambda x: f"{x:.1f}"),
    "ETA (weather-adjusted, min)": table["eta_adj_min"].map(lambda x: f"{x:.1f}"),
})

st.dataframe(table_display, use_container_width=True)
st.caption("⚠ Static GTFS + simple weather model. Not real-time information.")
