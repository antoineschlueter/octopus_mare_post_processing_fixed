"""Figure justifying which temperature and humidity records are released (Data Descriptor, technical validation).

(a) June 2026 co-location: unit minus Kestrel 5400 temperature (10-min means). Three units track the reference,
    three read 7–8 °C too warm.
(b) Route-3 site: night-time outdoor minus indoor temperature (raw values, 01:00–04:59 local). Above +2 °C the outdoor
    box heats itself; the fan repair of 19 March 2026 ends it.
(c) What is released: temperature and humidity status per unit and local day (usable_days_by_day.csv).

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
STATUS_COL = ["#ffffff", "#d9d9d9", "#c0392b", "#2e7d32"]
STATUS_LABEL = ["fewer than 23 h of data", "not released", "warm_bias (self-heating)", "released"]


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
    fig = plt.figure(figsize=(7.2, 8.4))
    gs = fig.add_gridspec(3, 1, height_ratios=[1.0, 0.9, 1.1], hspace=0.6)

    # (a) June co-location
    ax = fig.add_subplot(gs[0])
    cal = Path(cal_dir)
    K = kestrel.read_kestrel(cal)
    for lab in kestrel.SENS:
        new = new_name(lab)
        j = kestrel.read_octopus(cal, lab).join(K, rsuffix="_ref", how="inner").dropna()[kestrel.STATS_WIN[0]:kestrel.STATS_WIN[1]]
        d = (j["T"] - j["T_ref"])
        c = COL_VALID.get(new, COL_FAIL.get(new))
        ax.plot(d.index, d, color=c, lw=1.4 if new in VALID else 1.0,
                label=f"{new}: {d.mean():+.1f} °C" + ("" if new in VALID else " (fails)"))
    ax.axhline(0, color="k", lw=0.6)
    ax.set_ylabel("Unit − Kestrel (°C)")
    ax.set_title("(a) End-of-campaign check, 25–28 June 2026: three units track the reference, three read 7–8 °C too warm",
                 loc="left", fontsize=9)
    h, l = ax.get_legend_handles_labels()
    o = sorted(range(len(l)), key=lambda i: (l[i].endswith("(fails)"), l[i]))
    ax.legend([h[i] for i in o], [l[i] for i in o], ncol=1, fontsize=7.5, frameon=False, loc="center left",
              bbox_to_anchor=(1.0, 0.5), title="mean bias", title_fontsize=7.5, alignment="left")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b\n%H:%M"))

    # (b) route-3 night difference
    ax = fig.add_subplot(gs[1])
    m = _night_diff_raw("O_3", "I_4")                 # lab ids: O_3 outdoor, I_4 = published I_3 indoor
    warm = m > fc.WB_THRESHOLD
    ax.scatter(m.index[~warm], m[~warm], s=9, color="#555555", label="normal night")
    ax.scatter(m.index[warm], m[warm], s=9, color="#c0392b", label=f"warm night (> +{fc.WB_THRESHOLD:.0f} °C)")
    ax.axhline(fc.WB_THRESHOLD, color="#c0392b", ls=":", lw=0.9); ax.axhline(0, color="k", lw=0.6)
    ax.axvline(REPAIR, color="k", ls="--", lw=0.9)
    ax.text(REPAIR, ax.get_ylim()[1], "  19 Mar: O_3 fan repaired,\n  I_3 board replaced", va="top", fontsize=8)
    ax.set_ylabel("O_3 − I_3 at night (°C)")
    ax.set_title("(b) Route-3 site: the outdoor box heats itself until its fan is repaired", loc="left", fontsize=9)
    ax.legend(loc="lower left", fontsize=7.5, frameon=False)
    ax.set_xlim(pd.Timestamp("2025-12-01"), pd.Timestamp("2026-05-01"))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b"))

    # (c) release status
    ax = fig.add_subplot(gs[2])
    u = pd.read_csv(fc.OUT_ROOT / "release" / "metadata" / "usable_days_by_day.csv", parse_dates=["date"])
    order = [new_name(s) for s in RELEASED]
    days = pd.date_range("2025-12-01", "2026-04-30", freq="D")
    M = np.vstack([u[u.sensor == s].set_index("date").t_rh.reindex(days).map(STATUS.index).fillna(0).to_numpy()
                   for s in order])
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
    ax.set_title("(c) Temperature and humidity released, per unit and day (complete days counted on the right)",
                 loc="left", fontsize=9)
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, fc=c, ec="#999999", lw=0.5) for c in STATUS_COL],
              labels=STATUS_LABEL, ncol=4, fontsize=7.5, frameon=False, loc="upper center", bbox_to_anchor=(0.45, -0.12))

    dest = fc.OUT_ROOT / "figures"; dest.mkdir(parents=True, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(dest / f"fixed_trh_selection.{ext}", dpi=200, bbox_inches="tight")
    plt.close(fig)
    print("->", dest / "fixed_trh_selection.pdf")
