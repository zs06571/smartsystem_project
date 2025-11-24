# 5.py
# -------------------------------------------------------
# Lahti 附近公交站点 + 天气 ETA（静态 GTFS 模拟）
# 功能：
#   ✔ 自动定位 / 手动输入地点（支持 LUT 名称 + 经纬度）
#   ✔ 地图显示当前位置 + 附近站点
#   ✔ 选择站点 → 显示经过该站的线路 + ETA
#   ✔ 根据当前天气给出延迟概率 & 可能延迟时间，并调整 ETA
# -------------------------------------------------------

import re
import math
import datetime as dt
import pathlib
import random

import pandas as pd
import requests
import streamlit as st
import pydeck as pdk

# 尝试导入自动定位
try:
    from streamlit_js_eval import get_geolocation
    GEO_AVAILABLE = True
except Exception:
    GEO_AVAILABLE = False

# ========== 配置区域 ==========
# 你的 GTFS 解压目录（包含 stops.txt, routes.txt, trips.txt, stop_times.txt）
GTFS_DIR = r"D:\Study File\smartSystem\project\data"

# OpenWeatherMap API（如果暂时没有，可以先不改，天气功能会自动降级）
OPENWEATHER_API_KEY = ""

# Lahti LUT 校区精准坐标（你提供的）
LUT_LAT = 61.00625278532741
LUT_LON = 25.664194225511782

DEFAULT_LAT = LUT_LAT
DEFAULT_LON = LUT_LON


# ========== 通用工具函数 ==========
def haversine(lat1, lon1, lat2, lon2):
    """计算两点之间地球表面距离（米）"""
    R = 6371000
    from math import radians, sin, cos, atan2, sqrt
    phi1, phi2 = radians(lat1), radians(lat2)
    dphi = phi2 - phi1
    dl = radians(lon2 - lon1)
    a = sin(dphi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(dl / 2) ** 2
    return 2 * R * atan2(sqrt(a), sqrt(1 - a))


def gtfs_time_to_sec(t: str) -> int:
    """GTFS 时间 HH:MM:SS 转秒数，允许 24:xx:xx 以上"""
    if pd.isna(t):
        return 0
    parts = t.split(":")
    if len(parts) != 3:
        return 0
    h, m, s = map(int, parts)
    return h * 3600 + m * 60 + s


def current_seconds() -> int:
    """当前时间（当天 0 点起的秒数）"""
    now = dt.datetime.now().time()
    return now.hour * 3600 + now.minute * 60 + now.second


# ========== 天气延迟模型 ==========
# 延迟概率映射
delay_prob_map = {
    "clear": 0.05,
    "clouds": 0.10,
    "mist": 0.25, "fog": 0.25, "haze": 0.25,
    "drizzle": 0.40, "rain": 0.40,
    "snow": 0.60,
    "thunderstorm": 0.80,
    "extreme": 0.95,
}

# 延迟时间范围（分钟）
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
    根据当前天气大类返回 (延迟概率%, 延迟分钟数)
    weather_main 来自 OpenWeatherMap 的 `weather[0].main`
    """
    if not weather_main:
        return 5, 0  # 没有天气信息时，给一个很小的默认值

    key = weather_main.lower()
    prob = delay_prob_map.get(key, 0.10)
    rng = delay_range_map.get(key, (0, 3))
    delay_min = random.randint(rng[0], rng[1])
    return int(prob * 100), delay_min


# ========== GTFS 数据加载 ==========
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


# ========== 地名 & 坐标解析 ==========
def parse_coordinates(text: str):
    """从字符串中解析两个浮点数为经纬度"""
    nums = re.findall(r"[-]?\d+\.\d+", text)
    if len(nums) >= 2:
        return float(nums[0]), float(nums[1])
    return None, None


def geocode_place(name: str):
    """
    智能地名解析：
    1) 包含 LUT 相关词 → 直接返回 Lahti 校区坐标
    2) 文本中包含经纬度 → 直接解析
    3) 调用 Nominatim 做地名解析（加上 Lahti, Finland）
    """
    text = name.lower().strip()

    # 1) LUT Lahti 校区强制修正
    lut_keywords = [
        "lut", "lut university", "lut lahti", "lut campus",
        "lahti lut", "university of technology lahti",
        "lappeenranta university of technology",
    ]
    for kw in lut_keywords:
        if kw in text:
            return LUT_LAT, LUT_LON

    # 2) 经纬度解析
    lat, lon = parse_coordinates(text)
    if lat is not None:
        return lat, lon

    # 3) Nominatim 地名解析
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
    except Exception:
        pass

    return None, None


# ========== 天气获取 ==========
def fetch_weather(lat: float, lon: float):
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
    except Exception:
        return None, None, None, None


# ========== Streamlit 主应用 ==========
st.set_page_config(page_title="Lahti Bus Nearby + Weather ETA", layout="wide")
st.title("🚍 Lahti 公交站点查询 + 天气 ETA（含延迟预测）")

# 加载 GTFS
try:
    stops, routes, trips, stop_times = load_gtfs(GTFS_DIR)
except Exception as e:
    st.error(f"无法加载 GTFS 数据，请检查 GTFS_DIR 路径。\n\n错误信息：{e}")
    st.stop()

# ① 定位方式
st.subheader("① 选择定位方式")

loc_mode = st.radio(
    "定位方式：",
    ["🔵 自动定位（GPS）", "🟢 手动搜索地点"],
    horizontal=True,
)

loc_ready = False
loc_lat, loc_lon = DEFAULT_LAT, DEFAULT_LON

# Session 保存锁定位置
if "fixed_location" not in st.session_state:
    st.session_state.fixed_location = None

# 自动定位模式
if loc_mode.startswith("🔵"):
    if not GEO_AVAILABLE:
        st.error("未安装 streamlit-js-eval，无法自动定位。请使用手动输入模式。")
    else:
        gps_mode = st.radio(
            "自动定位设置：",
            ["只定位一次（锁定）", "每次刷新更新"],
            horizontal=True,
        )

        if gps_mode == "只定位一次（锁定）":
            # 如果已经锁定过位置，优先使用
            if st.session_state.fixed_location:
                loc_lat, loc_lon = st.session_state.fixed_location
                loc_ready = True
                st.info(f"已使用锁定位置：{loc_lat:.5f}, {loc_lon:.5f}")

            if st.button("📍 获取并锁定当前位置"):
                loc = get_geolocation()
                if loc and loc.get("coords"):
                    c = loc["coords"]
                    loc_lat, loc_lon = c["latitude"], c["longitude"]
                    st.session_state.fixed_location = (loc_lat, loc_lon)
                    loc_ready = True
                else:
                    st.warning("浏览器未返回定位信息。")
        else:
            # 每次刷新都更新
            loc = get_geolocation()
            if loc and loc.get("coords"):
                c = loc["coords"]
                loc_lat, loc_lon = c["latitude"], c["longitude"]
                loc_ready = True
            else:
                st.warning("浏览器未返回定位信息，使用默认 LUT 位置。")

# 手动输入模式
else:
    place = st.text_input("请输入地点名称（支持：LUT / 经纬度 / 普通地名）")
    if st.button("🔍 搜索地点"):
        lat, lon = geocode_place(place)
        if lat is not None:
            loc_lat, loc_lon = lat, lon
            st.session_state.fixed_location = (lat, lon)
            loc_ready = True
            st.success(f"已定位到：{lat:.6f}, {lon:.6f}")
        else:
            st.error("无法找到该地点，请尝试修改关键词或输入经纬度。")

# 如果没有成功定位，就使用 LUT 默认位置
if not loc_ready:
    loc_lat, loc_lon = DEFAULT_LAT, DEFAULT_LON

st.markdown("---")

# ② 天气信息 + 延迟预测
st.subheader("② 当前天气 & 预计延迟")

main, desc, icon, temp = fetch_weather(loc_lat, loc_lon)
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
else:
    st.info("暂时无法获取天气信息（可能未设置 OpenWeather API Key）。")

st.info(
    f"""
