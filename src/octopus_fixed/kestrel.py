"""End-of-campaign check of temperature and humidity against a Kestrel 5400 (lab co-location, June 2026).

Input : <calibration_dir>/RefTemp/*.csv            Kestrel export, local time (UTC−3), decimal comma
        <calibration_dir>/<I1|I3|I4|O2|O3|O4>/*.CSV  Octopus files of the same period, UTC
Output: <out>/calib_kestrel_stats.csv  per unit and variable: r, mean bias, bias SD, linear fit ref = a·raw + b, pass

The check is used to SELECT which temperature and humidity records are released (release.TRH_RELEASE), never to
correct them: the boxes were dirty and degraded by June, so offsets measured then do not describe the campaign.
A unit passes if its temperature follows the Kestrel with r ≥ 0.95 and an SD of the difference ≤ 0.5 °C, on 10-min
means. Statistics use 25–28/06 only: on 19/06 every unit was 2–8 °C above the Kestrel from switch-on (warming up),
and the Kestrel was moved at the end (+9 °C jump at 04:20 on 28/06).
"""
from pathlib import Path
import numpy as np
import pandas as pd
from .names import new_name

SENS = ["O_2", "O_3", "O_4", "I_1", "I_3", "I_4"]     # lab ids present in the co-location
BIN = "10min"
STATS_WIN = ("2026-06-25 13:00", "2026-06-28 04:10")
R_MIN, SD_MAX = 0.95, 0.5


def read_kestrel(cal: Path) -> pd.DataFrame:
    fr = []
    for f in sorted((cal / "RefTemp").glob("*.csv")):
        d = pd.read_csv(f, skiprows=3, header=0, quotechar='"', decimal=",", usecols=[0, 1, 4],
                        names=["t", "T", "RH"], skip_blank_lines=True)
        d["t"] = pd.to_datetime(d.t, format="%Y-%m-%d %I:%M:%S %p", errors="coerce")
        for c in ["T", "RH"]:
            d[c] = pd.to_numeric(d[c].astype(str).str.replace(",", "."), errors="coerce")
        fr.append(d.dropna())
    k = pd.concat(fr).drop_duplicates("t").set_index("t").sort_index().astype(float)
    return k.resample(BIN).mean().dropna()


def read_octopus(cal: Path, s: str) -> pd.DataFrame:
    """10-min means of one unit's co-location files (lab id). Files that cannot be parsed are skipped;
    a file that cannot be READ (e.g. not downloaded from cloud storage) raises, so no data is silently lost."""
    fr, skipped = [], 0
    for f in sorted((cal / s.replace("_", "")).glob("*.CSV")):
        try:
            d = pd.read_csv(f, usecols=["Timestamp", "Temperature", "Humidity"])
        except OSError:
            raise
        except Exception:
            skipped += 1
            continue
        d["t"] = pd.to_datetime(d.Timestamp, format="%Y-%m-%d %H:%M:%S", errors="coerce") - pd.Timedelta("3h")  # UTC → local
        fr.append(d.dropna(subset=["t"]))
    if skipped:
        print(f"{s}: {skipped} co-location file(s) without the expected columns, skipped")
    o = pd.concat(fr).drop_duplicates("t").set_index("t").sort_index()
    o = o[(o.index >= "2026-06-01") & (o.index <= "2026-07-31")]
    o = o.rename(columns={"Temperature": "T", "Humidity": "RH"})[["T", "RH"]].apply(pd.to_numeric, errors="coerce")
    return o.resample(BIN).mean()


def run(cal_dir, out_dir) -> pd.DataFrame:
    cal, out = Path(cal_dir), Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    K = read_kestrel(cal)
    rows = []
    for s in SENS:
        j = read_octopus(cal, s).join(K, rsuffix="_ref", how="inner").dropna()[STATS_WIN[0]:STATS_WIN[1]]
        for v in ["T", "RH"]:
            dv = j[v] - j[v + "_ref"]
            a, b = np.polyfit(j[v], j[v + "_ref"], 1)
            rows.append(dict(sensor=s, new_name=new_name(s), var=v, n_10min=len(j), r=j[v].corr(j[v + "_ref"]),
                             bias_mean=dv.mean(), bias_sd=dv.std(), fit_a=a, fit_b=b))
    stats = pd.DataFrame(rows)
    t = stats[stats["var"] == "T"].set_index("sensor")
    ok = (t.r >= R_MIN) & (t.bias_sd <= SD_MAX)
    stats["passes"] = stats.sensor.map(ok)
    stats = stats.round({"r": 2, "bias_mean": 2, "bias_sd": 2, "fit_a": 3, "fit_b": 2})
    stats.to_csv(out / "calib_kestrel_stats.csv", index=False)
    print(stats.to_string(index=False))
    return stats
