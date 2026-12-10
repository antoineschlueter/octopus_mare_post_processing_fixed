"""Figure justifying which temperature and humidity records are released (Data Descriptor, technical validation).

(a, b) June 2026 co-location: unit minus Kestrel 5400 temperature and relative humidity (10-min means). Three
    units track the reference; three read 7–8 °C too warm and 23–26 % RH too dry (the HS3003 measures both, and
    relative humidity is relative to the sensor's own temperature, so a warm sensor reads too dry).
(c) Night-time outdoor minus indoor temperature (raw, 01:00–04:59 local) at the three released sites. Above +2 °C
    the outdoor box heats itself (internal warm_bias check, S3; not a released column).
(d) What is released: temperature and humidity status per unit and local day; warm_bias days are shown among the
    days that are not released anyway.

Output: <out>/figures/fixed_trh_selection.pdf and .png
"""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.colors import ListedColormap
from . import pipeline as fc
from . import kestrel
from .names import RELEASED, new_name, UNITS

REPAIR = pd.Timestamp("2026-03-19")
VALID = {"I_2", "I_3", "O_3"}                       # published names that tracked the Kestrel in June
COL_VALID = {"I_2": "#1b6ca8", "I_3": "#2a9d8f", "O_3": "#e07a1f"}
COL_FAIL = {"O_2": "#9a9a9a", "I_4": "#b8b8b8", "O_4": "#7a7a7a"}
STATUS = ["no_data", "not_released", "warm_bias", "released"]
STATUS_COL = ["#ffffff", "#d9d9d9", "#e8a39a", "#2e7d32"]
STATUS_LABEL = ["fewer than 23 h of data", "not released", "not released, warm_bias (self-heating)", "released"]


def _label(new):
    lab = {v[0]: k for k, v in UNITS.items()}[new]
    return f"{new} (route {UNITS[lab][2]}, {'indoor' if new[0] == 'I' else 'outdoor'})"


def _night_diff_raw(out_lab, in_lab):
    ser = {}
    for k in (out_lab, in_lab):
        a = pd.read_parquet(fc.OUT / f"S2_attributed_{k}.parquet", columns=["t_utc", "temp_c"]).set_index("t_utc").temp_c
        a = a.resample("10min").mean(); a.index = a.index.tz_convert(fc.LOCAL_TZ).tz_localize(None); ser[k] = a
    df = pd.DataFrame(ser)
    n = df[df.index.hour.isin(fc.WB_NIGHT_HOURS)].dropna()
    d = n[out_lab] - n[in_lab]
    g = d.groupby(d.index.normalize())
    return g.median()[g.size() >= fc.WB_MIN_BINS]


