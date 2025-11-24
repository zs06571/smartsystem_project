# app_bus_nearby.py
# -------------------------------------------------------
# Lahti 附近公交 + 地图 + 天气 ETA（静态 GTFS 模拟）
# 定位方式：
#   1) 自动定位（浏览器 GPS）- 用户可选只定位一次 / 每次刷新更新
#   2) 手动输入地点名称（Nominatim 地理编码）
# -------------------------------------------------------

import math
import datetime as dt
import pathlib

import pandas as pd
import requests
import streamlit as st
import pydeck as pdk

# 尝试导入浏览器定位
try:
    from streamlit_js_eval import get_geolocation
    GEO_AVAILABLE = True
except Exception:
    GEO_AVAILABLE = False

# =================== 配置 ===================
GTFS_DIR = r"D:\Study File\smartSystem\project\data"  # 你的 GTFS 路径
OPENWEATHER_API_KEY = "99530154f2272c78511392246fc797f3"          # 填你自己的 OpenWeatherMap API key

DEFAULT_LAT = 60.982   # Lahti 大概位置
DEFAULT_LON = 25.661


# =================== 工具函数 ===================
def haversine(lat1, lon1, lat2, lon2):
    """两点球面距离（米）"""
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
    """根据天气类型给一个简单延迟系数"""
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
def load_gtfs(dir_path: str):
    base = pathlib.Path(dir_path)

    def read(name):
        return pd.read_csv(base / name, dtype=str)

    stops = read("stops.txt")
    routes = read("routes.txt")
    trips = read("trips.txt")
    stop_times = read("stop_times.txt")

    stops["stop_lat"] = stops["stop_lat"].astype(float)
    stops["stop_lon"] = stops["stop_lon"].astype(float)
    return stops, routes, trips, stop_times


def fetch_weather(lat, lon):
    """OpenWeatherMap 当前天气"""
    if not OPENWEATHER_API_KEY or OPENWEATHER_API_KEY == "YOUR_OPENWEATHER_KEY":
        return None, None, None, None

    url = (
        "https://api.openweathermap.org/data/2.5/weather"
        f"?lat={lat}&lon={lon}&appid={OPENWEATHER_API_KEY}&units=metric"
    )
    try:
        r = requests.get(url, timeout=5)
        if r.status_code != 200:
            return None, None, None, None
        data = r.json()
        main = data["weather"][0]["main"]
        desc = data["weather"][0]["description"]
        icon = data["weather"][0]["icon"]
        temp = data["main"]["temp"]
        return main, desc, icon, temp
    except Exception:
        return None, None, None, None


def geocode_place(name: str):
    """使用 Nominatim 将地名转换为 (lat, lon)"""
    if not name.strip():
        return None, None
    url = "https://nominatim.openstreetmap.org/search"
    params = {
        "q": name,
        "format": "json",
        "limit": 1,
    }
    headers = {
        "User-Agent": "SmartSystemStudentProject/1.0 (contact@example.com)"
    }
    try:
        r = requests.get(url, params=params, headers=headers, timeout=5)
        if r.status_code != 200:
            return None, None
        data = r.json()
        if not data:
            return None, None
        lat = float(data[0]["lat"])
        lon = float(data[0]["lon"])
        return lat, lon
    except Exception:
        return None, None


# =================== Streamlit 页面 ===================
st.set_page_config(page_title="Lahti Bus Nearby + Weather ETA", layout="wide")
st.title("🚍 Lahti 附近公交 + 地图 + 天气 ETA（静态 GTFS 模拟）")

# 加载 GTFS
try:
    stops, routes, trips, stop_times = load_gtfs(GTFS_DIR)
except Exception as e:
    st.error(f"❌ 无法加载 GTFS 数据，请检查 GTFS_DIR 路径。\n\n错误信息：{e}")
    st.stop()

st.write(
    "流程：选择定位方式 → 获取当前位置 → 显示天气 → 地图上展示附近站点 → "
    "选择一个站点查看经过线路（如 1K / 2 / 1S）和按天气调整后的 ETA。"
)

