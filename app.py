import streamlit as st
import requests
import base64
import pydeck as pdk
from google.transit import gtfs_realtime_pb2

# =========================================
# CONFIG
# =========================================
CLIENT_ID = "7131079104864864"
CLIENT_SECRET = "NBybeV2dBi2wx7xbd8Q0bRAYrERP2M"
CITY = "lahti"   # choose from waltti regions


# =========================================
# AUTHENTICATION
# =========================================
def get_auth_header():
    auth_raw = f"{CLIENT_ID}:{CLIENT_SECRET}"
    auth_b64 = base64.b64encode(auth_raw.encode("ascii")).decode("ascii")
    return {"Authorization": f"Basic {auth_b64}"}


# =========================================
# FETCH FUNCTIONS
# =========================================
def fetch_gtfsrt(feed_type="vehicleposition"):
    url = f"https://data.waltti.fi/{CITY}/api/gtfsrealtime/v1.0/feed/{feed_type}"
    headers = get_auth_header()
    return requests.get(url, headers=headers).content


# =========================================
# PARSE FUNCTIONS
# =========================================
def parse_vehicle_positions(binary_data):
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(binary_data)

    vehicles = []
    for entity in feed.entity:
        if entity.HasField("vehicle"):
            v = entity.vehicle

            if v.position.latitude == 0 or v.position.longitude == 0:
                continue

            vehicles.append({
                "lat": v.position.latitude,
                "lon": v.position.longitude,
                "bearing": v.position.bearing,
                "route": v.trip.route_id if v.trip.route_id else "N/A",
                "vehicle_id": v.vehicle.id
            })
    return vehicles


def parse_trip_updates(binary_data):
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(binary_data)

    trips = []
    for entity in feed.entity:
        if entity.HasField("trip_update"):
            t = entity.trip_update
            for stu in t.stop_time_update:
                trips.append({
                    "route": t.trip.route_id,
                    "stop_id": stu.stop_id,
                    "arrival": stu.arrival.time if stu.HasField("arrival") else None,
                    "departure": stu.departure.time if stu.HasField("departure") else None
                })
    return trips


# =========================================
# STREAMLIT UI
# =========================================
st.title("🚍 Lahti Real-Time Bus System (Waltti GTFS-RT API)")

# ---------- VEHICLE POSITION MAP ----------
st.header("1️⃣ Vehicle Real-Time Map")

if st.button("Fetch Real-Time Vehicles"):
    raw = fetch_gtfsrt("vehicleposition")
    vehicles = parse_vehicle_positions(raw)

    st.success(f"Fetched {len(vehicles)} vehicles!")
    st.json(vehicles[:5])  # show few for debug

    if vehicles:
        layer = pdk.Layer(
            "ScatterplotLayer",
            data=vehicles,
            get_position="[lon, lat]",
            get_color="[255, 0, 0, 160]",
            get_radius=40,
        )
        view = pdk.ViewState(
            latitude=vehicles[0]["lat"],
            longitude=vehicles[0]["lon"],
            zoom=12,
            pitch=45
        )
        deck = pdk.Deck(layers=[layer], initial_view_state=view)
        st.pydeck_chart(deck)


# ---------- TRIP UPDATES ----------
st.header("2️⃣ Real-Time Arrival (Trip Update)")

if st.button("Fetch Real-Time Stop Updates"):
    raw = fetch_gtfsrt("tripupdate")
    trip_updates = parse_trip_updates(raw)

    st.success(f"Fetched {len(trip_updates)} real-time updates!")
    st.json(trip_updates[:10])


# ---------- SERVICE ALERTS ----------
st.header("3️⃣ Service Alerts")

if st.button("Fetch Alerts"):
    raw = fetch_gtfsrt("servicealert")
    
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(raw)

    alerts = []
    for entity in feed.entity:
        if entity.HasField("alert"):
            alerts.append(str(entity.alert))

    st.json(alerts)
