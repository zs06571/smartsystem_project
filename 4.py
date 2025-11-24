# app_bus_nearby_fixed.py
# -------------------------------------------------------
# Lahti 附近公交 + 地图 + 天气 ETA（静态 GTFS 模拟）
# 修复以下问题：
# 1）切换站点后地图不显示（已修复）
# 2）地名搜索不准（加入 LUT 修正 + fuzzy geocode）
# 3）自动定位更稳定（支持锁定/刷新）
# -------------------------------------------------------

import math
import datetime as dt
import pathlib
import pandas as pd
import requests
import streamlit as st
import pydeck as pdk

# 自动定位支持
try:
    from streamlit_js_eval import get_geolocation
    GEO_AVAILABLE = True
except:
    GEO_AVAILABLE = False

# =================== CONFIG ===================
GTFS_DIR = r"D:\Study File\smartSystem\project\data"
OPENWEATHER_API_KEY = "99530154f2272c78511392246fc797f3"

DEFAULT_LAT = 61.058914
DEFAULT_LON = 28.188940


# =================== 工具函数 ===================
def haversine(lat1, lon1, lat2, lon2):
    R = 6371000
    from math import radians, sin, cos, atan2, sqrt
    phi1, phi2 = radians(lat1), radians(lat2)
    dphi = phi2 - phi1
    dl = radians(lon2 - lon1)
    a = sin(dphi/2)**2 + cos(phi1)*cos(phi2)*sin(dl/2)**2
    return 2 * R * atan2(sqrt(a), sqrt(1-a))


def gtfs_time_to_sec(t):
    if pd.isna(t):
        return 0
    h, m, s = map(int, t.split(":"))
    return h*3600 + m*60 + s


def now_sec():
    n = dt.datetime.now().time()
    return n.hour*3600 + n.minute*60 + n.second


def weather_delay_factor(main):
    if main is None:
        return 1.0
    m = main.lower()
    if "snow" in m:
        return 1.3
    if "rain" in m or "drizzle" in m:
        return 1.2
    if "thunder" in m:
        return 1.4
    if "fog" in m or "mist" in m:
        return 1.15
    return 1.0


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


# 🔵 关键：增强地名解析 + LUT 精准修正
def geocode_place(name: str):
    name = name.strip().lower()
    lut_keywords = ["lut", "lut university",
                    "lappeenranta university of technology"]

    # LUT 修正
    if name in lut_keywords:
        return 61.058914, 28.188940

    # 普通解析
    url = "https://nominatim.openstreetmap.org/search"
    params = {
        "q": name + ", Lappeenranta, Finland",
        "format": "json",
        "limit": 1,
    }
    headers = {"User-Agent": "SmartSystemProjectStudent/1.0"}

    try:
        r = requests.get(url, params=params, headers=headers, timeout=6)
        data = r.json()
        if not data:
            return None, None
        return float(data[0]["lat"]), float(data[0]["lon"])
    except:
        return None, None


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


# =================== APP ===================
st.set_page_config(page_title="Lahti Bus Nearby + Weather", layout="wide")
st.title("🚍 Lahti 巴士附近站点 + 天气 ETA 模拟系统（修正版）")

try:
    stops, routes, trips, stop_times = load_gtfs(GTFS_DIR)
except Exception as e:
    st.error(str(e))
    st.stop()

# ============= ① 定位方式 ===============
st.subheader("① 定位方式")

loc_mode = st.radio(
    "请选择定位方式：",
    ["自动定位（GPS）", "手动输入地点名称"],
    horizontal=True,
)

loc_ready = False
loc_lat, loc_lon = DEFAULT_LAT, DEFAULT_LON

if "fixed_location" not in st.session_state:
    st.session_state.fixed_location = None

