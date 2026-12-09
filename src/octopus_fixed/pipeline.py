"""
Cleaning of the Octopus Maré fixed sensors, from the raw hourly files of the SD cards.

Raw input: <raw_dir>/<lab id, e.g. I_1>/<download date dd-mm-yyyy>/[inside|outside]/<file>.CSV
           hourly files copied by hand from the SD cards; two naming schemes:
           LOGn.CSV (counter) and YYMMDDHH.CSV (timestamped by the sensor clock).
Raw timestamps are UTC (local time = UTC − 3 h).

Sensor names in this module are the LAB ids (I_1 … O_4, the folder names). The published names
(I_2 … O_4, route-based) are applied only at release time, see release.py.

Steps
  S1 ingest      : one record per file + all rows with their provenance (file_uid, line_in_file); untimed rows dated
  S2 attribution : actual site of each file from GPS, exact copies across folders, reassignment / removal (reason codes)
  S3 warm_bias   : night-time self-heating test of the outdoor boxes against the indoor sensor of the same house
  (the Kestrel check, kestrel.py, only selects which T/RH records are released; nothing is calibrated here,
   the PM2.5 calibration is applied downstream)

Paths are set with configure(); nothing is ever written to the raw folders.
Reason codes and a few data strings are kept in French: they are values stored in the output tables.
"""
from __future__ import annotations
import hashlib, io, os, re
from pathlib import Path
import numpy as np
import pandas as pd

LOCAL_TZ = "America/Sao_Paulo"      # UTC−3 all campaign (no daylight saving time in 2025–26)

# ---- paths (set by configure(); defaults from environment variables) ----
RAW_LAB = Path(os.environ.get("OCTOPUS_RAW_DIR", "data/raw/Polvos_da_Maré_DATA"))
OUT_ROOT = Path(os.environ.get("OCTOPUS_OUT_DIR", "output"))
SOURCE = "raw_lab"
OUT = OUT_ROOT / SOURCE                                 # intermediate tables (S1, S2, S3)
DOC = Path(__file__).resolve().parent / "config"        # attribution_overrides.csv (manual decisions, versioned)


def configure(raw_dir=None, out_dir=None, overrides_dir=None):
    """Sets the input and output folders. Call before any step."""
    global RAW_LAB, OUT_ROOT, OUT, DOC
    if raw_dir is not None: RAW_LAB = Path(raw_dir)
    if out_dir is not None: OUT_ROOT = Path(out_dir)
    if overrides_dir is not None: DOC = Path(overrides_dir)
    OUT = OUT_ROOT / SOURCE
    OUT.mkdir(parents=True, exist_ok=True)


COLS = ["lat", "lon", "temp_c", "rh_pct", "pm1", "pm25", "pm4", "pm10"]
# All 8 folders are read (the others are needed to detect cross-copies); only SCOPE is attributed and exported.
SENSORS = ["I_1", "I_2", "I_3", "I_4", "O_1", "O_2", "O_3", "O_4"]


SCOPE = ["I_1", "I_3", "I_4", "O_2", "O_3", "O_4"]   # sensors cleaned and exported (I_2 excluded, O_1 read only); O_2 added on 2026-10-06


MAREE_BBOX = dict(lat=(-22.90, -22.80), lon=(-43.30, -43.20))
_HOURLY = re.compile(r"^\d{8}\.CSV$", re.I)
_NOTIME = ("NO-TIME", "N/A")        # measurements without a time: "NO-TIME" (I2), "N/A" (O4, April 2026)


def _scheme(name: str) -> str:
    if _HOURLY.match(name): return "YYMMDDHH"
    if name.upper().startswith("LOG"): return "LOGn"
    return "other"


