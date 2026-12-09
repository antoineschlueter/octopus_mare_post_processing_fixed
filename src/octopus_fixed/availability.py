"""Daily data availability (01/12/2025 → 30/04/2026, local days).

An hour has data when it holds at least half of its 5-s rows (≥ 0.5 × 3600 / 5.017).
A day counts when at least 23 of its 24 hours have data.

Outputs (in <out>/release/metadata/):
  sensor_daily_availability.csv  all 8 units, rows kept by the cleaning (keep or reassigned): data_available yes/no
  usable_days_by_day.csv         the 6 released units, usability per variable:
                                 pm   : no_data | usable
                                 t_rh : no_data | released | not_released (unit or period not trusted)
"""
import numpy as np
import pandas as pd
from . import pipeline as fc
from .names import UNITS, RELEASED, new_name
from .release import TRH_RELEASE

MIN_HOURS = 23
DAYS = pd.date_range("2025-12-01", "2026-04-30", freq="D")
PM_L = np.array(["no_data", "usable"])
TRH_L = np.array(["no_data", "released", "not_released"])


def _rows_per_hour():
    return 3600 / fc.CADENCE_S


def daily_availability(dest) -> pd.DataFrame:
    d = pd.read_parquet(fc.OUT / "S2_decisions.parquet", columns=["sensor", "t_utc", "status"])
    d = d[d.status.isin(["keep", "reassigned"])]
    h = pd.DataFrame({"sensor": d.sensor.astype(str).values,
                      "hour": d.t_utc.dt.tz_convert(fc.LOCAL_TZ).dt.tz_localize(None).dt.floor("h").values})
    n = h.groupby(["sensor", "hour"]).size()
    n = n[n >= 0.5 * _rows_per_hour()].reset_index()
    n["day"] = n.hour.dt.normalize()
    hours = n.groupby(["sensor", "day"]).size()
    rows = []
    for lab in sorted(UNITS, key=new_name):
        m = hours.loc[lab].reindex(DAYS, fill_value=0) if lab in hours.index.get_level_values(0) else pd.Series(0, index=DAYS)
        rows += [(new_name(lab), day.strftime("%Y-%m-%d"), "yes" if v >= MIN_HOURS else "no") for day, v in m.items()]
    out = pd.DataFrame(rows, columns=["sensor", "date", "data_available"])
    out.to_csv(dest / "sensor_daily_availability.csv", index=False)
    return out


def usable_days(dest) -> pd.DataFrame:
    parts = []
    for s in RELEASED:
        a = pd.read_parquet(fc.OUT / f"S2_attributed_{s}.parquet", columns=["t_utc"])
        n = a.t_utc.dt.tz_convert(fc.LOCAL_TZ).dt.tz_localize(None).dt.floor("h").value_counts()
        n = n[n / _rows_per_hour() >= 0.5]
        hrs = n.groupby(n.index.normalize()).size().reindex(DAYS, fill_value=0).to_numpy().astype(int)
        full = hrs >= MIN_HOURS
        pm = full.astype(int)
        trusted = np.full(len(DAYS), s in TRH_RELEASE)
        if TRH_RELEASE.get(s):
            trusted &= DAYS >= pd.Timestamp(TRH_RELEASE[s])
        trh = np.select([~full, ~trusted], [0, 2], 1)
        parts.append(pd.DataFrame({"sensor": new_name(s), "date": DAYS.strftime("%Y-%m-%d"), "hours_with_data": hrs,
                                   "day_usable_23h": np.where(full, "yes", "no"), "pm": PM_L[pm], "t_rh": TRH_L[trh]}))
    out = pd.concat(parts, ignore_index=True)
    out.to_csv(dest / "usable_days_by_day.csv", index=False)
    summary = out.assign(pm_ok=out.pm != "no_data", trh_ok=out.t_rh == "released") \
                 .groupby("sensor", sort=False)[["pm_ok", "trh_ok"]].sum()
    print("Usable days (≥ 23 h):"); print(summary.to_string())
    return out


def run():
    dest = fc.OUT_ROOT / "release" / "metadata"; dest.mkdir(parents=True, exist_ok=True)
    daily_availability(dest)
    usable_days(dest)
