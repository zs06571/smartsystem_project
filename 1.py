# app_simulated_bus.py
# -------------------------------------------------------
# 使用静态 GTFS 数据模拟“实时公交”（Lahti 版本）
# 包含功能：
# ✔ 模拟车辆移动
# ✔ 查找附近站点
# ✔ 查看站点经过线路 & ETA
# -------------------------------------------------------

import datetime as dt
import pathlib
import math

import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st


# ===== 修改这里为你的 GTFS 解压目录 =====
GTFS_DIR = r"D:\Study File\smartSystem\project\data"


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
    """GTFS HH:MM:SS → 秒数（允许 >24 小时）"""
    if pd.isna(t):
        return 0
    h, m, s = map(int, t.split(":"))
    return h * 3600 + m * 60 + s


def current_seconds() -> int:
    now = dt.datetime.now().time()
    return now.hour * 3600 + now.minute * 60 + now.second


# =====================================================
# 加载 GTFS
# =====================================================
@st.cache_data
def load_gtfs(gtfs_dir: str):
    base = pathlib.Path(gtfs_dir)

    def read(name):
        return pd.read_csv(base / name, dtype=str)

    stops = read("stops.txt")
    routes = read("routes.txt")
    trips = read("trips.txt")
    stop_times = read("stop_times.txt")
    shapes = read("shapes.txt")

    # 转换类型
    stops["stop_lat"] = stops["stop_lat"].astype(float)
    stops["stop_lon"] = stops["stop_lon"].astype(float)
    shapes["shape_pt_lat"] = shapes["shape_pt_lat"].astype(float)
    shapes["shape_pt_lon"] = shapes["shape_pt_lon"].astype(float)
    shapes["shape_pt_sequence"] = shapes["shape_pt_sequence"].astype(int)
    stop_times["stop_sequence"] = stop_times["stop_sequence"].astype(int)

    return stops, routes, trips, stop_times, shapes


# =====================================================
# Streamlit 主界面
# =====================================================
st.set_page_config(page_title="Lahti Simulated Real-Time Bus", layout="wide")

st.title("🚍 Lahti 模拟实时公交系统（基于静态 GTFS）")

try:
    stops, routes, trips, stop_times, shapes = load_gtfs(GTFS_DIR)
except Exception as e:
    st.error(f"❌ 无法加载 GTFS 数据，请检查路径：{GTFS_DIR}\n\n错误信息：{e}")
    st.stop()

st.sidebar.header("🧭 功能菜单")


# =====================================================
# 📍 功能 1：查找附近站点
# =====================================================
st.sidebar.subheader("📍 查找附近站点")

user_lat = st.sidebar.number_input("你的纬度 (lat)", value=60.982, format="%.6f")
user_lon = st.sidebar.number_input("你的经度 (lon)", value=25.661, format="%.6f")

selected_stop = None

if st.sidebar.button("查找附近站点"):
    stops["distance"] = stops.apply(
        lambda r: haversine(user_lat, user_lon, r["stop_lat"], r["stop_lon"]),
        axis=1,
    )
    nearest = stops.sort_values("distance").head(8)

    st.sidebar.write("### 🚌 最近站点：")
    for _, r in nearest.iterrows():
        st.sidebar.write(f"**{r['stop_name']}**（{int(r['distance'])} 米）")

    selected_stop = st.sidebar.selectbox(
        "选择站点查看经过线路：",
        nearest["stop_name"].tolist()
    )