# ---------- 自动定位 ----------
if loc_mode == "自动定位（GPS）":
    if not GEO_AVAILABLE:
        st.error("streamlit-js-eval 未安装，无法自动定位")
    else:
        gps_mode = st.radio(
            "自动定位设置",
            ["只定位一次（锁定）", "每次刷新都更新"],
            horizontal=True,
        )

        if gps_mode == "只定位一次（锁定）":
            if st.session_state.fixed_location:
                loc_lat, loc_lon = st.session_state.fixed_location
                loc_ready = True
                st.info(f"已锁定：{loc_lat:.5f}, {loc_lon:.5f}")
            if st.button("📍 获取一次定位"):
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

# ---------- 手动地名搜索 ----------
else:
    place = st.text_input("输入地点名称（如 LUT University）")
    if st.button("🔍 搜索地名"):
        lat, lon = geocode_place(place)
        if lat:
            loc_lat, loc_lon = lat, lon
            st.session_state.fixed_location = (lat, lon)
            loc_ready = True
        else:
            st.error("找不到该位置")

if not loc_ready:
    st.warning("定位失败，使用 LUT 默认位置")
    loc_lat, loc_lon = DEFAULT_LAT, DEFAULT_LON

st.markdown("---")

# ============= ② 天气信息 =============
st.subheader("② 天气信息")

main, desc, icon, temp = fetch_weather(loc_lat, loc_lon)
factor = weather_delay_factor(main)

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
else:
    st.info("天气信息不可用")

st.caption(f"天气延迟系数：{factor}")

st.markdown("---")

# ============= ③ 附近站点查找 =============
st.subheader("③ 附近站点 + 地图显示")

radius = st.slider("半径（米）", 200, 3000, 1200)

stops["distance"] = stops.apply(
    lambda r: haversine(loc_lat, loc_lon, r["stop_lat"], r["stop_lon"]), axis=1
)
nearby = stops[stops["distance"] <= radius].sort_values("distance")

# 用户位置点数据
user_point = [{"lat": loc_lat, "lon": loc_lon}]

# 地图层
map_layers = [
    pdk.Layer(
        "ScatterplotLayer",
        data=user_point,
        get_position="[lon, lat]",
        get_color=[0, 0, 255],
        get_radius=50,
    )
]

# ---------- 展示附近站点 ----------
if not nearby.empty:
    nearby_map = nearby.rename(columns={"stop_lat": "lat", "stop_lon": "lon"})
    map_layers.append(
        pdk.Layer(
            "ScatterplotLayer",
            data=nearby_map,
            get_position="[lon, lat]",
            get_color=[255, 0, 0],
            get_radius=35,
            pickable=True,
        )
    )

# 显示地图（保证切换站点不会消失）
view_state = pdk.ViewState(latitude=loc_lat, longitude=loc_lon, zoom=13)
st.pydeck_chart(pdk.Deck(layers=map_layers, initial_view_state=view_state))

if nearby.empty:
    st.warning("附近没有站点")
    st.stop()

nearby["label"] = nearby.apply(
    lambda r: f"{r['stop_name']} ({int(r['distance'])}m)",
    axis=1,
)

sel_label = st.selectbox("请选择站点：", nearby["label"])
sel_stop = nearby[nearby["label"] == sel_label].iloc[0]
sid = sel_stop["stop_id"]

st.markdown("---")

# ============= ④ 经过该站点的线路 & ETA =============
st.subheader(f"④ 站点 {sel_stop['stop_name']} 的线路与 ETA")

stimes = stop_times[stop_times["stop_id"] == sid].merge(
    trips, on="trip_id").merge(routes, on="route_id")

current = now_sec()
stimes["eta_raw"] = stimes["arrival_time"].apply(
    lambda t: (gtfs_time_to_sec(t) - current) % 86400
)
stimes["eta_adj"] = stimes["eta_raw"] * factor
stimes["eta_min"] = stimes["eta_adj"] / 60.0

stimes["route_name"] = stimes["route_short_name"].fillna(stimes["route_id"])

table = (
    stimes.sort_values("eta_adj")
    .groupby("route_name")
    .first()
    .reset_index()[["route_name", "arrival_time", "eta_min"]]
)

table["eta_min"] = table["eta_min"].map(lambda x: f"{x:.1f} 分钟")
st.dataframe(table, use_container_width=True)
