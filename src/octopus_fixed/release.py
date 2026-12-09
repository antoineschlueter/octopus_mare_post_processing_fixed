"""Released files: one CSV per fixed unit, published names, same conventions as the mobile data.

<out>/release/data/fixed/<unit>_20251201-20260430.csv.gz
  timestamp      local time (UTC−3), YYYY-MM-DD HH:MM:SS
  latitude       static: position of the unit's site (sites.py), same value in every row
  longitude      idem
  temperature    °C, raw sensor value, not calibrated; EMPTY outside the trusted periods (TRH_RELEASE) and on warm_bias days
  humidity       % RH, raw sensor value, not calibrated; empty like temperature
  pm2.5_raw      µg/m³, raw sensor value (the PM2.5 calibration is applied downstream → pm2.5_cal)
  time_inferred  1 if the timestamp was rebuilt by the cleaning (frozen clock, rows without time, clock jump), else 0
  warm_bias      ok | warm_bias | unknown | not_tested — outdoor self-heating of that local day;
                 on warm_bias days temperature and humidity must not be used (PM is not affected)

<out>/release/metadata/fixed_sites.csv  one row per unit (8): names, route, site name, coordinates, status
                                        (sites are named after the route that passes them, no house letters)
<out>/release/manifest.csv              rows and SHA-256 of each released file
"""
import hashlib
import gzip
import numpy as np
import pandas as pd
from . import pipeline as fc
from .names import RELEASED, new_name

PERIOD = "20251201-20260430"

# Temperature and humidity are released only where the unit is trusted (group decision, Oct 2026: no calibration,
# the June co-location found dirty and degraded boxes). Lab id -> first local day released (None = whole campaign).
#   I_1 (published I_2): indoor, never repaired, tracked the Kestrel in June (r = 0.99): whole campaign
#   I_4 (published I_3): indoor, tracked the Kestrel in June, but its board was replaced on 19/03: from 20/03
#   O_3: outdoor, only after its fan was repaired on 19/03/2026 (first full day 20/03)
# All other units: empty. Days flagged warm_bias are also emptied.
TRH_RELEASE = {"I_1": None, "I_4": "2026-03-20", "O_3": "2026-03-20"}


def trh_mask(lab, t_utc, wb):
    """True where temperature and humidity are released."""
    if lab not in TRH_RELEASE:
        return np.zeros(len(t_utc), bool)
    m = np.asarray(wb) != "warm_bias"
    start = TRH_RELEASE[lab]
    if start is not None:
        m &= (t_utc.dt.tz_convert(fc.LOCAL_TZ) >= pd.Timestamp(start, tz=fc.LOCAL_TZ)).to_numpy()
    return m


def _sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def release_unit(lab, dest, coord_decimals=6):
    loc = pd.read_csv(fc.OUT_ROOT / "fixed_sensor_locations.csv").set_index("sensor").loc[new_name(lab)]
    a = pd.read_parquet(fc.OUT / f"S2_attributed_{lab}.parquet").sort_values("t_utc")
    wb = fc.warm_bias_for(lab, a.t_utc)
    keep_trh = trh_mask(lab, a.t_utc, wb)
    out = pd.DataFrame({
        "timestamp": a.t_utc.dt.tz_convert(fc.LOCAL_TZ).dt.strftime("%Y-%m-%d %H:%M:%S").to_numpy(),
        "latitude": f"{loc.house_lat:.{coord_decimals}f}",
        "longitude": f"{loc.house_lon:.{coord_decimals}f}",
        "temperature": np.where(keep_trh, a.temp_c.round(2).to_numpy(), np.nan),
        "humidity": np.where(keep_trh, a.rh_pct.round(2).to_numpy(), np.nan),
        "pm2.5_raw": a.pm25.round(2).to_numpy(),
        "time_inferred": a.t_reconstructed.astype("int8").to_numpy(),
        "warm_bias": wb,
    })
    f = dest / f"{new_name(lab)}_{PERIOD}.csv.gz"
    # mtime=0 in the gzip header: the same data always gives the same file (and the same checksum)
    with open(f, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=6, mtime=0) as g:
        out.to_csv(g, index=False, lineterminator="\n")
    print(f"{lab} -> {f.name}: {len(out)} rows, {f.stat().st_size / 1e6:.1f} MB")
    return dict(file=f"data/fixed/{f.name}", sensor=new_name(lab), original_id=lab.replace("_", ""), rows=len(out),
                first=out.timestamp.iloc[0], last=out.timestamp.iloc[-1],
                time_inferred_rows=int(out.time_inferred.sum()), trh_rows=int(keep_trh.sum()), sha256=_sha256(f))


def write_sites(dest):
    """Published site table: route-based naming (the house letters A–D are internal only)."""
    t = pd.read_csv(fc.OUT_ROOT / "fixed_sensor_locations.csv")
    t = t.drop(columns=["house"]).rename(columns={"house_name": "site_name", "house_lat": "site_lat", "house_lon": "site_lon",
                                                  "house_radius_m": "site_radius_m"})
    t["note"] = t["note"].fillna("").str.replace("house D position", "route-1 site position", regex=False)
    t.to_csv(dest, index=False)


def run(sensors=None, coord_decimals=6):
    root = fc.OUT_ROOT / "release"
    dest = root / "data" / "fixed"; dest.mkdir(parents=True, exist_ok=True)
    meta = root / "metadata"; meta.mkdir(parents=True, exist_ok=True)
    write_sites(meta / "fixed_sites.csv")
    labs = RELEASED if not sensors else sensors
    recs = [release_unit(s, dest, coord_decimals) for s in labs]
    man = root / "manifest.csv"
    old = pd.read_csv(man) if man.exists() else pd.DataFrame()
    new = pd.DataFrame(recs)
    if len(old):
        new = pd.concat([old[~old.sensor.isin(new.sensor)], new])
    order = {new_name(s): k for k, s in enumerate(RELEASED)}
    new.sort_values("sensor", key=lambda x: x.map(order)).to_csv(man, index=False)
    return new
