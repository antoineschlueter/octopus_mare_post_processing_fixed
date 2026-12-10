"""Figures justifying which temperature and humidity records are released (Data Descriptor, technical validation).

Two figures (<out>/figures/, pdf and png):
  fixed_trh_colocation  June 2026 co-location: unit minus Kestrel 5400, (a) temperature and (b) relative humidity
                        (10-min means). Three units track the reference; three read 7–8 °C too warm and 23–26 % RH
                        too dry (the HS3003 measures both, and RH is relative to the sensor's own temperature).
  fixed_warm_nights     night-time outdoor minus indoor temperature (raw, 01:00–04:59 local) at the three released
                        sites. Above +2 °C the outdoor box heats itself (internal warm_bias check, S3).
"""
from pathlib import Path
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from . import pipeline as fc
from . import kestrel
from .names import new_name

REPAIR = pd.Timestamp("2026-03-19")
VALID = {"I_2", "I_3", "O_3"}                       # published names that tracked the Kestrel in June
COL_VALID = {"I_2": "#1b6ca8", "I_3": "#2a9d8f", "O_3": "#e07a1f"}
COL_FAIL = {"O_2": "#9a9a9a", "I_4": "#b8b8b8", "O_4": "#7a7a7a"}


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
    dest = fc.OUT_ROOT / "figures"; dest.mkdir(parents=True, exist_ok=True)

    def save(fig, name):
        for ext in ("pdf", "png"):
            fig.savefig(dest / f"{name}.{ext}", dpi=200, bbox_inches="tight")
        plt.close(fig)
        print("->", dest / f"{name}.pdf")

    fig = plt.figure(figsize=(7.4, 2.8))
    gs = fig.add_gridspec(1, 2, wspace=0.28)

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

    save(fig, "fixed_trh_colocation")

    # night-time outdoor minus indoor, the three released outdoor units
    pairs = [("O_4", "I_1", "route 2"), ("O_3", "I_4", "route 3"), ("O_2", "I_3", "route 4")]   # lab ids
    note = {"O_4": "indoor reference I_2 reads +2.3 °C in June",
            "O_3": "19 Mar: O_3 fan repaired, I_3 board replaced",
            "O_2": "never warm, but both units read ~7 °C too warm in June"}
    fig = plt.figure(figsize=(7.4, 4.6))
    gc = fig.add_gridspec(3, 1, hspace=0.12)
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
        if k < 2:
            plt.setp(ax.get_xticklabels(), visible=False)
    axes[-1].legend(loc="lower right", fontsize=7, frameon=False, ncol=2)
    axes[0].set_xlim(pd.Timestamp("2025-12-01"), pd.Timestamp("2026-05-01"))
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%b"))

    save(fig, "fixed_warm_nights")
