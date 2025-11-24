# app_simple_bus.py
# -------------------------------------------------------
# 简单版 Lahti 模拟实时公交系统
# 功能：
# 1. 根据用户当前位置找附近公交站
# 2. 用户选择站点后显示所有经过该站点的线路（1K, 1S, 2...）
# 3. 调用 OpenWeather 天气，根据天气给出“调整后”的 ETA
# -------------------------------------------------------

import math
import datetime as dt
import pathlib

import pandas as pd
import requests
import streamlit as st

# ======= 必填配置 =======
GTFS_DIR = r"D:\Study File\smartSystem\project\data"  # 你的 GTFS 解压目录
OPENWEATHER_API_KEY = "99530154f2272c78511392246fc797f3"          # 在这里填你的 OpenWeatherMap key

# ======= 可选：浏览器定位（没有这个包也能跑） =======
try:
    from streamlit_js_eval import get_geolocation  # pip install streamlit-js-eval
    GEO_AVAILABLE = True
except ImportError:
    GEO_AVAILABLE = False


# =====================================================
# 工具函数
# =====================================================
def haversine(lat1, lon1, lat2, lon2):
    """计算两点间球面距离（米）"""
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def gtfs_time_to_sec(t: str) -> int:
    if pd.isna(t):
        return 0
    h, m, s = map(int, str(t).split(":"))
    return h * 3600 + m * 60 + s


def current_seconds() -> int:
    now = dt.datetime.now().time()
    return now.hour * 3600 + now.minute * 60 + now.second


@st.cache_data
def load_gtfs(gtfs_dir: str):
    base = pathlib.Path(gtfs_dir)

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
    """调用 OpenWeatherMap 当前天气"""
    if not OPENWEATHER_API_KEY or OPENWEATHER_API_KEY == "YOUR_OPENWEATHER_KEY":
        return None, None

    try:
        url = (
            "https://api.openweathermap.org/data/2.5/weather"
            f"?lat={lat}&lon={lon}&appid={OPENWEATHER_API_KEY}&units=metric"
        )
        r = requests.get(url, timeout=5)
        if r.status_code != 200:
            return None, None
        data = r.json()
        desc = data["weather"][0]["description"]
        main = data["weather"][0]["main"]
        return main, desc
    except Exception:
        return None, None


def delay_factor_from_weather(main: str) -> float:
    """根据天气类型给一个简单延误系数"""
    if main is None:
        return 1.0
    main = main.lower()
    if "snow" in main:
        return 1.3   # 下雪：+30%
    if "rain" in main or "drizzle" in main:
        return 1.2   # 下雨：+20%
    if "thunder" in main:
        return 1.4   # 雷暴：+40%
    if "fog" in main or "mist" in main:
        return 1.15
    # clear / clouds / others
    return 1.0


# =====================================================
# Streamlit 界面
# =====================================================
st.set_page_config(page_title="Lahti Bus Nearby Stops", layout="centered")
st.title("🚍 Lahti 附近公交 & 天气 ETA（静态 GTFS 模拟）")

try:
    stops, routes, trips, stop_times = load_gtfs(GTFS_DIR)
except Exception as e:
    st.error(f"❌ 无法加载 GTFS 数据，请检查 GTFS_DIR 路径。\n\n错误信息：{e}")
    st.stop()

st.write(
    "功能：根据你的当前位置找到附近公交站；选择站点后，显示经过该站的线路（1K, 1S 等），"
    "并结合当前天气给出**模拟的预计到达时间**（非真实实时数据，仅课程演示用）。"
)

# ------------------ 1. 获取用户位置 ------------------
st.subheader("① 获取当前位置")

col1, col2 = st.columns(2)

with col1:
    if GEO_AVAILABLE:
        if st.button("📍 使用浏览器自动定位"):
            loc = get_geolocation()
        else:
            loc = None
    else:
        st.info("如需浏览器自动定位，可安装：pip install streamlit-js-eval")
        loc = None

with col2:
    default_lat = 60.982  # Lahti 大概位置，可根据需要调整
    default_lon = 25.661
    lat = st.number_input("纬度 lat", value=default_lat, format="%.6f")
    lon = st.number_input("经度 lon", value=default_lon, format="%.6f")

