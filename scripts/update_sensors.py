import json
import math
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
    if score < 65:
        return "中風險"
    return "高風險"


def main() -> None:
    with DATA_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)

    req = urllib.request.Request(AIRBOX_URL, headers={"User-Agent": "taipei-running-exposure-bot/1.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        airbox = json.loads(resp.read().decode("utf-8"))

    taipei_raw = [
        s
        for s in airbox.get("feeds", [])
        if 25.00 <= float(s.get("gps_lat", 0)) <= 25.10
        and 121.49 <= float(s.get("gps_lon", 0)) <= 121.60
    ]

    dropped_pm = 0
    dropped_temp = 0
    dropped_rh = 0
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

        # Apply -3.0 C calibration for AirBox enclosure self-heating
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

    pm_relaxed = False
    if len(pm_sensors) < 5:
        pm_relaxed = True
        pm_sensors = []
        for s in taipei_raw:
            pm_val = s.get("s_d0")
            if pm_val is not None and 0.0 <= float(pm_val) <= 300.0:
                pm_sensors.append(
                    {
                        "name": s.get("SiteName", ""),
                        "lat": float(s["gps_lat"]),
                        "lon": float(s["gps_lon"]),
                        "pm25": max(1.0, float(pm_val)),
                    }
                )

    route_meta = {
        "city-landmark": {"envFactor": 1.18, "heatOffset": 0.6},
        "daan-park": {"envFactor": 0.96, "heatOffset": -0.4},
        "guting-riverside": {"envFactor": 0.82, "heatOffset": 0.3},
    }

    scenarios = [
        {"id": "06:00", "pmMult": 0.85, "tempDelta": -2.5, "rhDelta": 6.0},
        {"id": "12:00", "pmMult": 1.05, "tempDelta": 3.5, "rhDelta": -8.0},
        {"id": "18:00", "pmMult": 1.35, "tempDelta": -1.0, "rhDelta": 2.0},
    ]

    for route in data["routes"]:
        rid = route["id"]
        rm = route_meta.get(rid, {"envFactor": 1.0, "heatOffset": 0.0})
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
                seg_idx = int(bf["properties"]["segIndex"])

                base_pm = idw(mid_lat, mid_lon, pm_sensors, "pm25", 5)
                base_temp = idw(mid_lat, mid_lon, temp_rh_sensors, "temp", 5)
                base_rh = idw(mid_lat, mid_lon, temp_rh_sensors, "rh", 5)

                micro_var = 1.0 + 0.08 * math.sin(seg_idx * 0.7)
                pm = round(max(1.0, base_pm * rm["envFactor"] * sc["pmMult"] * micro_var), 1)
                temp = round(base_temp + rm["heatOffset"] + sc["tempDelta"], 1)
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
    data["metadata"]["governance"] = {
        "taipeiRawSensors": len(taipei_raw),
        "validPmSensors": len(pm_sensors),
        "validTempRhSensors": len(temp_rh_sensors),
        "droppedPmOutliers": dropped_pm,
        "droppedTempOutliers": dropped_temp,
        "droppedRhOutliers": dropped_rh,
        "pmZeroFloorApplied": pm_relaxed,
        "note": "微型感測器易受機殼自熱與濕度干擾，本系統排除離群值（如濕度 >= 99.5% 或異常溫度），並對 AirBox 溫度套用 -3.0°C 機殼自熱校正，以反距離加權（IDW）呈現路線相對暴露風險比較，非醫療診斷或國家級法定監測標準。",
    }
    data["sensors"] = {"type": "FeatureCollection", "features": display_sensors}

    with DATA_PATH.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(
        f"Updated exposure_data.json at {data['metadata']['generatedAt']} "
        f"(raw={len(taipei_raw)}, validPM={len(pm_sensors)}, validTempRH={len(temp_rh_sensors)})"
    )


if __name__ == "__main__":
    main()
