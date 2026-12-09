"""Static position of each fixed sensor and of each house.

Sensor position = median of its valid GPS fixes inside its house radius (cleaned rows; I_2/O_1 from the S1 rows).
Lab I_4 (published I_3): only fixes after the board replacement of 19/03/2026, 21:00 UTC (GPS frozen on old fixes before).
House position = mean of the positions of its sensors. This house position is the static coordinate written in every
row of the released files.
Output: <out>/fixed_sensor_locations.csv
"""
import numpy as np
import pandas as pd
from . import pipeline as fc
from .names import UNITS, HOUSE_NAME

NOTE = {"I_4": "position from 19/03/2026 on (GPS frozen on wrong fixes before the board replacement)",
        "I_2": "no GPS ever; route-1 site position from O_1",
        "O_1": "only 0.6 % of rows have a GPS fix"}
STATUS_OUT = {"I_2": "excluded (no valid time, no GPS, no daily cycle)",
              "O_1": "not cleaned (GPS < 1 %, doorway placement)"}


def _dist(la, lo, ref):
    return np.hypot((la - ref[0]) * 110_540, (lo - ref[1]) * 102_400)


def run() -> pd.DataFrame:
    rows = []
    for lab, (new, h, route) in UNITS.items():
        rec = dict(sensor=new, original_id=lab.replace("_", ""), type="outdoor" if lab[0] == "O" else "indoor",
                   house=h, house_name=HOUSE_NAME[h], route=route)
        if lab in fc.SCOPE:
            a = pd.read_parquet(fc.OUT / f"S2_attributed_{lab}.parquet", columns=["t_utc", "lat", "lon", "gps_valid", "gps_doubtful"])
            v = a[a.gps_valid & ~a.gps_doubtful]
            if lab == "I_4":
                v = v[v.t_utc >= "2026-03-19 21:00"]
            status = "cleaned"
        else:
            a = pd.read_parquet(fc.OUT / f"S1_rows_{lab}.parquet", columns=["t_utc", "lat", "lon", "gps_valid"])
            lo, hi = (pd.Timestamp(x, tz=fc.LOCAL_TZ) for x in fc.WINDOW_LOCAL)
            v = a[a.gps_valid & (a.t_utc >= lo) & (a.t_utc < hi)]
            status = STATUS_OUT[lab]
        v = v[_dist(v.lat.to_numpy(), v.lon.to_numpy(), fc.SITES[h]) <= fc.HOUSE_RADIUS_M[h]]
        if len(v):
            la, lo_ = v.lat.median(), v.lon.median()
            p90 = float(np.percentile(_dist(v.lat.to_numpy(), v.lon.to_numpy(), (la, lo_)), 90))
            rec.update(lat=round(la, 6), lon=round(lo_, 6), n_gps_points=len(v), spread_p90_m=round(p90, 1))
        else:
            rec.update(lat=np.nan, lon=np.nan, n_gps_points=0, spread_p90_m=np.nan)
        rec["data_status"] = status
        rec["note"] = NOTE.get(lab, "")
        rows.append(rec)
    t = pd.DataFrame(rows).sort_values(["route", "type"], ascending=[True, False])
    hl = (t.dropna(subset=["lat"]).groupby("house")[["lat", "lon"]].mean().round(6)
          .rename(columns={"lat": "house_lat", "lon": "house_lon"}))
    t = t.merge(hl, left_on="house", right_index=True, how="left")
    t["house_radius_m"] = t.house.map(fc.HOUSE_RADIUS_M)
    cols = ["sensor", "original_id", "type", "route", "house", "house_name", "lat", "lon", "n_gps_points", "spread_p90_m",
            "house_lat", "house_lon", "house_radius_m", "data_status", "note"]
    t[cols].to_csv(fc.OUT_ROOT / "fixed_sensor_locations.csv", index=False)
    print(t[cols].to_string(index=False))
    return t[cols]
