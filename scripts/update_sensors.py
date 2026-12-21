import json
import math
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "exposure_data.json"
AIRBOX_URL = "https://pm25.lass-net.org/data/last-all-airbox.json"


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    to_rad = math.pi / 180.0
    dlat = (lat2 - lat1) * to_rad
    dlon = (lon2 - lon1) * to_rad
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1 * to_rad) * math.cos(lat2 * to_rad) * math.sin(dlon / 2) ** 2
    )
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def idw(lat: float, lon: float, points: list[dict], key: str, k: int = 5) -> float:
    if not points:
        return 0.0
    dists = []
    for pt in points:
        d = max(15.0, haversine_m(lat, lon, pt["lat"], pt["lon"]))
        dists.append((d, pt[key]))
    dists.sort(key=lambda x: x[0])
    nearest = dists[:k]
    num = sum((1.0 / (d * d)) * val for d, val in nearest)
    den = sum(1.0 / (d * d) for d, _ in nearest)
    return round(num / den, 2) if den > 0 else 0.0


def heat_index_c(temp_c: float, rh: float) -> float:
    t_f = temp_c * 9.0 / 5.0 + 32.0
    if t_f < 80.0:
        hi_f = 0.5 * (t_f + 61.0 + ((t_f - 68.0) * 1.2) + (rh * 0.094))
    else:
        hi_f = (
            -42.379
            + 2.04901523 * t_f
            + 10.14333127 * rh
            - 0.22475541 * t_f * rh
            - 0.00683783 * (t_f**2)
            - 0.05481717 * (rh**2)
            + 0.00122874 * (t_f**2) * rh
            + 0.00085282 * t_f * (rh**2)
            - 0.00000199 * (t_f**2) * (rh**2)
        )
    return round((hi_f - 32.0) * 5.0 / 9.0, 1)


def risk_level(score: float) -> str:
    if score < 35:
        return "低風險"
    if score < 55:
        return "中低"
    if score < 75:
        return "中高"
    return "高風險"


def fetch_moenv_stations(api_key: str) -> tuple[list[dict], list[dict]]:
    if not api_key:
        return [], []
    url = f"https://data.moenv.gov.tw/api/v2/aqx_p_432?format=json&limit=100&api_key={api_key}"
    req = urllib.request.Request(url, headers={"User-Agent": "taipei-running-exposure-bot/2.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        records = json.loads(resp.read().decode("utf-8"))

    pts = []
    features = []
    for st in records:
        if not st.get("latitude") or not st.get("longitude"):
            continue
        lat = float(st["latitude"])
        lon = float(st["longitude"])
        if 25.00 <= lat <= 25.12 and 121.48 <= lon <= 121.62:
            raw_pm = st.get("pm2.5", "")
            pm_val = float(raw_pm) if raw_pm not in ("", None) else None
            if pm_val is not None:
                pts.append({"name": st.get("sitename", ""), "lat": lat, "lon": lon, "pm25": pm_val})
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                    "properties": {
                        "name": str(st.get("sitename", "")),
                        "aqi": str(st.get("aqi", "")),
                        "pm25": pm_val,
                        "pm10": str(st.get("pm10", "")),
                        "o3": str(st.get("o3", "")),
                        "status": str(st.get("status", "")),
                        "publishtime": str(st.get("publishtime", "")),
                        "label": f"{st.get('sitename', '')} ({raw_pm})",
                    },
                }
            )
    return pts, features