def ingest_sensor(sensor: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    return _ingest_raw_lab(sensor)


def _finish_ingest(sensor, files, rows):
    ok = rows.lat.between(*MAREE_BBOX["lat"]) & rows.lon.between(*MAREE_BBOX["lon"])
    rows["gps_valid"] = ok
    rows["has_clock"] = rows.t_utc.notna()          # time read from the file (before any dating)
    rows["folder_sensor"] = sensor
    for c in ("file_uid", "folder_sensor"):
        rows[c] = rows[c].astype("category")
    g = rows.groupby("file_uid", observed=True); gv = rows[ok].groupby("file_uid", observed=True)
    files = files.set_index("file_uid").join(pd.DataFrame({
        "t_first": g.t_utc.min(), "t_last": g.t_utc.max(),
        "n_gps": gv.size(), "lat_med": gv.lat.median(), "lon_med": gv.lon.median()})).reset_index()
    files["n_gps"] = files.n_gps.fillna(0).astype(int)
    return files, rows


def _ingest_raw_lab(sensor: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """S1 — reads all CSVs of a sensor folder. Returns (files, rows).
    rows: one row per timestamped measurement, with file_uid; 'NO-TIME' rows are only counted."""
    root = RAW_LAB / sensor
    paths = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.upper() in (".CSV", ".CSV_"))
    files, chunks = [], []
    for p in paths:
        raw = p.read_bytes()
        rel = p.relative_to(RAW_LAB)
        parts = rel.parts
        uid = hashlib.md5(str(rel).encode()).hexdigest()[:12]
        lines = raw.decode("latin1").splitlines()
        body = [l for l in lines[1:] if l.strip()]
        # rows loaded: timestamped ("20…") and "untimed" (NO-TIME, N/A), with their position i in the file
        keep = [(i, l) for i, l in enumerate(body) if l.count(",") == 8 and (l[:2] == "20" or l.startswith(_NOTIME))]
        timed = [l for _, l in keep if l[:2] == "20"]
        rec = dict(file_uid=uid, folder_sensor=sensor, relpath=str(rel),
                   download=parts[1] if len(parts) > 2 else "(racine)",
                   sub=parts[2] if len(parts) > 3 else "", name=p.name, scheme=_scheme(p.name),
                   bytes=len(raw), md5=hashlib.md5(raw).hexdigest(), n_lines=len(body),
                   n_notime=sum(l.startswith(_NOTIME) for l in body), n_timed=len(timed))
        rec["n_malformed"] = rec["n_lines"] - rec["n_notime"] - rec["n_timed"]   # neither timestamped nor "untimed"
        files.append(rec)
        if keep:
            chunks.append(pd.read_csv(io.StringIO("\n".join(f"{i},{l}" for i, l in keep)), header=None,
                                      names=["line_in_file", "ts"] + COLS, on_bad_lines="skip",
                                      dtype={"ts": str}).assign(file_uid=uid))
    files = pd.DataFrame(files)
    rows = (pd.concat(chunks, ignore_index=True) if chunks
            else pd.DataFrame(columns=["line_in_file", "ts"] + COLS + ["file_uid"]))
    rows["line_in_file"] = rows.line_in_file.astype("int32")      # position in the file (non-empty lines, header excluded)
    notime = rows.ts.fillna("").str.startswith(_NOTIME).to_numpy()
    rows["t_utc"] = pd.to_datetime(rows.ts.where(~notime), format="mixed", errors="coerce", utc=True)
    rows = rows.drop(columns="ts")
    for c in COLS: rows[c] = pd.to_numeric(rows[c], errors="coerce").astype("float64" if c in ("lat", "lon") else "float32")
    files, rows = _finish_ingest(sensor, files, rows)
    return files, date_untimed(sensor, files, rows)


# --------------------------------------------------------------------------
# S1b — dating of untimed rows (NO-TIME, N/A)
# --------------------------------------------------------------------------
CADENCE_S = 5.017                   # actual logger step (98.3 % of steps at 5 s, 1.7 % at 6 s)
CADENCE_LOGN_S = 5.0155             # same measurement on the long series of the old firmware (LOGn files)
CLOCK_OK = ("2025-09-01", "2026-08-01")   # only these times are used as anchors (not the aberrant years)
EXTRAP_MAX_ROWS = 720               # extrapolation from a single anchor: at most 1 h
DATE_RATIO = (0.95, 1.10)           # accepted gap between anchors / (steps × CADENCE_S)
DATE_ABS_TOL_S = 60
T_SOURCES = ["clock", "interp", "extrap", "visit_chain", "frozen_rebuilt", "clock_jump"]   # frozen_rebuilt: S2 (rule 4b); clock_jump: load_s1
# Series with no anchor at all (I2, Dec.–Mar.): each download (download folder) is a continuous series
# that stops when the card is removed, on the day of the visit (field notebook). Downloads are chained end to end.
VISIT_CHAINS = {"I_2": [("Inside", "2025-12-18"), ("13-01-2026", "2026-01-13"), ("16-01-2026", "2026-01-16"),
                        ("30-01-2026", "2026-01-30"), ("06-03-2026", "2026-03-06"), ("13-03-2026", "2026-03-13")]}
VISIT_HOURS = (8, 18)               # plausible local hours for a visit
DATING_LOG: list[dict] = []


def _stream_order(files):
    """Order of the files within each download (download, sub) and start position of each file."""
    f = files[["file_uid", "download", "sub", "name", "scheme", "n_lines", "md5"]].copy()
    f["file_uid"] = f.file_uid.astype(str)
    f["num"] = pd.to_numeric(f.name.str.extract(r"^(?:LOG)?(\d+)", flags=re.I, expand=False), errors="coerce").fillna(-1)
    f["rank"] = f.scheme.map({"LOGn": 0, "YYMMDDHH": 1}).fillna(2)
    f["dupe"] = f.duplicated(["download", "sub", "md5"])          # exact copy of a file from the same download
    f = f.sort_values(["download", "sub", "rank", "num", "name"], kind="stable")
    f["offset"] = f.groupby(["download", "sub"]).n_lines.cumsum() - f.n_lines
    f["stream"] = f.download.astype(str) + "|" + f["sub"].astype(str)
    return f.set_index("file_uid")


def date_untimed(sensor, files, rows):
    """S1b. Assigns a time to untimed rows, and records the method (t_source) and the uncertainty (t_uncert_s, s).
    interp      : between two timestamped rows of the same download, if the gap equals the number of steps × 5.017 s (−5/+10 %);
    extrap      : a single anchor, in the same file, less than 1 h away, at a step of 5.017 s;
    visit_chain : downloads with no anchor at all (VISIT_CHAINS), chained and aligned on the visit days."""
    n = len(rows)
    has = rows.has_clock.to_numpy()
    T = rows.t_utc.astype("int64").to_numpy().copy()
    src = np.where(has, 0, -1).astype("int8"); unc = np.full(n, np.nan, "float32")
    if (~has).any():
        fo = _stream_order(files)
        u = rows.file_uid.astype(str).to_numpy()
        pos = fo.offset.reindex(u).to_numpy() + rows.line_in_file.to_numpy()
        dup = fo.dupe.reindex(u).to_numpy().astype(bool)
        stream = fo.stream.reindex(u).to_numpy()
        lo, hi = (pd.Timestamp(x, tz="UTC").value for x in CLOCK_OK)
        anchor = has & (T >= lo) & (T < hi) & ~dup
        chain_dl = {dl for dl, _ in VISIT_CHAINS.get(sensor, [])}
        for k in np.unique(stream[~has & ~dup]):
            if k.split("|")[0] in chain_dl: continue          # download dated by the visit chain
            m = np.flatnonzero((stream == k) & ~dup)
            m = m[np.argsort(pos[m], kind="stable")]; p = pos[m]
            A = anchor[m]; pa = p[A]; ta = T[m][A]; fa = u[m][A]
            if len(ta):
                ok = np.r_[True, ta[1:] > np.maximum.accumulate(ta)[:-1]]     # strictly increasing anchors
                pa, ta, fa = pa[ok], ta[ok], fa[ok]
            nt = np.flatnonzero(~has[m])
            if len(ta) == 0:
                DATING_LOG.append(dict(sensor=sensor, stream=k, method="aucune ancre", n_rows=len(nt), dated=0))
                continue
            pn = p[nt]; j = np.searchsorted(pa, pn)
            done = np.zeros(len(nt), bool)
            both = (j > 0) & (j < len(pa))
            jb = j[both]
            steps = (pa[jb] - pa[jb - 1]).astype("float64"); gap = (ta[jb] - ta[jb - 1]) / 1e9
            exp_s = steps * CADENCE_S; ratio = gap / exp_s
            good = (gap > 0) & (((ratio >= DATE_RATIO[0]) & (ratio <= DATE_RATIO[1])) | (np.abs(gap - exp_s) <= DATE_ABS_TOL_S))
            ib = np.flatnonzero(both)[good]; jg = jb[good]
            T[m[nt[ib]]] = (ta[jg - 1] + (pn[ib] - pa[jg - 1]) * ((ta[jg] - ta[jg - 1]) / (pa[jg] - pa[jg - 1]))).astype("int64")
            src[m[nt[ib]]] = 1; unc[m[nt[ib]]] = np.abs(gap - exp_s)[good]; done[ib] = True
            for side in ("prev", "next"):                       # only one usable anchor (edge of a download)
                if side == "prev":
                    sel = ~done & (j > 0) & (j == len(pa)); a = j - 1
                else:
                    sel = ~done & (j == 0); a = j
                ac = np.clip(a, 0, len(pa) - 1)
                sel &= (np.abs(pn - pa[ac]) <= EXTRAP_MAX_ROWS) & (fa[ac] == u[m[nt]])   # anchor from the same file
                ii = np.flatnonzero(sel); ai = a[ii]; dpos = pn[ii] - pa[ai]
                T[m[nt[ii]]] = (ta[ai] + dpos * CADENCE_S * 1e9).astype("int64")
                src[m[nt[ii]]] = 2; unc[m[nt[ii]]] = np.abs(dpos) * 0.005 + 1; done[ii] = True
            DATING_LOG.append(dict(sensor=sensor, stream=k, method="ancres", n_rows=len(nt), dated=int(done.sum()),
                                   interp=int((src[m[nt]] == 1).sum()), extrap=int((src[m[nt]] == 2).sum())))
        _date_visit_chain(sensor, rows, T, src, unc, has, dup, pos, files)
    rows["t_utc"] = pd.to_datetime(np.where(src >= 0, T, np.iinfo("int64").min), utc=True)
    rows["t_source"] = pd.Categorical.from_codes(src, T_SOURCES)
    rows["t_uncert_s"] = unc
    return rows


def _date_visit_chain(sensor, rows, T, src, unc, has, dup, pos, files):
    chain = VISIT_CHAINS.get(sensor)
    if not chain: return
    dl_of = files.set_index(files.file_uid.astype(str)).download.reindex(rows.file_uid.astype(str)).to_numpy()
    parts = []
    for dl, vd in chain:
        m = np.flatnonzero((dl_of == dl) & ~has & ~dup & (src < 0))
        if not len(m): return
        m = m[np.argsort(pos[m], kind="stable")]
        parts.append((dl, vd, m, (pos[m[-1]] - pos[m[0]]) * CADENCE_LOGN_S))
    # end of each download relative to the end of the last one (downloads end to end)
    rel, acc = [], 0.0
    for dl, vd, m, dur in reversed(parts):
        rel.append(-acc); acc += dur + CADENCE_LOGN_S
    rel = rel[::-1]
    # admissible window for the end of the last download: each end falls on its visit day, between 08:00 and 18:00
    lo, hi = -np.inf, np.inf
    for (dl, vd, m, dur), r in zip(parts, rel):
        day = pd.Timestamp(vd, tz=LOCAL_TZ)
        lo = max(lo, (day + pd.Timedelta(hours=VISIT_HOURS[0])).value / 1e9 - r)
        hi = min(hi, (day + pd.Timedelta(hours=VISIT_HOURS[1])).value / 1e9 - r)
    ok = lo <= hi
    E = (lo + hi) / 2; half = (hi - lo) / 2
    for (dl, vd, m, dur), r in zip(parts, rel):
        end = E + r
        if ok:
            T[m] = ((end - (pos[m[-1]] - pos[m]) * CADENCE_LOGN_S) * 1e9).astype("int64")
            src[m] = 3; unc[m] = half
        DATING_LOG.append(dict(sensor=sensor, stream=dl, method="visit_chain", n_rows=len(m), dated=len(m) if ok else 0,
                               visit=vd, start_local=pd.Timestamp(int((end - dur) * 1e9), tz="UTC").tz_convert(LOCAL_TZ) if ok else None,
                               end_local=pd.Timestamp(int(end * 1e9), tz="UTC").tz_convert(LOCAL_TZ) if ok else None,
                               uncert_h=round(half / 3600, 2)))


def run_ingest(sensors=None, verbose=True):
    OUT.mkdir(parents=True, exist_ok=True)
    sensors = SENSORS if sensors is None else sensors
    allf = []; DATING_LOG.clear()
    for s in sensors:
        f, r = ingest_sensor(s)
        r.to_parquet(OUT / f"S1_rows_{s}.parquet", index=False, compression="zstd")
        f.to_parquet(OUT / f"S1_files_{s}.parquet", index=False)
        allf.append(f)
        if verbose:
            vc = r.t_source.value_counts() if "t_source" in r else {}
            print(f"{s}: {len(f)} files, {f.n_timed.sum()} timestamped rows, {f.n_notime.sum()} untimed "
                  f"(dated: interp {vc.get('interp', 0)}, extrap {vc.get('extrap', 0)}, visits {vc.get('visit_chain', 0)}), "
                  f"{f.n_malformed.sum() if 'n_malformed' in f else 0} unreadable")
        lg = pd.DataFrame([x for x in DATING_LOG if x["sensor"] == s])
        if len(lg): lg.to_csv(OUT / f"S1_dating_{s}.csv", index=False)
    # table of all files (rebuilt from the available per-sensor tables)
    parts = [pd.read_parquet(OUT / f"S1_files_{s}.parquet") for s in SENSORS if (OUT / f"S1_files_{s}.parquet").exists()]
    pd.concat(parts, ignore_index=True).to_parquet(OUT / "S1_files_all.parquet", index=False)
    return pd.concat(allf, ignore_index=True)


# ==========================================================================
# S2 — attribution
# ==========================================================================
WINDOW_LOCAL = ("2025-12-01", "2026-05-01")          # campaign (local time), upper bound excluded
# Deployment sites (median GPS of the sensors; xlsx sheet corrected on 2026-10-01)
SITES = {"A": (-22.85191, -43.24452),   # Casa das Mulheres (O4 + I1)
         "B": (-22.85845, -43.24083),   # Areninha (O3 + I4)
         "C": (-22.86955, -43.23809),   # Capanema (O2 + I3)
         "D": (-22.84383, -43.24791)}   # Praia de Ramos (O1 + I2), coordinate from the sheet (O1 GPS almost missing)
# Other recurring places (outside the deployment)
# No place outside the houses is defined (2026-10-06): any GPS point outside the perimeter of its house and not on another
# house is "off site" (other) and goes through the "GPS errors" step. (Formerly: lab, calibration, X1–X4.)
OTHER_PLACES: dict = {}
EXPECTED_SITE = {"I_1": "A", "O_4": "A", "I_4": "B", "O_3": "B", "I_3": "C", "O_2": "C", "I_2": "D", "O_1": "D"}
SITE_RADIUS_M = 120.0              # places other than the houses (lab, calibration, X1–X4)
# Perimeter of each house, from the GPS spread of the sensors at home (diag_gps_spread_after_copies.csv):
# A and B: 99.9 % of rows within 17–27 m; C: I3 indoors, noisy GPS (99.9 % within 86 m). Houses are ≥ 800 m apart.
HOUSE_RADIUS_M = {"A": 30.0, "B": 50.0, "C": 100.0, "D": 120.0}
EXC_GAP = pd.Timedelta("5min")      # GPS excursion: consecutive off-house rows (gap ≤ 5 min)
EXC_MAX = pd.Timedelta("30min")     # … of at most 30 min, surrounded by rows of the sensor at home
FILE_SHARE_MIN = 0.5        # a file is "on another house" if the majority of its GPS points are there;
                            # otherwise the points on that house are GPS drift of the folder's sensor
OVERLAP_MIN_ROWS = 12       # two files of the same sensor interleaved over ≥ 12 rows (1 min) = two streams
FILE_DENSITY_MAX = 1.10     # a file cannot have more rows than its duration / 5.017 s (+10 %)
# Download date (name of the download folder); fixes for typos in folder names
DOWNLOAD_FIX = {"05-03-2025": "05-03-2026"}


def _loc_label(lat, lon, ok):
    places = {**SITES, **OTHER_PLACES}
    out = np.full(len(lat), "autre", dtype=object); best = np.full(len(lat), np.inf)
    for k, (a, b) in places.items():
        d = np.hypot((lat - a) * 110_540, (lon - b) * 102_400)
        m = (d < best) & (d < HOUSE_RADIUS_M.get(k, SITE_RADIUS_M)); out[m] = k; best[m] = d[m]
    out[~ok] = "noGPS"
    return out


CLOCK_JUMP_LOG: list = []


def fix_clock_jumps(sensor, r, files, lim_of, lo, hi):
    """Clock jumps: a run of rows whose time is impossible (outside the campaign, or after the card was downloaded)
    but which lies, in the write order of the download, between two valid rows of the same stream. If the gap between these
    two anchors equals the number of steps × 5.017 s (−5/+10 %), the clock merely jumped: the rows are re-dated
    evenly between the anchors (t_source = clock_jump, t_uncert_s = |gap − steps × 5.017 s|). Otherwise they stay
    outside the campaign (e.g. the October 2025 tests, written in the same files as December rows)."""
    fo = _stream_order(files[files.folder_sensor == sensor])
    u = r.file_uid.astype(str).to_numpy()
    pos = fo.offset.reindex(u).to_numpy() + r.line_in_file.to_numpy()
    st = fo.stream.reindex(u).to_numpy(); dup = fo.dupe.reindex(u).fillna(False).to_numpy().astype(bool)
    T = r.t_utc.astype("int64").to_numpy().copy(); has = r.t_utc.notna().to_numpy()
    lim = np.array([lim_of.get(x, np.iinfo("int64").max) for x in u], dtype="int64")
    good = has & (T >= lo) & (T < hi) & (T <= lim) & ~dup
    bad = has & ~good & ~dup
    src = r.t_source.astype("category").cat.set_categories(T_SOURCES).cat.codes.to_numpy().copy()
    unc = r.t_uncert_s.to_numpy().astype("float32").copy()
    for k in np.unique(st[bad]):
        m = np.flatnonzero((st == k) & ~dup & has); m = m[np.argsort(pos[m], kind="stable")]
        b = bad[m]; idx = np.flatnonzero(b)
        cut = np.flatnonzero(np.diff(idx) > 1)
        for a0, a1 in zip(np.r_[idx[0], idx[cut + 1]], np.r_[idx[cut], idx[-1]]):
            if a0 == 0 or a1 == len(m) - 1 or not good[m[a0 - 1]] or not good[m[a1 + 1]]: continue
            p, q = m[a0 - 1], m[a1 + 1]
            steps = pos[q] - pos[p]; gap = (T[q] - T[p]) / 1e9; exp_s = steps * CADENCE_S
            ok = gap > 0 and DATE_RATIO[0] <= gap / exp_s <= DATE_RATIO[1]
            ii = m[a0:a1 + 1]
            CLOCK_JUMP_LOG.append(dict(sensor=sensor, stream=k, n_rows=len(ii),
                                       wrong_t0=pd.Timestamp(T[ii[0]], tz="UTC"), wrong_t1=pd.Timestamp(T[ii[-1]], tz="UTC"),
                                       anchor_before=pd.Timestamp(T[p], tz="UTC"), anchor_after=pd.Timestamp(T[q], tz="UTC"),
                                       ratio=round(gap / exp_s, 4), redated=bool(ok)))
            if ok:
                T[ii] = (T[p] + (pos[ii] - pos[p]) * ((T[q] - T[p]) / (pos[q] - pos[p]))).astype("int64")
                src[ii] = T_SOURCES.index("clock_jump"); unc[ii] = abs(gap - exp_s)
    r = r.copy()
    r["t_utc"] = pd.to_datetime(np.where(has, T, np.iinfo("int64").min), utc=True)
    r["t_source"] = pd.Categorical.from_codes(src, T_SOURCES); r["t_uncert_s"] = unc
    return r


def load_s1(sensors=None) -> pd.DataFrame:
    """Loads the S1 rows within the campaign window. Rows outside the window (including aberrant years)
    are only counted: d.attrs['out_of_window'] (per folder)."""
    cols = ["file_uid", "line_in_file", "folder_sensor", "t_utc", "lat", "lon", "gps_valid",
            "temp_c", "rh_pct", "pm1", "pm25", "pm4", "pm10"]
    lo, hi = (pd.Timestamp(x, tz=LOCAL_TZ) for x in WINDOW_LOCAL)
    parts, oow, undated = [], {}, {}
    sensors = SENSORS if sensors is None else sensors
    F = pd.read_parquet(OUT / "S1_files_all.parquet")
    dl = pd.to_datetime(F.download.replace(DOWNLOAD_FIX), format="%d-%m-%Y", errors="coerce").dt.tz_localize(LOCAL_TZ)
    dl_of = dict(zip(F.file_uid.astype(str), dl + pd.Timedelta("1D")))    # end of the download day
    lim_of = {k: v.value for k, v in dl_of.items() if pd.notna(v)}
    CLOCK_JUMP_LOG.clear()
    for s in sensors:
        r = pd.read_parquet(OUT / f"S1_rows_{s}.parquet")
        r = r[[c for c in cols + ["t_source", "t_uncert_s"] if c in r.columns]]
        if "t_source" in r.columns and s in SCOPE:     # cleaned sensors only (I_2 and O_1 unchanged)
            r = fix_clock_jumps(s, r, F, lim_of, lo.value, hi.value)
        ok = r.t_utc.notna() & (r.t_utc >= lo) & (r.t_utc < hi)
        oow[s] = int((~ok & r.t_utc.notna()).sum()); undated[s] = int(r.t_utc.isna().sum())
        r = r[ok]
        r["loc"] = _loc_label(r.lat.to_numpy(), r.lon.to_numpy(), r.gps_valid.to_numpy())
        for c in ("folder_sensor", "file_uid", "loc"):
            r[c] = r[c].astype("category")
        cats = r.file_uid.cat.categories.astype(str)
        lim = pd.DatetimeIndex([dl_of.get(c, pd.NaT) for c in cats]).tz_convert("UTC").asi8
        lim_r = lim[r.file_uid.cat.codes.to_numpy()]
        r["after_download"] = (lim_r != np.iinfo("int64").min) & (r.t_utc.astype("int64").to_numpy() > lim_r)
        parts.append(r)
    d = pd.concat(parts, ignore_index=True)
    for c in ("folder_sensor", "file_uid", "loc"):
        d[c] = d[c].astype("category")
    d.attrs["out_of_window"] = oow
    d.attrs["undated"] = undated
    return d


STATUS = ["keep", "reassigned", "drop"]
BLOCK_GAP = pd.Timedelta("2h")      # two "other site" rows more than 2 h apart = two blocks

# Salvage (phase 1b): blocks filed under another house that can be given back to their sensor
CADENCE_S = 5.017                   # actual logger step (98.3 % of steps at 5 s, 1.7 % at 6 s)
EDGE_WINDOW = pd.Timedelta("30min") # edge compared only if a row of the sensor exists within 30 min
EDGE_DT_MAX = 1.0                   # °C: maximum temperature jump accepted at an edge (1-min medians)
SALVAGE_EXCLUDE = ()                # (formerly lab and calibration)
SALVAGE_MAX_OVERLAP = 0.01          # max. share of minutes where the sensor also has rows at home
SALVAGE_R_MIN = 0.7                 # min. correlation (10-min means) with a reference sensor
FROZEN_RATIO = (0.95, 1.10)         # accepted gap / (n · CADENCE_S)
FROZEN_ABS_TOL_S = 60               # … or |gap − n · CADENCE_S| ≤ 60 s (short sequences)
FROZEN_LONG_S = 3600                # sequence > 1 h: additional physical checks
FROZEN_R_MIN = 0.8
MIN_BINS_R = 12                     # ≥ 2 h of common 10-min means to compute r


def _day_index(d):
    day = ((d.t_utc.astype("int64") // 10**9 - 3 * 3600) // 86400).to_numpy()   # local day (fixed UTC−3)
    order = np.argsort(day, kind="stable")
    return np.split(order, np.flatnonzero(np.diff(day[order])) + 1)


def attribute(d: pd.DataFrame, overrides: pd.DataFrame | None = None) -> pd.DataFrame:
    """S2 — attribution. Adds sensor (attributed sensor), status (keep / reassigned / drop), reason.
    Phase 1 (per day)  : duplicates, frozen clock, copies across folders, places outside the deployment.
    Phase 2 (global)   : blocks located on another sensor's site → reassignment or removal.
    Phase 3 (global)   : files of the same sensor overlapping in time, overly dense files.
    `overrides`: manual decisions per block (block_id → decision), documented in attribution_overrides.csv.
    No row is removed from the table: every decision is recorded."""
    n = len(d)
    # integer codes (memory): sensors in SENSORS order, places in LOCS order
    LOCS = list(SITES) + list(OTHER_PLACES) + ["autre", "noGPS"]
    fcat = d.folder_sensor.cat.categories.tolist(); lcat = d["loc"].cat.categories.tolist()
    folder = np.array([SENSORS.index(c) for c in fcat], "int8")[d.folder_sensor.cat.codes.to_numpy()]
    loc = np.array([LOCS.index(c) for c in lcat], "int8")[d["loc"].cat.codes.to_numpy()]
    exp_of = np.array([LOCS.index(EXPECTED_SITE[s]) for s in SENSORS], "int8")
    exp = exp_of[folder]
    SITE_IDS = [LOCS.index(k) for k in SITES]; NOGPS = LOCS.index("noGPS"); AUTRE = LOCS.index("autre")
    sensor = folder.copy()
    status = np.zeros(n, "int8"); reasons = [""]; rcode = {"": 0}; reason = np.zeros(n, "int16")
    T = d.t_utc.astype("int64").to_numpy()          # ns UTC (avoids Timestamp objects, very expensive)
    tmin = T // 60_000_000_000
    def drop(idx, why):
        idx = idx[status[idx] != 2]
        if why not in rcode: rcode[why] = len(reasons); reasons.append(why)
        status[idx] = 2; reason[idx] = rcode[why]
    key = ["t_utc", "temp_c", "rh_pct", "pm1", "pm25", "pm4", "pm10", "lat", "lon"]

    # ---------- phase 0: time later than the download (wrong clock); GPS drift passing over another house
    if "after_download" in d.columns:
        drop(np.flatnonzero(d.after_download.to_numpy()), "apres_releve")
    gv = d.gps_valid.to_numpy(); FUc = d.file_uid.cat.codes.to_numpy().astype("int64")
    tab = pd.DataFrame({"u": FUc[gv], "l": loc[gv]})
    cnt = tab.groupby(["u", "l"]).size(); tot = tab.groupby("u").size()
    share = pd.Series(cnt.to_numpy() / tot.reindex(cnt.index.get_level_values(0)).to_numpy(),
                      index=cnt.index.get_level_values(0) * 100 + cnt.index.get_level_values(1))
    oi = np.flatnonzero(gv & np.isin(loc, SITE_IDS) & (loc != exp))
    drift = oi[share.reindex(FUc[oi] * 100 + loc[oi]).to_numpy() < FILE_SHARE_MIN]
    loc[drift] = AUTRE                      # treated as off site for the folder's sensor (GPS step)
    del tab, cnt, tot, share

    # ---------- phase 1
    for idx in _day_index(d):
        g = d.iloc[idx]; f = folder[idx]; lc = loc[idx]; ex = exp[idx]
        h = pd.util.hash_pandas_object(g[key], index=False).to_numpy()
        # b) exact duplicates within the same folder
        drop(idx[pd.DataFrame({"f": f, "h": h}).duplicated().to_numpy()], "doublon_meme_dossier")
        # c) copies across folders
        L = status[idx] != 2
        t = pd.DataFrame({"h": h, "f": f, "home": ex == lc})[L]
        nf = t.groupby("h").f.transform("nunique").to_numpy(); anyh = t.groupby("h").home.transform("any").to_numpy()
        # folders for which the copy is "at home": > 1 when the copy sits in the indoor AND the outdoor
        # folder of the same house (same GPS); GPS cannot tell them apart (fix 2026-11-05: such copies
        # were kept in both units, e.g. I3/O2 on 30/03-02/04)
        nfh = t.assign(fh=t.f.where(t.home)).groupby("h").fh.transform("nunique").to_numpy()
        li = idx[np.flatnonzero(L)]; home = t.home.to_numpy()
        drop(li[(nf > 1) & (nfh > 1)], "copie_ambigue")
        drop(li[(nf > 1) & anyh & ~home], "copie_dans_mauvais_dossier")
        drop(li[(nf > 1) & ~anyh], "copie_ambigue")
        # d) places outside the deployment
        L = status[idx] != 2
        for p in OTHER_PLACES:
            drop(idx[L & (lc == LOCS.index(p))], f"hors_site_{p}")
        drop(idx[L & (lc == AUTRE)], "hors_site_autre")
        # e0) frozen clock: after removing copies and off-site rows, a timestamp still present
        #     ≥ 2 times in a folder with different values → true instant unknown, all removed
        L = status[idx] != 2
        t = pd.DataFrame({"f": f, "t": T[idx]})[L]
        drop(idx[np.flatnonzero(L)[t.duplicated(keep=False).to_numpy()]], "horloge_figee")

    # ---------- phase 1b: salvage of off-site rows (doubtful GPS) and of frozen clocks
    salv = []
    TEMP = d.temp_c.to_numpy(); B10 = T // (600 * 10**9)
    gps_doubtful = np.zeros(n, bool); t_unc = np.full(n, np.nan, "float32")
    if "t_source" in d.columns:     # untimed rows dated in S1b
        t_rec = (d.t_source != "clock").to_numpy() & d.t_source.notna().to_numpy()
        t_unc[t_rec] = d.t_uncert_s.to_numpy()[t_rec]
    else:
        t_rec = np.zeros(n, bool)
    live = status != 2
    scope_id = {s: SENSORS.index(s) for s in SCOPE}
    homeidx, ownmin, folderT, refser = {}, {}, {}, {}
    for s, k in scope_id.items():
        m = live & (folder == k) & ((loc == exp) | (loc == NOGPS))
        ii = np.flatnonzero(m); ii = ii[np.argsort(T[ii], kind="stable")]
        homeidx[s] = ii; ownmin[s] = np.unique(tmin[ii])
        mf = np.flatnonzero(live & (folder == k)); folderT[s] = np.sort(T[mf])
        mr = live & (folder == k) & (loc == exp)
        refser[s] = pd.Series(TEMP[mr]).groupby(B10[mr]).mean()
    EW = EDGE_WINDOW.value

    def best_r(times, temps, self_s):
        x = pd.Series(temps).groupby(times // (600 * 10**9)).mean()
        best, who = np.nan, ""
        for s, r in refser.items():
            if s == self_s: continue
            j = x.index.intersection(r.index)
            if len(j) < MIN_BINS_R: continue
            c = float(np.corrcoef(x.loc[j].to_numpy(), r.loc[j].to_numpy())[0, 1])
            if np.isnan(best) or c > best: best, who = c, s
        return best, who

    def edges(s, t_first, t_last, temp_first, temp_last):
        """Temperature jumps at the edges against the sensor's at-home rows (None if no neighbour within 30 min)."""
        hi_, hT = homeidx[s], T[homeidx[s]]
        k = np.searchsorted(hT, t_first)
        a = abs(float(np.median(TEMP[hi_[max(0, k - 12):k]])) - temp_first) if k > 0 and t_first - hT[k - 1] <= EW else None
        k = np.searchsorted(hT, t_last, side="right")
        b = abs(float(np.median(TEMP[hi_[k:k + 12]])) - temp_last) if k < len(hT) and hT[k] - t_last <= EW else None
        return a, b

    def setreason(ii, w, st=0):
        if w not in rcode: rcode[w] = len(reasons); reasons.append(w)
        status[ii] = st; reason[ii] = rcode[w]

    off = [rcode[r] for r in list(rcode) if r.startswith("hors_site_") and r[10:] not in SALVAGE_EXCLUDE]
    LAT_ = d.lat.to_numpy(); LON_ = d.lon.to_numpy()

    def gps_state(ii):
        """Share of rows whose position is identical to the previous one (≥ 95 %: frozen GPS)."""
        o_ = np.argsort(T[ii], kind="stable"); a_, b_ = LAT_[ii][o_], LON_[ii][o_]
        same = float(np.mean((np.diff(a_) == 0) & (np.diff(b_) == 0))) if len(ii) > 1 else np.nan
        return same, ("figé" if same >= 0.95 else "vivant" if same < 0.5 else "mixte")

    # off-site rows whose timestamp is repeated in the folder: frozen clock (handled in (2), not in (0)/(1))
    ca = np.flatnonzero(((status != 2) | np.isin(reason, off)) & np.isin(folder, list(scope_id.values())))
    dupm = pd.DataFrame({"f": folder[ca], "t": T[ca]}).duplicated(keep=False).to_numpy()
    fz_off = ca[dupm & np.isin(reason[ca], off)]
    if len(fz_off): setreason(fz_off, "horloge_figee", st=2)

    # (0) short GPS excursion: the sensor is at home just before and just after, the temperature is continuous
    cand = np.flatnonzero(np.isin(reason, off) & np.isin(folder, list(scope_id.values())))
    if len(cand):
        o = pd.DataFrame({"i": cand, "f": folder[cand], "t": T[cand]}).sort_values(["f", "t"], kind="stable")
        ne = ((o.f != o.f.shift()) | (o.t.diff() > EXC_GAP.value)).cumsum().to_numpy()
        for _, ob in o.groupby(ne):
            ii = ob.i.to_numpy(); tt = T[ii]
            if tt[-1] - tt[0] > EXC_MAX.value: continue
            s = SENSORS[ob.f.iloc[0]]; tp = TEMP[ii]
            ea, eb = edges(s, tt[0], tt[-1], float(np.median(tp[:12])), float(np.median(tp[-12:])))
            if ea is None or eb is None or max(ea, eb) > EDGE_DT_MAX: continue
            dmax = float(np.max(np.hypot((LAT_[ii] - SITES[EXPECTED_SITE[s]][0]) * 110_540,
                                         (LON_[ii] - SITES[EXPECTED_SITE[s]][1]) * 102_400)))
            setreason(ii, "gps_excursion"); gps_doubtful[ii] = True
            same, st = gps_state(ii)
            salv.append(dict(kind="excursion", sensor=s, place=f"max {dmax:.0f} m", n_rows=len(ii),
                             t0=pd.Timestamp(int(tt[0]), tz="UTC").tz_convert(LOCAL_TZ),
                             t1=pd.Timestamp(int(tt[-1]), tz="UTC").tz_convert(LOCAL_TZ), overlap=np.nan, r=np.nan, ref="",
                             edge_start_dT=ea, edge_end_dT=eb, ratio=np.nan, gps_identical=round(same, 3), gps_state=st,
                             decision="keep", why="excursion courte, chez lui avant et après, température continue"))

    # (1) longer off-site period → doubtful GPS, returned to the sensor's house
    cand = np.flatnonzero(np.isin(reason, off) & np.isin(folder, list(scope_id.values())))
    if len(cand):
        o = pd.DataFrame({"i": cand, "f": folder[cand], "l": loc[cand], "t": T[cand]}).sort_values(["f", "l", "t"], kind="stable")
        nb = ((o.f != o.f.shift()) | (o.l != o.l.shift()) | (o.t.diff() > BLOCK_GAP.value)).cumsum().to_numpy()
        for _, ob in o.groupby(nb):
            ii = ob.i.to_numpy(); s = SENSORS[ob.f.iloc[0]]; place = LOCS[ob.l.iloc[0]]
            tt = T[ii]; tp = TEMP[ii]
            ov = float(np.isin(np.unique(tmin[ii]), ownmin[s]).mean())
            r, who = best_r(tt, tp, s)
            ea, eb = edges(s, tt[0], tt[-1], float(np.median(tp[:12])), float(np.median(tp[-12:])))
            ed = [e for e in (ea, eb) if e is not None]
            ok_edges = all(e <= EDGE_DT_MAX for e in ed)
            if ov > SALVAGE_MAX_OVERLAP: dec, why = "drop", "le capteur mesure aussi chez lui"
            elif not ok_edges: dec, why = "drop", "saut de température à un bord"
            elif np.isnan(r): dec, why = ("keep", "bloc court, bords continus") if ed else ("drop", "bloc court sans bord")
            elif r < SALVAGE_R_MIN: dec, why = "drop", "corrélation insuffisante"
            else: dec, why = "keep", "pas de recouvrement, bords continus, corrélé à une référence"
            if dec == "keep":
                setreason(ii, f"gps_douteux_{place}"); gps_doubtful[ii] = True
            same, st = gps_state(ii)
            salv.append(dict(kind="hors_site", sensor=s, place=place, n_rows=len(ii), gps_identical=round(same, 3), gps_state=st,
                             t0=pd.Timestamp(int(tt[0]), tz="UTC").tz_convert(LOCAL_TZ),
                             t1=pd.Timestamp(int(tt[-1]), tz="UTC").tz_convert(LOCAL_TZ),
                             overlap=round(ov, 3), r=round(r, 2) if not np.isnan(r) else np.nan, ref=who,
                             edge_start_dT=ea, edge_end_dT=eb, ratio=np.nan, decision=dec, why=why))

    # (2) frozen clock → rebuilt time: rows spread up to the next good timestamp
    if "horloge_figee" in rcode:
        fz = np.flatnonzero((reason == rcode["horloge_figee"]) & np.isin(folder, list(scope_id.values())))
        FU = d.file_uid.cat.codes.to_numpy(); LN = d.line_in_file.to_numpy()
        o = pd.DataFrame({"i": fz, "f": folder[fz], "u": FU[fz], "ln": LN[fz], "t": T[fz]}).sort_values(["u", "t", "ln"], kind="stable")
        files = np.unique(o.u.to_numpy())
        fr = np.flatnonzero(np.isin(FU, files) & live)          # valid rows of the same files
        fr = fr[np.lexsort((LN[fr], FU[fr]))]
        fr_u, fr_ln = FU[fr], LN[fr]
        for (u, t0), ob in o.groupby(["u", "t"], sort=False):
            if len(ob) < 2: continue
            ii = ob.i.to_numpy(); ln = ob.ln.to_numpy(); s = SENSORS[ob.f.iloc[0]]
            a, b = np.searchsorted(fr_u, u), np.searchsorted(fr_u, u, side="right")
            k = a + np.searchsorted(fr_ln[a:b], ln[-1], side="right")
            if k < b:                                           # next valid row in the same file
                jn = fr[k]; t_next = T[jn]; n_ = int(LN[jn] - ln[0]); where = "fichier"
            else:                                               # otherwise: first valid row of the folder after t0
                fT = folderT[s]; q = np.searchsorted(fT, t0, side="right")
                if q == len(fT): continue
                t_next = fT[q]; n_ = int(ln[-1] - ln[0] + 1); jn = None; where = "dossier"
            gap = (t_next - t0) / 1e9; exp_s = n_ * CADENCE_S
            ratio = gap / exp_s if exp_s > 0 else np.nan
            dec, why = "keep", "écart cohérent avec le nombre de lignes"
            if not (gap > 0 and (FROZEN_RATIO[0] <= ratio <= FROZEN_RATIO[1] or abs(gap - exp_s) <= FROZEN_ABS_TOL_S)):
                dec, why = "drop", "écart incohérent avec le nombre de lignes"
            newT = (t0 + np.round((ln - ln[0]) * (t_next - t0) / max(n_, 1))).astype("int64")
            r, who, ea, eb = np.nan, "", None, None
            if dec == "keep" and exp_s > FROZEN_LONG_S:
                r, who = best_r(newT, TEMP[ii], s)
                ea, eb = edges(s, newT[0], newT[-1], float(np.median(TEMP[ii][:12])), float(np.median(TEMP[ii][-12:])))
                if eb is None or eb > EDGE_DT_MAX: dec, why = "drop", "pas de raccord avec la ligne suivante"
                elif np.isnan(r) or r < FROZEN_R_MIN: dec, why = "drop", "corrélation insuffisante"
                else: why = "écart cohérent, raccord et corrélation OK"
            if dec == "keep":
                T[ii] = newT; setreason(ii, "horloge_reconstruite"); t_rec[ii] = True
                gps_doubtful[ii[(loc[ii] != exp[ii]) & (loc[ii] != NOGPS)]] = True   # position outside the house
                t_unc[ii] = abs(gap - exp_s)
            salv.append(dict(kind="horloge_figee", sensor=s, place=where, n_rows=len(ii),
                             t0=pd.Timestamp(int(t0), tz="UTC").tz_convert(LOCAL_TZ),
                             t1=pd.Timestamp(int(t_next), tz="UTC").tz_convert(LOCAL_TZ),
                             overlap=np.nan, r=round(r, 2) if not np.isnan(r) else np.nan, ref=who,
                             edge_start_dT=ea, edge_end_dT=eb, ratio=round(ratio, 3), decision=dec, why=why))
        if t_rec.any():
            tmin[:] = T // 60_000_000_000
            d["t_utc"] = pd.DatetimeIndex(T.view("datetime64[ns]")).tz_localize("UTC")

    # ---------- phase 2: blocks on another sensor's site
    live = status != 2
    other = np.flatnonzero(live & np.isin(loc, SITE_IDS) & (loc != exp))
    home_rows = live & (loc == exp)
    sid = {s: SENSORS.index(s) for s in SENSORS}
    gv = d.gps_valid.to_numpy(); LAT = d.lat.to_numpy(); LON = d.lon.to_numpy()
    own_min = {s: set(tmin[home_rows & (folder == sid[s])]) for s in SENSORS}
    ref = {s: (float(np.median(LAT[home_rows & (folder == sid[s]) & gv])), float(np.median(LON[home_rows & (folder == sid[s]) & gv])))
           for s in SENSORS if (home_rows & (folder == sid[s]) & gv).any()}
    blocks = []
    if len(other):
        o = pd.DataFrame({"i": other, "f": [SENSORS[k] for k in folder[other]], "site": [LOCS[k] for k in loc[other]],
                          "t": T[other]}).sort_values(["f", "site", "t"])
        newb = (o.f != o.f.shift()) | (o.site != o.site.shift()) | (o.t.diff() > BLOCK_GAP.value)
        o["block"] = newb.cumsum()
        for b, ob in o.groupby("block"):
            ii = ob.i.to_numpy(); src = ob.f.iloc[0]; site = ob.site.iloc[0]
            cands = [s for s, e in EXPECTED_SITE.items() if e == site and s != src and s in SCOPE]
            mins = set(tmin[ii])
            busy = {s: len(own_min.get(s, set()) & mins) / len(mins) for s in cands}
            free = [s for s in cands if busy[s] == 0]
            la = float(np.median(LAT[ii])); lo_ = float(np.median(LON[ii]))
            dist = {s: float(np.hypot((la - ref[s][0]) * 110_540, (lo_ - ref[s][1]) * 102_400)) for s in cands if s in ref}
            choice, why = None, ""
            if len(free) == 1:
                choice, why = free[0], "seul capteur du site sans données à ces instants"
            elif len(free) > 1:     # GPS cannot tell indoor from outdoor at the same house
                why = "deux capteurs de la maison sans données : impossible de choisir"
            else:
                why = "les capteurs du site ont déjà des données à ces instants"
            t0 = pd.Timestamp(int(ob.t.min()), tz="UTC").tz_convert(LOCAL_TZ); t1 = pd.Timestamp(int(ob.t.max()), tz="UTC").tz_convert(LOCAL_TZ)
            bid = f"{src}@{site}:{t0:%Y-%m-%dT%H:%M}"
            auto = choice
            if overrides is not None and bid in set(overrides.block_id):
                ov = overrides.set_index("block_id").loc[bid]
                choice = None if ov.decision == "drop" else ov.decision
                why = f"décision manuelle ({ov.status_validation}) : {ov.justification}"
            blocks.append(dict(block_id=bid, folder=src, site=site, n_rows=len(ii),
                               t0=t0, t1=t1,
                               candidates=",".join(cands), occupation={k: round(v, 2) for k, v in busy.items()},
                               gps_dist_m={k: round(v, 1) for k, v in dist.items()},
                               auto_decision=auto or "drop", decision=choice or "drop", why=why))
            if choice == src:                      # same device, but moved to another site
                w = f"deplace_{src}_vers_site_{site}"
                if w not in rcode: rcode[w] = len(reasons); reasons.append(w)
                reason[ii] = rcode[w]
            elif choice:
                sensor[ii] = sid[choice]; status[ii] = 1
                w = f"reattribue_{src}_vers_{choice}"
                if w not in rcode: rcode[w] = len(reasons); reasons.append(w)
                reason[ii] = rcode[w]
            else:
                drop(ii, "autre_site_non_resolu")

    # ---------- phase 3: a sensor can record only one stream
    live = status != 2
    FUc = d.file_uid.cat.codes.to_numpy()
    # (a) two files of the same sensor interleaved in time (pattern A B A): keep the one whose GPS
    #     is at the sensor's house; on a tie (e.g. no GPS), remove both over the common period
    for k in np.unique(sensor[live]):
        ii = np.flatnonzero((status != 2) & (sensor == k)); ii = ii[np.argsort(T[ii], kind="stable")]
        u = FUc[ii]
        if len(ii) < 3: continue
        alt = np.r_[False, (u[:-2] == u[2:]) & (u[1:-1] != u[:-2]), False]
        if not alt.any(): continue
        pr = pd.DataFrame({"u": u[alt], "h": np.r_[u[0], u[:-1]][alt]}).value_counts()
        for (fu, fh), cnt_ in pr.items():
            if cnt_ < OVERLAP_MIN_ROWS: continue
            su = ii[(u == fu) & (status[ii] != 2)]; sh_ = ii[(u == fh) & (status[ii] != 2)]
            if not len(su) or not len(sh_): continue
            t0 = max(T[su].min(), T[sh_].min()); t1 = min(T[su].max(), T[sh_].max())
            ru = su[(T[su] >= t0) & (T[su] <= t1)]; rh = sh_[(T[sh_] >= t0) & (T[sh_] <= t1)]
            hu = np.mean(loc[ru] == exp_of[k]) if len(ru) else 0; hh = np.mean(loc[rh] == exp_of[k]) if len(rh) else 0
            if hu > hh: drop(rh, "fichiers_superposes")
            elif hh > hu: drop(ru, "fichiers_superposes")
            else: drop(np.r_[ru, rh], "fichiers_superposes")
    # (b) file with more rows than its duration allows (two streams in the same file)
    live = np.flatnonzero(status != 2)
    g = pd.DataFrame({"u": FUc[live], "t": T[live]}).groupby("u").t.agg(["size", "min", "max"])
    dense = g.index[g["size"] > FILE_DENSITY_MAX * ((g["max"] - g["min"]) / 1e9 / CADENCE_S + 1) + OVERLAP_MIN_ROWS]
    if len(dense): drop(live[np.isin(FUc[live], dense)], "fichier_trop_dense")

    d["sensor"] = pd.Categorical.from_codes(sensor, SENSORS)
    d["status"] = pd.Categorical.from_codes(status, STATUS)
    d["reason"] = pd.Categorical.from_codes(reason, reasons)
    if "t_source" in d.columns:     # kept rows whose time comes from S1b: explicit reason
        for w, code in (("interp", "heure_interpolee"), ("extrap", "heure_extrapolee"), ("visit_chain", "heure_par_visites"),
                        ("clock_jump", "saut_horloge_corrige")):
            mm = (d.t_source == w).to_numpy() & (status != 2) & (reason == 0)
            if mm.any():
                if code not in rcode: rcode[code] = len(reasons); reasons.append(code)
                reason[mm] = rcode[code]
    if "t_source" in d.columns and "horloge_reconstruite" in rcode:
        ts = d.t_source.astype("category").cat.set_categories(T_SOURCES).cat.codes.to_numpy().copy()
        ts[reason == rcode["horloge_reconstruite"]] = T_SOURCES.index("frozen_rebuilt")
        d["t_source"] = pd.Categorical.from_codes(ts, T_SOURCES)
    d["reason"] = pd.Categorical.from_codes(reason, reasons)
    d["loc"] = pd.Categorical.from_codes(loc, LOCS)       # with the reclassified GPS drifts (phase 0)
    d["gps_doubtful"] = gps_doubtful & (status != 2)
    d["t_reconstructed"] = t_rec & (status != 2)
    d["t_uncert_s"] = np.where(d.t_reconstructed.to_numpy(), t_unc, np.nan).astype("float32")
    d.attrs["blocks"] = pd.DataFrame(blocks)
    d.attrs["salvage"] = pd.DataFrame(salv)
    return d


# ==========================================================================
# S2 outputs
# ==========================================================================
def run_attribution(save: bool = True):
    """Loads S1, applies the attribution (with the manual decisions), writes the S2 outputs."""
    d = load_s1()
    oow = d.attrs.pop("out_of_window"); undated = d.attrs.pop("undated", {})
    ov_path = DOC / "attribution_overrides.csv"
    ov = pd.read_csv(ov_path) if ov_path.exists() else None
    d = attribute(d, ov)
    blocks = d.attrs.pop("blocks")
    salvage = d.attrs.pop("salvage")
    # actual site: GPS place if it is a deployment site, otherwise the expected site of the attributed sensor
    SITE_L = list(SITES)
    exp_code = np.array([SITE_L.index(EXPECTED_SITE[x]) for x in SENSORS], "int8")[d.sensor.cat.codes.to_numpy()]
    lcat = d["loc"].cat.categories.tolist()
    loc_code = np.array([SITE_L.index(c) if c in SITE_L else -1 for c in lcat], "int8")[d["loc"].cat.codes.to_numpy()]
    d["site"] = pd.Categorical.from_codes(np.where(loc_code >= 0, loc_code, exp_code), SITE_L)
    if save:
        d[["file_uid", "line_in_file", "folder_sensor", "t_utc", "sensor", "site", "status", "reason",
           "gps_doubtful", "t_reconstructed", "t_uncert_s"] + (["t_source"] if "t_source" in d.columns else [])].to_parquet(
            OUT / "S2_decisions.parquet", index=False, compression="zstd")
        blocks.to_csv(OUT / "S2_blocks.csv", index=False)
        pd.DataFrame(CLOCK_JUMP_LOG).to_csv(OUT / "S1_clock_jumps.csv", index=False)
        salvage.to_csv(OUT / "S2_salvage.csv", index=False)
        pd.DataFrame({"lignes_hors_fenetre": pd.Series(oow), "lignes_sans_heure_non_datees": pd.Series(undated)}).to_csv(
            OUT / "S2_out_of_window.csv")
        tab = d.groupby(["reason", "folder_sensor"], observed=True).size().unstack(fill_value=0)
        tab.to_csv(OUT / "S2_summary_reasons.csv")
        cols = ["sensor", "site", "t_utc", "lat", "lon", "gps_valid", "temp_c", "rh_pct",
                "pm1", "pm25", "pm4", "pm10", "gps_doubtful", "t_reconstructed", "t_uncert_s", "t_source",
                "folder_sensor", "file_uid", "line_in_file", "status", "reason"]
        cols = [c for c in cols if c in d.columns]
        keepmask = (d.status != "drop").to_numpy()
        for s_ in SCOPE:       # one file per attributed sensor (memory); scope only
            m = keepmask & (d.sensor == s_).to_numpy()
            if m.any():
                d.loc[m, cols].sort_values("t_utc").to_parquet(OUT / f"S2_attributed_{s_}.parquet",
                                                               index=False, compression="zstd")
    d.attrs["salvage"] = salvage
    return d, blocks, oow


# ==========================================================================
# S3 — self-heating of the outdoor sensors (warm_bias flag)
# ==========================================================================
# Reference: the indoor sensor of the same house. At night (01–05 local) there is no sun and the outdoor air
# cools faster than the indoor air: a healthy outdoor sensor is colder than the indoor one (−1 to −5 °C).
WB_PAIRS = {"O_3": "I_4", "O_4": "I_1", "O_2": "I_3"}     # outdoor → indoor of the same house
WB_NIGHT_HOURS = (1, 2, 3, 4)                             # 01:00–04:59 local (before dawn: sunrise ≈ 05:05 in Dec.)
WB_MIN_BINS = 12                                          # ≥ 2 h of common 10-min means during the night
WB_THRESHOLD = 2.0                                        # °C: outdoor − indoor > +2 °C = warm night
WB_END_RUN = 3                                            # a warm episode ends only after 3 consecutive normal nights
# Dated events from the field notebook: from this date on, the state becomes the one given (to fill gaps)
WB_EVENTS = {"O_3": [("2026-03-19", "ok")]}               # 19/03: O3 fan repaired


def _wb_nights(out_s, in_s):
    """Median night-time outdoor − indoor difference, one value per night (local day) or NaN."""
    ser = {}
    for k in (out_s, in_s):
        a = pd.read_parquet(OUT / f"S2_attributed_{k}.parquet", columns=["t_utc", "temp_c"]).set_index("t_utc").temp_c
        # raw temperatures (decision 2026-11-03): no Kestrel offset, since we do not know when during the
        # campaign a unit's bias developed; any constant bias between the two units of a pair stays in the difference
        a = a.resample("10min").mean(); a.index = a.index.tz_convert(LOCAL_TZ).tz_localize(None); ser[k] = a
    df = pd.DataFrame(ser)
    n = df[df.index.hour.isin(WB_NIGHT_HOURS)].dropna()
    d = n[out_s] - n[in_s]
    g = d.groupby(d.index.normalize())
    med = g.median()[g.size() >= WB_MIN_BINS]
    days_out = df[out_s].dropna().index.normalize().unique()
    return med, days_out


def warm_bias_days(out_s: str) -> pd.DataFrame:
    """One row per local day on which the outdoor sensor has data: night-time difference, night state,
    state after the episode rule, final state of the day (ok / warm_bias / unknown) and the reason."""
    med, days_out = _wb_nights(out_s, WB_PAIRS[out_s])
    nights = med.sort_index()
    raw = np.where(nights > WB_THRESHOLD, "warm_bias", "ok")
    # episode rule: a warm episode ends only after WB_END_RUN consecutive normal measured nights
    ep = raw.copy(); in_ep = False; buf = []
    for k, st in enumerate(raw):
        if st == "warm_bias":
            if in_ep:
                for j in buf: ep[j] = "warm_bias"          # isolated normal nights within the episode
            buf = []; in_ep = True
        elif in_ep:
            buf.append(k)
            if len(buf) >= WB_END_RUN: in_ep = False; buf = []
    for j in buf: ep[j] = "warm_bias"                     # data end before 3 normal nights: episode not closed
    night_state = pd.Series(ep, index=nights.index)
    days = pd.DatetimeIndex(sorted(set(days_out) | set(nights.index)))
    t = pd.DataFrame(index=days)
    t["dT_night"] = nights.reindex(days)
    t["night_state"] = pd.Series(raw, index=nights.index).reindex(days)
    t["state"] = night_state.reindex(days); t["why"] = np.where(t.state.notna(), "nuit mesurée", "")
    t.loc[(t.night_state == "ok") & (t.state == "warm_bias"), "why"] = "nuit normale isolée dans un épisode chaud"
    # days without a measured night: nearest measured night before and after (or field-notebook event)
    known = night_state
    ev = [(pd.Timestamp(d_), s_) for d_, s_ in WB_EVENTS.get(out_s, [])]
    for d0 in t.index[t.state.isna()]:
        b = known[:d0 - pd.Timedelta("1D")]; a = known[d0 + pd.Timedelta("1D"):]
        sb = b.iloc[-1] if len(b) else None; sa = a.iloc[0] if len(a) else None
        evs = [(de, se) for de, se in ev if (len(b) == 0 or de >= b.index[-1]) and (len(a) == 0 or de <= a.index[0])]
        if evs:                                           # a dated event falls within the gap
            de, se = evs[0]
            st, why = (sb, "avant l'événement du cahier de terrain") if d0 < de else (se, "après l'événement du cahier de terrain")
            if st is None: st, why = "unknown", "pas de nuit mesurée avant l'événement"
        elif sb is not None and sb == sa:
            st, why = sb, "trou : même état avant et après"
        elif sb is None or sa is None:
            st, why = "unknown", "trou en début ou fin de données"
        else:
            st, why = "unknown", "trou : état différent avant et après"
        t.loc[d0, ["state", "why"]] = [st, why]
    t.index.name = "day_local"
    return t


def run_warm_bias(save: bool = True) -> pd.DataFrame:
    """S3 — daily warm_bias flag for each outdoor sensor (O_2, O_3, O_4)."""
    parts = []
    for o in WB_PAIRS:
        if o in SCOPE and WB_PAIRS[o] in SCOPE:
            t = warm_bias_days(o).reset_index(); t.insert(0, "sensor", o); t.insert(1, "reference", WB_PAIRS[o]); parts.append(t)
    res = pd.concat(parts, ignore_index=True)
    if save: res.to_csv(OUT / "S3_warm_bias_days.csv", index=False)
    return res


def warm_bias_for(sensor: str, t_utc: pd.Series) -> np.ndarray:
    """warm_bias state of each row (local day); "not_tested" for indoor sensors."""
    p = OUT / "S3_warm_bias_days.csv"
    if sensor not in WB_PAIRS or not p.exists():
        return np.full(len(t_utc), "not_tested", dtype=object)
    t = pd.read_csv(p, parse_dates=["day_local"]); t = t[t.sensor == sensor].set_index("day_local").state
    day = t_utc.dt.tz_convert(LOCAL_TZ).dt.tz_localize(None).dt.normalize()
    return day.map(t).fillna("unknown").to_numpy(dtype=object)
