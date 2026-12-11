"""Command line: python -m octopus_fixed [paths] <step> [options]

Steps, in order (each reads the outputs of the previous ones):
  ingest        S1  read the raw hourly files, date the untimed rows            (--sensors to run a few at a time)
  attribute     S2  clock jumps, window, copies, misfiled files, GPS, salvage, frozen clocks
  kestrel           end-of-campaign check against the Kestrel 5400 (selection only, no correction)
  warm-bias     S3  night-time self-heating flag of the outdoor units
  sites             static coordinates of the units and sites
  availability      complete days per unit and variable
  release           one CSV per unit in the published format
  figures           figure justifying the released temperature and humidity (paper)
  all               everything above, in this order
"""
import argparse
import os
import time
from . import pipeline as fc

STEPS = ["ingest", "attribute", "kestrel", "warm-bias", "sites", "availability", "release", "figures"]


def main(argv=None):
    p = argparse.ArgumentParser(prog="octopus_fixed", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raw", default=os.environ.get("OCTOPUS_RAW_DIR"), help="folder with one sub-folder per lab id (I_1 … O_4)")
    p.add_argument("--calibration", default=os.environ.get("OCTOPUS_CALIBRATION_DIR"),
                   help="co-location folder: RefTemp/ (Kestrel) and I1, I3, I4, O2, O3, O4/")
    p.add_argument("--out", default=os.environ.get("OCTOPUS_OUT_DIR", "output"), help="output folder (default: ./output)")
    p.add_argument("step", choices=STEPS + ["all"])
    p.add_argument("--sensors", nargs="+", help="lab ids for ingest / release (default: all)")
    p.add_argument("--coord-decimals", type=int, default=6, help="release: decimals of the static coordinates")
    p.add_argument("--all-trh", action="store_true",
                   help="release: internal variant with raw T/RH on every row, written to <out>/release_all_trh/")
    a = p.parse_args(argv)

    fc.configure(raw_dir=a.raw, out_dir=a.out)
    for step in (STEPS if a.step == "all" else [a.step]):
        t0 = time.time(); print(f"== {step}")
        if step == "ingest":
            if not a.raw: p.error("--raw is required for ingest")
            fc.run_ingest(a.sensors)
        elif step == "attribute":
            fc.run_attribution(save=True)
        elif step == "kestrel":
            if not a.calibration: p.error("--calibration is required for kestrel")
            from . import kestrel; kestrel.run(a.calibration, fc.OUT_ROOT)
        elif step == "warm-bias":
            fc.run_warm_bias(save=True)
        elif step == "sites":
            from . import sites; sites.run()
        elif step == "availability":
            from . import availability; availability.run()
        elif step == "release":
            from . import release
            release.run(a.sensors, a.coord_decimals, a.all_trh)
        elif step == "figures":
            if not a.calibration: p.error("--calibration is required for figures")
            from . import figures; figures.run(a.calibration)
        print(f"   {step} done in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