def main() -> None:
    with DATA_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)

    moenv_key = os.environ.get("MOENV_API_KEY", "").strip()
    moenv_pts: list[dict] = []
    moenv_features: list[dict] = []
    try:
        moenv_pts, moenv_features = fetch_moenv_stations(moenv_key)
    except Exception as exc:
        print(f"Warning: MOENV fetch failed, falling back to AirBox only: {exc}")

    req = urllib.request.Request(AIRBOX_URL, headers={"User-Agent": "taipei-running-exposure-bot/2.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        airbox = json.loads(resp.read().decode("utf-8"))

    taipei_raw = [
        s
        for s in airbox.get("feeds", [])
        if 25.00 <= float(s.get("gps_lat", 0)) <= 25.10
        and 121.49 <= float(s.get("gps_lon", 0)) <= 121.60
    ]

    dropped_pm = dropped_temp = dropped_rh = 0
    pm_sensors = []
    temp_rh_sensors = []
    display_sensors = []

    for s in taipei_raw:
        pm_val = s.get("s_d0")
        t_val = s.get("s_t0")
        rh_val = s.get("s_h0")

        pm_ok = pm_val is not None and 0.0 < float(pm_val) <= 300.0
        t_ok = t_val is not None and 5.0 <= float(t_val) <= 45.0
        rh_ok = rh_val is not None and 10.0 < float(rh_val) < 99.5

        if not pm_ok:
            dropped_pm += 1
        if not t_ok:
            dropped_temp += 1
        if not rh_ok:
            dropped_rh += 1

        lat = float(s["gps_lat"])
        lon = float(s["gps_lon"])

        if pm_ok:
            pm_sensors.append({"name": s.get("SiteName", ""), "lat": lat, "lon": lon, "pm25": float(pm_val)})

        cal_temp = round(max(5.0, float(t_val) - 3.0), 1) if t_ok else None
        if t_ok and rh_ok:
            temp_rh_sensors.append(
                {"name": s.get("SiteName", ""), "lat": lat, "lon": lon, "temp": cal_temp, "rh": float(rh_val)}
            )

        if pm_ok or (t_ok and rh_ok):
            display_sensors.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                    "properties": {
                        "name": str(s.get("SiteName", "")),
                        "pm25": round(float(pm_val), 1) if pm_ok else None,
                        "temp": cal_temp,
                        "rh": round(float(rh_val), 1) if rh_ok else None,
                        "time": str(s.get("time", "")),
                    },
                }
            )

    if len(pm_sensors) < 5:
        pm_sensors = [
            {
                "name": s.get("SiteName", ""),
                "lat": float(s["gps_lat"]),
                "lon": float(s["gps_lon"]),
                "pm25": max(1.0, float(s.get("s_d0", 1.0))),
            }
            for s in taipei_raw
            if s.get("s_d0") is not None and 0.0 <= float(s.get("s_d0")) <= 300.0
        ]

    use_dual = len(moenv_pts) >= 3
    if use_dual:
        avg_m = sum(p["pm25"] for p in moenv_pts) / len(moenv_pts)
        avg_a = sum(p["pm25"] for p in pm_sensors) / max(1, len(pm_sensors))
        cal_ratio = round(min(4.0, max(0.5, avg_m / avg_a)), 2) if avg_a > 0.1 else 1.0
    else:
        cal_ratio = 1.0

    scenarios = [
        {"id": "06:00", "pmMult": 0.85, "tempDelta": -2.5, "rhDelta": 6.0},
        {"id": "12:00", "pmMult": 1.05, "tempDelta": 3.5, "rhDelta": -8.0},
        {"id": "18:00", "pmMult": 1.30, "tempDelta": -1.0, "rhDelta": 2.0},
    ]

    for route in data["routes"]:
        base_features = route["scenarios"]["06:00"]["geojson"]["features"]
        new_scenarios = {}
        for sc in scenarios:
            feats = []
            pm_sum = hi_sum = score_sum = 0.0
            max_pm = 0.0
            max_hi = -99.0

            for bf in base_features:
                coords = bf["geometry"]["coordinates"]
                mid_pt = coords[len(coords) // 2]
                mid_lon, mid_lat = float(mid_pt[0]), float(mid_pt[1])

                a_pm = idw(mid_lat, mid_lon, pm_sensors, "pm25", 5)
                if use_dual:
                    m_pm = idw(mid_lat, mid_lon, moenv_pts, "pm25", 3)
                    base_pm = 0.70 * m_pm + 0.30 * (a_pm * cal_ratio)
                else:
                    base_pm = a_pm

                base_temp = idw(mid_lat, mid_lon, temp_rh_sensors, "temp", 5)
                base_rh = idw(mid_lat, mid_lon, temp_rh_sensors, "rh", 5)

                pm = round(max(1.0, base_pm * sc["pmMult"]), 1)
                temp = round(base_temp + sc["tempDelta"], 1)
                rh = round(min(95.0, max(30.0, base_rh + sc["rhDelta"])), 1)
                hi = heat_index_c(temp, rh)

                pm_norm = min(100.0, max(0.0, (pm / 45.0) * 100.0))
                hi_norm = min(100.0, max(0.0, ((hi - 18.0) / 20.0) * 100.0))
                score = round(0.55 * pm_norm + 0.45 * hi_norm, 1)

                pm_sum += pm
                hi_sum += hi
                score_sum += score
                max_pm = max(max_pm, pm)
                max_hi = max(max_hi, hi)

                props = dict(bf["properties"])
                props.update(
                    {
                        "pm25": pm,
                        "temp": temp,
                        "rh": rh,
                        "heatIndex": hi,
                        "score": score,
                        "riskLevel": risk_level(score),
                    }
                )
                feats.append({"type": "Feature", "geometry": bf["geometry"], "properties": props})

            cnt = max(1, len(feats))
            avg_score = round(score_sum / cnt, 1)
            new_scenarios[sc["id"]] = {
                "summary": {
                    "avgPm25": round(pm_sum / cnt, 1),
                    "maxPm25": round(max_pm, 1),
                    "avgHeatIndex": round(hi_sum / cnt, 1),
                    "maxHeatIndex": round(max_hi, 1),
                    "avgScore": avg_score,
                    "riskLevel": risk_level(avg_score),
                },
                "geojson": {"type": "FeatureCollection", "features": feats},
            }

        route["scenarios"] = new_scenarios

    tz_tw = timezone(timedelta(hours=8))
    data["metadata"]["generatedAt"] = datetime.now(tz_tw).strftime("%Y-%m-%d %H:%M:%S +08:00")
    data["metadata"]["sensorSource"] = (
        "環境部開放平臺國家測站 (aqx_p_432) × LASS AirBox 微型感測器"
        if use_dual
        else "LASS AirBox 微型感測器 (fallback)"
    )
    data["metadata"]["governance"] = {
        "moenvStations": len(moenv_pts),
        "taipeiRawSensors": len(taipei_raw),
        "validPmSensors": len(pm_sensors),
        "validTempRhSensors": len(temp_rh_sensors),
        "droppedPmOutliers": dropped_pm,
        "droppedTempOutliers": dropped_temp,
        "droppedRhOutliers": dropped_rh,
        "calibrationRatio": cal_ratio,
        "note": "本系統採用雙來源空間融合：PM2.5 以環境部國家級測站（70% 權重）為精準基準，結合經比例校準之 LASS AirBox（30% 權重）補足微尺度變化，已完全移除人工路線加權係數；溫度套用 -3.0°C 機殼自熱校正並排除濕度 >= 99.5% 離群值。實測民生公共物聯網 (sta.colife.org.tw) 目前回傳 HTTP 500，故改採本雙來源穩定架構。",
    }
    if moenv_features:
        data["moenvSensors"] = {"type": "FeatureCollection", "features": moenv_features}
    data["sensors"] = {"type": "FeatureCollection", "features": display_sensors}

    with DATA_PATH.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(
        f"Updated exposure_data.json at {data['metadata']['generatedAt']} "
        f"(dual={use_dual}, moenv={len(moenv_pts)}, airboxPM={len(pm_sensors)}, calRatio={cal_ratio})"
    )


if __name__ == "__main__":
    main()