### 🌦 天气延迟预测（全局）
- 预计出现延迟的概率：**{delay_prob}%**
- 可能的延迟时间：**{delay_min} 分钟**
（下方所有 ETA 均已包含这段额外延迟）
"""
)

st.markdown("---")

# ③ 附近站点 + 地图
st.subheader("③ 附近公交站点 + 地图显示")

radius = st.slider("搜索半径（米）", 200, 3000, 1200, step=100)

# 计算每个站点与当前位置的距离
stops["distance"] = stops.apply(
    lambda r: haversine(loc_lat, loc_lon, r["stop_lat"], r["stop_lon"]),
    axis=1,
)
nearby = stops[stops["distance"] <= radius].sort_values("distance")

# 构建地图层（当前位置 + 附近站点）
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

view_state = pdk.ViewState(latitude=loc_lat, longitude=loc_lon, zoom=13)
st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=view_state))

if nearby.empty:
    st.warning("当前半径内没有站点，请增大搜索范围。")
    st.stop()

# 选择具体站点
nearby["label"] = nearby.apply(
    lambda r: f"{r['stop_name']} ({int(r['distance'])} m)",
    axis=1,
)
sel_label = st.selectbox("请选择一个站点：", nearby["label"])
sel_stop = nearby[nearby["label"] == sel_label].iloc[0]
sid = sel_stop["stop_id"]

st.markdown("---")

# ④ 该站点的线路 + ETA + 天气延迟
st.subheader(f"④ 站点 {sel_stop['stop_name']} 的线路 & ETA（含天气延迟）")

# 找到所有在该站停靠的 trip
stimes = stop_times[stop_times["stop_id"] == sid].copy()
if stimes.empty:
    st.warning("该站点没有时刻表数据。")
    st.stop()

# 合并 trips 和 routes，拿到 route_short_name
stimes = stimes.merge(trips, on="trip_id").merge(routes, on="route_id")

# 计算 ETA（秒）
now_sec = current_seconds()
stimes["arr_sec"] = stimes["arrival_time"].apply(gtfs_time_to_sec)

# 使用“未来差值 + 24 小时取模”方式，避免负数
stimes["eta_raw_sec"] = (stimes["arr_sec"] - now_sec + 86400) % 86400

# 天气额外延迟（秒）
weather_delay_sec = delay_min * 60
stimes["eta_adj_sec"] = stimes["eta_raw_sec"] + weather_delay_sec

# 转为分钟
stimes["eta_raw_min"] = stimes["eta_raw_sec"] / 60.0
stimes["eta_adj_min"] = stimes["eta_adj_sec"] / 60.0

# 选择展示的字段
stimes["route_name"] = stimes["route_short_name"].fillna(stimes["route_id"])

# 每条线路只取最近的一班车
table = (
    stimes.sort_values("eta_adj_sec")
    .groupby("route_name")
    .first()
    .reset_index()
)

table_display = pd.DataFrame({
    "线路": table["route_name"],
    "计划到达时间": table["arrival_time"],
    "ETA（不考虑天气，分钟）": table["eta_raw_min"].map(lambda x: f"{x:.1f}"),
    "ETA（考虑天气，分钟）": table["eta_adj_min"].map(lambda x: f"{x:.1f}"),
})

st.dataframe(table_display, use_container_width=True)
st.caption("⚠ 本系统基于静态 GTFS + 简单天气模型，仅用于课程演示，不代表真实实时到站信息。")