# =====================================================
# 🚌 功能 2：站点详情（线路、ETA）
# =====================================================
if selected_stop:
    st.subheader(f"🚏 站点：{selected_stop}")

    stop_row = stops[stops["stop_name"] == selected_stop].iloc[0]
    stop_id_selected = stop_row["stop_id"]

    # 找到所有经过该站点的 trip
    trips_at_stop = stop_times[stop_times["stop_id"] == stop_id_selected]

    merged = trips_at_stop.merge(trips, on="trip_id").merge(routes, on="route_id")

    now_sec = current_seconds()

    def calc_eta(row):
        dep = gtfs_time_to_sec(row["arrival_time"])
        return (dep - now_sec) % 86400

    merged["ETA_sec"] = merged.apply(calc_eta, axis=1)
    merged["ETA_min"] = merged["ETA_sec"] / 60

    merged = merged.sort_values("ETA_sec")

    st.write("### ⏳ 预计到达时间（模拟 ETA）")
    st.dataframe(
        merged[[
            "route_short_name", "route_long_name",
            "trip_id", "arrival_time", "ETA_min"
        ]].rename(columns={"ETA_min": "ETA（分钟）"}),
        use_container_width=True
    )

    # 地图显示站点位置
    stop_layer = pdk.Layer(
        "ScatterplotLayer",
        data=[{"lat": stop_row["stop_lat"], "lon": stop_row["stop_lon"]}],
        get_position="[lon, lat]",
        get_radius=60,
        get_color=[0, 255, 0],
    )
    stop_view = pdk.ViewState(
        latitude=stop_row["stop_lat"],
        longitude=stop_row["stop_lon"],
        zoom=14
    )
    st.pydeck_chart(pdk.Deck(layers=[stop_layer], initial_view_state=stop_view))


# =====================================================
# 🚍 功能 3：模拟车辆沿线路移动（你的原始功能保留）
# =====================================================
st.header("🚍 模拟车辆沿线路移动（选择线路 + Trip）")

routes["label"] = routes.apply(
    lambda r: f"{r.get('route_short_name','')} - {r.get('route_long_name','')} ({r['route_id']})",
    axis=1,
)
route_label = st.selectbox("选择线路", routes["label"])

route_row = routes[routes["label"] == route_label].iloc[0]
route_id = route_row["route_id"]

route_trips = trips[trips["route_id"] == route_id].head(20).copy()
route_trips["trip_label"] = route_trips.apply(
    lambda r: f"{r['trip_id']} (shape_id={r['shape_id']})",
    axis=1,
)

trip_label = st.selectbox("选择 Trip（用于地图模拟）", route_trips["trip_label"])
trip_row = route_trips[route_trips["trip_label"] == trip_label].iloc[0]

trip_id = trip_row["trip_id"]
shape_id = trip_row["shape_id"]

# 获取 stops for trip
trip_stops = stop_times[stop_times["trip_id"] == trip_id].sort_values("stop_sequence")
trip_stops["dep_sec"] = trip_stops["departure_time"].apply(gtfs_time_to_sec)

t0 = trip_stops["dep_sec"].min()
t_last = trip_stops["dep_sec"].max()
duration = t_last - t0 if t_last > t0 else 1

now_sec = current_seconds()
virtual_t = now_sec % duration
progress = virtual_t / duration

shape_points = shapes[shapes["shape_id"] == shape_id].sort_values("shape_pt_sequence")

n_pts = len(shape_points)
idx = min(int(progress * (n_pts - 1)), n_pts - 1)

bus_lat = shape_points.iloc[idx]["shape_pt_lat"]
bus_lon = shape_points.iloc[idx]["shape_pt_lon"]

st.write(f"当前行程进度：{progress*100:.1f}%")

path_data = [{"path": shape_points[["shape_pt_lon", "shape_pt_lat"]].values.tolist()}]
bus_data = [{"lon": bus_lon, "lat": bus_lat, "tooltip": f"Trip {trip_id}"}]

path_layer = pdk.Layer(
    "PathLayer",
    data=path_data,
    get_path="path",
    get_width=4,
    get_color=[0, 100, 255],
)
bus_layer = pdk.Layer(
    "ScatterplotLayer",
    data=bus_data,
    get_position="[lon, lat]",
    get_color=[255, 0, 0],
    get_radius=40,
)

view = pdk.ViewState(latitude=bus_lat, longitude=bus_lon, zoom=13, pitch=45)
st.pydeck_chart(pdk.Deck(layers=[path_layer, bus_layer], initial_view_state=view))
