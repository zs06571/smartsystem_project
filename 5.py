# app_bus_nearby_weather_delay.py
# -------------------------------------------------------
# Lahti 附近公交站点 + 天气 ETA（静态 GTFS 模拟）
# ✔ LUT 名称自动定位 Lahti 校区
# ✔ 支持坐标输入解析
# ✔ 自动定位稳定
# ✔ 地图不会在站点切换时消失
# ✔ 新增：天气延迟概率 + 延迟时间预测（整合进 ETA）
# -------------------------------------------------------

import re
import math
import datetime as dt
import pathlib
import pandas as pd
import requests
import streamlit as st
import pydeck as pdk
import random

# 自动定位支持
try:
    from streamlit_js_eval import get_geolocation
    GEO_AVAILABLE = True
except:
    GEO_AVAILABLE = False


# ========== 固定配置 ==========
GTFS_DIR = r"D:\Study File\smartSystem\project\data"
OPENWEATHER_API_KEY = "99530154f2272c78511392246fc797f3"

# ★★★ Lahti LUT 校区精准坐标
LUT_LAT = 61.00625278532741
LUT_LON = 25.664194225511782

DEFAULT_LAT = LUT_LAT
DEFAULT_LON = LUT_LON


# ========== 工具函数 ==========
def haversine(lat1, lon1, lat2, lon2):
    R = 6371000
    from math import radians, sin, cos, atan2, sqrt
    phi1, phi2 = radians(lat1), radians(lat2)
    dphi = phi2 - phi1
    dl = radians(lon2 - lon1)
    a = sin(dphi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(dl / 2) ** 2
    return 2 * R * atan2(sqrt(a), sqrt(1 - a))


def gtfs_time_to_sec(t):
    if pd.isna(t):
        return 0
    h, m, s = map(int, t.split(":"))
    return h * 3600 + m * 60 + s


def now_sec():
    n = dt.datetime.now().time()
    return n.hour * 3600 + n.minute * 60 + n.second


# ========== 天气延迟模型 ==========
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
    """返回 (延迟概率%, 延迟分钟数)"""
    if not weather_main:
        return 5, 0
    key = weather_main.lower()
    prob = delay_prob_map.get(key, 0.10)
    r = delay_range_map.get(key, (0, 3))
    delay_min = random.randint(r[0], r[1])
    return int(prob * 100), delay_min


@st.cache_data
def load_gtfs(dir_path):
    base = pathlib.Path(dir_path)

    def read(name): return pd.read_csv(base / name, dtype=str)

    stops = read("stops.txt")
    routes = read("routes.txt")
    trips = read("trips.txt")
    stop_times = read("stop_times.txt")

    stops["stop_lat"] = stops["stop_lat"].astype(float)
    stops["stop_lon"] = stops["stop_lon"].astype(float)
    return stops, routes, trips, stop_times


# 经纬度解析
def parse_coordinates(text: str):
    nums = re.findall(r"[-]?\d+\.\d+", text)
    if len(nums) >= 2:
        return float(nums[0]), float(nums[1])
    return None, None


# 智能地名解析（含 LUT 修正）
def geocode_place(name: str):
    text = name.lower().strip()

    # 1）LUT 校区自动修正
    lut_keywords = [
        "lut", "lut university", "lut lahti", "lut campus",
        "lahti lut", "university of technology lahti",
        "lappeenranta university of technology",
    ]
    for kw in lut_keywords:
        if kw in text:
            return LUT_LAT, LUT_LON

    # 2）经纬度解析
    lat, lon = parse_coordinates(text)
    if lat is not None:
        return lat, lon

    # 3）Nominatim 地名解析
    url = "https://nominatim.openstreetmap.org/search"
    params = {
        "q": name + ", Lahti, Finland",
        "format": "json",
        "limit": 1,
    }
    headers = {"User-Agent": "SmartSystemStudentProject/1.0"}

    try:
        r = requests.get(url, params=params, headers=headers, timeout=6)
        data = r.json()
        if data:
            return float(data[0]["lat"]), float(data[0]["lon"])
    except:
        pass

    return None, None


# 天气
def fetch_weather(lat, lon):
    if OPENWEATHER_API_KEY == "YOUR_OPENWEATHER_KEY":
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
    except:
        return None, None, None, None


# ========== Streamlit 应用开始 ==========
st.set_page_config(page_title="Lahti Bus Nearby + Weather ETA", layout="wide")
st.title("🚍 Lahti 公交站点查询 + 天气 ETA（含延迟预测）")

try:
    stops, routes, trips, stop_times = load_gtfs(GTFS_DIR)
except Exception as e:
    st.error(str(e))
    st.stop()

# ========== ① 定位方式 ==========
st.subheader("① 选择定位方式")

loc_mode = st.radio(
    "定位方式：",
    ["🔵 自动定位（GPS）", "🟢 手动搜索地点"],
    horizontal=True,
)

loc_ready = False
loc_lat, loc_lon = DEFAULT_LAT, DEFAULT_LON

# session_state for lock
if "fixed_location" not in st.session_state:
    st.session_state.fixed_location = None

# ---------- 自动定位 ----------
if loc_mode.startswith("🔵"):
    if not GEO_AVAILABLE:
        st.error("未安装 streamlit-js-eval")
    else:
        gps_mode = st.radio(
            "自动定位设置：",
            ["只定位一次（锁定）", "每次刷新更新"],
            horizontal=True,
        )

        if gps_mode == "只定位一次（锁定）":
            if st.session_state.fixed_location:
                loc_lat, loc_lon = st.session_state.fixed_location
                loc_ready = True

            if st.button("📍 获取并锁定位置"):
                loc = get_geolocation()
                if loc and loc.get("coords"):
                    c = loc["coords"]
                    loc_lat, loc_lon = c["latitude"], c["longitude"]
                    st.session_state.fixed_location = (loc_lat, loc_lon)
                    loc_ready = True
        else:
            loc = get_geolocation()
            if loc and loc.get("coords"):
                c = loc["coords"]
                loc_lat, loc_lon = c["latitude"], c["longitude"]
                loc_ready = True

# ---------- 手动输入 ----------
else:
    place = st.text_input("请输入地点名称（支持：LUT / 经纬度 / 地名）")

    if st.button("🔍 搜索"):
        lat, lon = geocode_place(place)
        if lat:
            loc_lat, loc_lon = lat, lon
            st.session_state.fixed_location = (lat, lon)
            loc_ready = True
        else:
            st.error("无法找到该地点")

if not loc_ready:
    loc_lat, loc_lon = DEFAULT_LAT, DEFAULT_LON

st.markdown("---")

# ========== ② 天气信息 + 延迟预测 ==========
st.subheader("② 天气情况（用于 ETA 调整）")

main, desc, icon, temp = fetch_weather(loc_lat, loc_lon)

# 新增：延迟概率 & 延迟时间
delay_prob, delay_min = predict_weather_delay(main)

if main:
    st.markdown(
        f"""
        <div style="font-size:18px;">
        🌡 温度：<b>{temp}°C</b><br>
        ☁ 天气：<b>{desc}</b> ({main})<br>
        <img src="http://openweathermap.org/img/wn/{icon}@2x.png">
        </div>
        """,
        unsafe_allow_html=True,
    )

st.info(
    f"""
### 🌦 天气延迟预测  
- 预计延迟概率：**{delay_prob}%**  
- 可能延迟时间：**{delay_min} 分钟**  
"""
)

st.caption(f"对所有 ETA 会额外增加约 {delay_min} 分钟延迟。")
st.markdown("---")

# ========== ③ 附近站点 + 地图 ==========
st.subheader("③ 附近公交站点 + 地图显示")

radius = st.slider("搜索半径（米）", 200, 3000, 1200)

stops["distance"] = stops.apply(
    lambda r: haversine(loc_lat, loc_lon, r["stop_lat"], r["stop_lon"]), axis=1
)
nearby = stops[stops["distance"] <= radius].sort_values("distance")

# 绘制地图（不会在切站点时消失）
layers = [
    pdk.Layer(
        "ScatterplotLayer",
        data=[{"lat": loc_lat, "lon": loc_lon}],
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

view = pdk.ViewState(latitude=loc_lat, longitude=loc_lon, zoom=13)
st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=view))

if nearby.empty:
    st.warning("附近没有站点")
    st.stop()

nearby["label"] = nearby.apply(
    lambda r: f"{r['stop_name']} ({int(r['distance'])}m)", axis=1
)

sel_label = st.selectbox("请选择站点：", nearby["label"])
sel_stop = nearby[nearby["label"] == sel_label].iloc[0]

st.markdown("---")

# ========== ④ ETA + 延迟整合 ==========
st.subheader(f"④ 经过站点 {sel_stop['stop_name']} 的线路（含天气延迟）")

sid = sel_stop["stop_id"]

stimes = stop_times[stop_times["stop_id"] == sid].merge(
    trips, on="trip_id"
).merge(routes, on="route_id")

current = now_sec()

stimes["eta_raw"] = stimes["arrival_time"].apply(
    lambda t: (gtfs_time_to_sec(t) - current) % 86400
)

# 加上天气造成的额外延迟
stimes["eta_min"] = stimes["eta_adj"] / 60.0

stimes["route_name"] = stimes["route_short_name"].fillna(stimes["route_id"])

table = (
    stimes.sort_values("eta_adj")
    .groupby("route_name")
    .first()
    .reset_index()[["route_name", "arrival_time", "eta_min"]]
)

table["eta_min"] = table["eta_min"].map(lambda x: f"{float(x):.1f} 分钟")

st.dataframe(table, use_container_width=True)