# 如果成功获取浏览器定位，就覆盖手动输入
if GEO_AVAILABLE and isinstance(loc, dict) and loc.get("coords"):
    c = loc["coords"]
    lat = c.get("latitude", lat)
    lon = c.get("longitude", lon)
    st.success(f"已从浏览器获取定位：lat={lat:.5f}, lon={lon:.5f}")

st.markdown("---")

# ------------------ 2. 查找附近站点 ------------------
st.subheader("② 查找附近公交站")

radius_m = st.slider("搜索半径（米）", min_value=200, max_value=2000, value=800, step=100)

if st.button("🔍 搜索附近站点"):
    stops["distance"] = stops.apply(
        lambda r: haversine(lat, lon, r["stop_lat"], r["stop_lon"]), axis=1
    )
    nearby_stops = stops[stops["distance"] <= radius_m].sort_values("distance")

    if nearby_stops.empty:
        st.warning("附近没有找到站点，可以尝试增大搜索半径。")
        selected_stop_id = None
    else:
        st.write(f"在 {radius_m} 米内找到 {len(nearby_stops)} 个站点：")

        nearby_stops["label"] = nearby_stops.apply(
            lambda r: f"{r['stop_name']} ({int(r['distance'])}m)", axis=1
        )

        selected_label = st.selectbox(
            "选择一个站点：",
            nearby_stops["label"].tolist(),
        )
        selected_stop_row = nearby_stops[nearby_stops["label"] == selected_label].iloc[0]
        selected_stop_id = selected_stop_row["stop_id"]
        selected_stop_name = selected_stop_row["stop_name"]
else:
    nearby_stops = None
    selected_stop_id = None

st.markdown("---")

# ------------------ 3. 站点经过线路 + 天气 ETA ------------------
if selected_stop_id:
    st.subheader(f"③ 站点 {selected_stop_name} 的线路 & 预计到达时间")

    # 当站点确定后，查询当前天气
    main_weather, desc_weather = fetch_weather(lat, lon)
    if main_weather:
        st.info(f"当前天气：**{desc_weather}**（{main_weather}）")
    else:
        st.info("当前天气：获取失败或未配置 API key，将按正常天气处理。")

    factor = delay_factor_from_weather(main_weather)

    now_sec = current_seconds()

    # 找到所有经过该站的 stop_times
    stimes = stop_times[stop_times["stop_id"] == selected_stop_id].copy()
    if stimes.empty:
        st.warning("该站点没有找到任何时刻表数据。")
    else:
        # 加上 trip 和 route 信息
        stimes = stimes.merge(trips, on="trip_id").merge(routes, on="route_id")

        # 计算每一条记录的 ETA
        def compute_eta(row):
            sched = gtfs_time_to_sec(row["arrival_time"])
            # 静态表：假设一天循环
            delta = (sched - now_sec) % 86400
            return delta

        stimes["eta_sec"] = stimes.apply(compute_eta, axis=1)
        stimes["eta_adj_sec"] = stimes["eta_sec"] * factor
        stimes["eta_min"] = stimes["eta_adj_sec"] / 60.0

        # 每条线路（route_short_name）取最近的一班车
        stimes["route_name"] = stimes["route_short_name"].fillna(stimes["route_id"])
        grouped = (
            stimes.sort_values("eta_adj_sec")
            .groupby("route_name", as_index=False)
            .first()
        )

        grouped = grouped.sort_values("eta_adj_sec")

        grouped_display = grouped[["route_name", "arrival_time", "eta_min"]].rename(
            columns={
                "route_name": "线路 (route_short_name)",
                "arrival_time": "计划到达时间",
                "eta_min": "ETA（考虑天气，分钟）",
            }
        )

        grouped_display["ETA（考虑天气，分钟）"] = grouped_display[
            "ETA（考虑天气，分钟）"
        ].map(lambda x: f"{x:.1f}")

        st.write("下面是经过该站点的线路及“下一班车”的预计到达时间：")
        st.dataframe(grouped_display, use_container_width=True)

        st.caption(
            "说明：ETA 基于静态时刻表 + 简单天气延迟系数进行估算，"
            "不包含真实 GPS / 实时交通，仅用于 Smart System 课程演示。"
        )
else:
    st.info("先搜索附近站点并选择一个站点，系统才会显示线路和 ETA。")