# ===== ① 定位方式选择 =====
st.markdown("### ① 选择定位方式")

loc_mode = st.radio(
    "定位方式",
    ["自动定位（GPS）", "手动输入地点名称"],
    horizontal=True,
)

loc_lat = None
loc_lon = None
loc_ready = False

# 用 session_state 记住“只定位一次”的结果
if "fixed_location" not in st.session_state:
    st.session_state.fixed_location = None  # (lat, lon)


# ---------- 自动定位 ----------
if loc_mode == "自动定位（GPS）":
    if not GEO_AVAILABLE:
        st.error("当前环境没有安装 `streamlit-js-eval`，无法使用浏览器自动定位。\n"
                 "可以使用：`pip install streamlit-js-eval` 后再试，或改用地名输入。")
    else:
        gps_mode = st.radio(
            "自动定位模式",
            ["只获取一次（锁定位置）", "每次刷新都更新位置"],
            horizontal=True,
        )

        if gps_mode == "只获取一次（锁定位置）":
            # 如果已经锁定过，就直接用
            if st.session_state.fixed_location is not None:
                loc_lat, loc_lon = st.session_state.fixed_location
                loc_ready = True
                st.success(f"已锁定位置：lat={loc_lat:.5f}, lon={loc_lon:.5f}")
                if st.button("🔁 重新获取一次定位（并覆盖锁定位置）"):
                    loc = get_geolocation()
                    if isinstance(loc, dict) and loc.get("coords"):
                        c = loc["coords"]
                        loc_lat = c["latitude"]
                        loc_lon = c["longitude"]
                        st.session_state.fixed_location = (loc_lat, loc_lon)
                        st.success(f"已重新锁定位置：lat={loc_lat:.5f}, lon={loc_lon:.5f}")
                        loc_ready = True
                    else:
                        st.error("浏览器未返回位置信息。")
            else:
                if st.button("📍 获取当前位置并锁定"):
                    loc = get_geolocation()
                    if isinstance(loc, dict) and loc.get("coords"):
                        c = loc["coords"]
                        loc_lat = c["latitude"]
                        loc_lon = c["longitude"]
                        st.session_state.fixed_location = (loc_lat, loc_lon)
                        st.success(f"已锁定位置：lat={loc_lat:.5f}, lon={loc_lon:.5f}")
                        loc_ready = True
                    else:
                        st.error("浏览器未返回位置信息。")

        else:  # 每次刷新都更新位置
            loc = get_geolocation()
            if isinstance(loc, dict) and loc.get("coords"):
                c = loc["coords"]
                loc_lat = c["latitude"]
                loc_lon = c["longitude"]
                st.info(f"本次刷新位置：lat={loc_lat:.5f}, lon={loc_lon:.5f}")
                loc_ready = True
            else:
                st.error("浏览器未返回位置信息。")

# ---------- 手动输入地点名称 ----------
else:
    place_name = st.text_input("请输入地点名称（比如 'Lahti bus station' 或 'LUT University'）")
    if st.button("🔍 地名定位"):
        lat, lon = geocode_place(place_name)
        if lat is None:
            st.error("未找到该地点，请尝试更精确的地名，例如包含城市名。")
        else:
            st.success(f"地名解析成功：lat={lat:.5f}, lon={lon:.5f}")
            st.session_state.fixed_location = (lat, lon)
            loc_lat, loc_lon = lat, lon
            loc_ready = True

    # 如果之前已经有解析好的位置，也继续用
    if not loc_ready and st.session_state.fixed_location is not None:
        loc_lat, loc_lon = st.session_state.fixed_location
        loc_ready = True
        st.info(f"使用上次解析的位置：lat={loc_lat:.5f}, lon={loc_lon:.5f}")

# 若仍拿不到，就给默认值
if not loc_ready:
    loc_lat, loc_lon = DEFAULT_LAT, DEFAULT_LON
    st.warning(f"暂未成功定位，使用 Lahti 默认位置：lat={loc_lat}, lon={loc_lon}")

st.markdown("---")

# ===== ② 显示天气信息 =====
st.markdown("### ② 当前天气信息（基于当前位置）")