def run(cal_dir):
    plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})
    fig = plt.figure(figsize=(7.4, 10.0))
    gs = fig.add_gridspec(3, 2, height_ratios=[1.0, 1.7, 1.1], hspace=0.45, wspace=0.28)
    gc = gs[1, :].subgridspec(3, 1, hspace=0.12)

    # (a) June co-location, temperature and humidity
    cal = Path(cal_dir)
    K = kestrel.read_kestrel(cal)
    J = {lab: kestrel.read_octopus(cal, lab).join(K, rsuffix="_ref", how="inner").dropna()[kestrel.STATS_WIN[0]:kestrel.STATS_WIN[1]]
         for lab in kestrel.SENS}
    for col, (var, unit, ttl) in enumerate([("T", "°C", "temperature"), ("RH", "% RH", "relative humidity")]):
        ax = fig.add_subplot(gs[0, col])
        for lab, j in J.items():
            new = new_name(lab)
            d = j[var] - j[f"{var}_ref"]
            ax.plot(d.index, d, color=COL_VALID.get(new, COL_FAIL.get(new)), lw=1.3 if new in VALID else 0.9,
                    label=new + ("" if new in VALID else " (fails)"))
        ax.axhline(0, color="k", lw=0.6)
        ax.set_ylabel(f"Unit − Kestrel ({unit})")
        ax.set_title(f"({'a' if col == 0 else 'b'}) {ttl.capitalize()}, 25–28 June 2026", loc="left", fontsize=9)
        ax.xaxis.set_major_locator(mdates.DayLocator()); ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
        if col == 1:
            h, l = ax.get_legend_handles_labels()
            o = sorted(range(len(l)), key=lambda i: (l[i].endswith("(fails)"), l[i]))
            ax.legend([h[i] for i in o], [l[i] for i in o], fontsize=7, frameon=False, loc="center left",
                      bbox_to_anchor=(1.0, 0.5))

    # (c) night-time outdoor minus indoor, the three released outdoor units
    pairs = [("O_4", "I_1", "route 2"), ("O_3", "I_4", "route 3"), ("O_2", "I_3", "route 4")]   # lab ids
    note = {"O_4": "indoor reference I_2 reads +2.3 °C in June",
            "O_3": "19 Mar: O_3 fan repaired, I_3 board replaced",
            "O_2": "never warm, but both units read ~7 °C too warm in June"}
    axes = []
    for k, (o, i, route) in enumerate(pairs):
        ax = fig.add_subplot(gc[k], sharex=axes[0] if axes else None); axes.append(ax)
        m = _night_diff_raw(o, i)
        warm = m > fc.WB_THRESHOLD
        ax.scatter(m.index[~warm], m[~warm], s=7, color="#555555", label="normal night")
        ax.scatter(m.index[warm], m[warm], s=7, color="#c0392b", label=f"warm night (> +{fc.WB_THRESHOLD:.0f} °C)")
        ax.axhline(fc.WB_THRESHOLD, color="#c0392b", ls=":", lw=0.9); ax.axhline(0, color="k", lw=0.6)
        ax.axvline(REPAIR, color="k", ls="--", lw=0.9, alpha=1.0 if o == "O_3" else 0.3)
        ax.set_ylim(-7, 10)
        ax.set_ylabel(f"{new_name(o)} − {new_name(i)}\n(°C)", fontsize=8)
        if o == "O_3":
            ax.text(REPAIR - pd.Timedelta("1D"), -6.3, note[o] + " ", ha="right", va="bottom", fontsize=7.5)
        else:
            ax.text(0.995, 0.95, note[o], transform=ax.transAxes, ha="right", va="top", fontsize=7.5)
        if k == 0:
            ax.set_title("(c) Night-time outdoor minus indoor temperature (raw, 01:00–04:59 local), per site",
                         loc="left", fontsize=9)
        if k < 2:
            plt.setp(ax.get_xticklabels(), visible=False)
    axes[-1].legend(loc="lower right", fontsize=7, frameon=False, ncol=2)
    axes[0].set_xlim(pd.Timestamp("2025-12-01"), pd.Timestamp("2026-05-01"))
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%b"))

    # (d) release status; warm_bias days from the internal S3 check
    ax = fig.add_subplot(gs[2, :])
    u = pd.read_csv(fc.OUT_ROOT / "release" / "metadata" / "usable_days_by_day.csv", parse_dates=["date"])
    order = [new_name(s) for s in RELEASED]
    days = pd.date_range("2025-12-01", "2026-04-30", freq="D")
    noon = pd.Series(days.tz_localize(fc.LOCAL_TZ) + pd.Timedelta("12h")).dt.tz_convert("UTC")
    rows = []
    for lab, s in zip(RELEASED, order):
        st = u[u.sensor == s].set_index("date").t_rh.reindex(days).fillna("no_data")
        wb = pd.Series(fc.warm_bias_for(lab, noon), index=days)
        st = st.where(~((wb == "warm_bias") & (st == "not_released")), "warm_bias")
        rows.append(st.map(STATUS.index).to_numpy())
    M = np.vstack(rows)
    x0, x1 = mdates.date2num(days[0]), mdates.date2num(days[-1] + pd.Timedelta("1D"))
    ax.imshow(M, aspect="auto", cmap=ListedColormap(STATUS_COL), vmin=0, vmax=len(STATUS) - 1,
              interpolation="nearest", extent=[x0, x1, len(order) - 0.5, -0.5])
    for k in range(len(order) + 1):
        ax.axhline(k - 0.5, color="white", lw=1.5)
    ax.axvline(REPAIR, color="k", ls="--", lw=0.9)
    ax.set_yticks(range(len(order))); ax.set_yticklabels([_label(s) for s in order])
    ax.xaxis_date(); ax.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
    for sp in ("left", "bottom"): ax.spines[sp].set_visible(False)
    ax.tick_params(length=0)
    n = u[u.t_rh == "released"].groupby("sensor").size()
    for k, s in enumerate(order):
        ax.text(x1 + 2, k, f"{int(n.get(s, 0))} d", va="center", fontsize=8)
    ax.set_title("(d) Temperature and humidity released, per unit and day (complete days counted on the right)",
                 loc="left", fontsize=9)
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, fc=c, ec="#999999", lw=0.5) for c in STATUS_COL],
              labels=STATUS_LABEL, ncol=4, fontsize=7.5, frameon=False, loc="upper center", bbox_to_anchor=(0.45, -0.12))

    dest = fc.OUT_ROOT / "figures"; dest.mkdir(parents=True, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(dest / f"fixed_trh_selection.{ext}", dpi=200, bbox_inches="tight")
    plt.close(fig)
    print("->", dest / "fixed_trh_selection.pdf")