main, desc, icon, temp = fetch_weather(loc_lat, loc_lon)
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
    st.info("未能获取天气信息（可能未配置正确的 OpenWeather API key）。")

factor = weather_delay_factor(main)
st.caption(f"当前天气延迟系数（ETA 乘以）：**{factor}**")

st.markdown("---")

# ===== ③ 查找附近站点 + 地图 =====
st.markdown("### ③ 查找附近站点并在地图上显示")

radius = st.slider("搜索半径（米）", 200, 2000, 800, step=100)

if st.button("🔍 搜索附近站点"):
    # 计算每个站点到当前位置的距离
    stops["distance"] = stops.apply(
        lambda r: haversine(loc_lat, loc_lon, r["stop_lat"], r["stop_lon"]), axis=1
    )
    nearby = stops[stops["distance"] <= radius].sort_values("distance")

    # ----- 地图 -----
    st.subheader("🗺 地图（蓝点 = 你，红点 = 附近站点）")

    layers = []

    # 用户位置
    layers.append(
        pdk.Layer(
            "ScatterplotLayer",
            data=[{"lat": loc_lat, "lon": loc_lon}],
            get_position="[lon, lat]",
            get_radius=60,
            get_color=[0, 0, 255],
        )
    )

    # 附近站点
    if not nearby.empty:
        nearby_map = nearby.rename(columns={"stop_lat": "lat", "stop_lon": "lon"})
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                data=nearby_map,
                get_position="[lon, lat]",
                get_radius=35,
                get_color=[255, 0, 0],
                pickable=True,
            )
        )

    view = pdk.ViewState(latitude=loc_lat, longitude=loc_lon, zoom=13)
    st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=view))

    # ----- 站点选择 -----
    if nearby.empty:
        st.warning("该半径内没有发现站点，请尝试增大搜索半径。")
    else:
        nearby["label"] = nearby.apply(
            lambda r: f"{r['stop_name']} ({int(r['distance'])}m)", axis=1
        )
        sel_label = st.selectbox("选择一个站点：", nearby["label"])
        stop_row = nearby[nearby["label"] == sel_label].iloc[0]
        sid = stop_row["stop_id"]
        st.markdown("---")

        # ===== ④ 经过该站点的线路 & ETA =====
        st.markdown(f"### ④ 站点 **{stop_row['stop_name']}** 的线路 & ETA（含天气修正）")

        stimes = stop_times[stop_times["stop_id"] == sid].copy()
        if stimes.empty:
            st.warning("该站点没有时刻表数据。")
        else:
            # 合并 trip & route 信息
            stimes = stimes.merge(trips, on="trip_id").merge(routes, on="route_id")

            current = now_sec()
            stimes["eta_raw"] = stimes["arrival_time"].apply(
                lambda t: (gtfs_time_to_sec(t) - current) % 86400
            )
            stimes["eta_adj"] = stimes["eta_raw"] * factor
            stimes["eta_min"] = stimes["eta_adj"] / 60.0

            # 用 route_short_name 显示公交车名（1K, 2, 1S 等）
            stimes["route_name"] = stimes["route_short_name"].fillna(stimes["route_id"])

            # 每条线路取最近的一班车
            table = (
                stimes.sort_values("eta_adj")
                .groupby("route_name")
                .first()
                .reset_index()[["route_name", "arrival_time", "eta_min"]]
            )

            table = table.rename(
                columns={
                    "route_name": "线路名称（route_short_name）",
                    "arrival_time": "计划到达时间",
                    "eta_min": "ETA（考虑天气，分钟）",
                }
            )
            table["ETA（考虑天气，分钟）"] = table["ETA（考虑天气，分钟）"].map(
                lambda x: f"{x:.1f}"
            )

            st.dataframe(table, use_container_width=True)
            st.caption(
                "说明：ETA 基于静态 GTFS 时刻表，并使用简单天气系数进行调整；"
                "不包含真实车辆 GPS 和实际延误，仅用于 Smart System 课程演示。"
            )
else:
    st.info("点击“🔍 搜索附近站点”开始使用。")
