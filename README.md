# octopus_mare_post_processing_fixed

Processing code for the fixed part of an environmental sensing campaign in Maré, a complex of 15 favelas in Rio de Janeiro, Brazil. Eight Octopus units (developed by MIT) were installed at four sites, one indoors and one outdoors at each, from 1 December 2025 to 30 April 2026. Every 5 s they logged PM2.5, temperature, humidity and GPS to an SD card. This repository turns the hourly files copied from those cards into one clean CSV per unit. The output has repaired timestamps, static site coordinates, temperature and humidity only where they can be trusted, and quality flags.

PM2.5 calibration (DustTrak co-location) and the mobile part of the campaign are not part of this repository. The released files carry `pm2.5_raw`, which the common code of the data set calibrates downstream. The mobile part is in [octopus_mare_post_processing_mobile](https://github.com/vinconig/octopus_mare_post_processing_mobile).

The released dataset is *Participatory pedestrian and fixed-site environmental sensing data from Complexo da Maré, Rio de Janeiro* (Jansen, Bastos Moroz, Schlüter, Mora, Ratti): [doi.org/10.5281/zenodo.23105404](https://doi.org/10.5281/zenodo.23105404). This code produces its `data/fixed/` and `metadata/` files for the fixed units.

**The raw files are not available.** They hold GPS tracks recorded at private homes, so they cannot be shared, and the pipeline cannot be re-run from the start without them. The released dataset and this code are public. The code can be read and audited, and its tests run without any data. Run on the raw files, it reproduces every released data and metadata file byte for byte (SHA-256 in the release's `manifest.csv`).

This repository is for three uses:

- **Reviewing** how the released files came from the raw SD-card files: read [Pipeline](#pipeline) and [Method](#method).
- **Understanding a flag or a gap** in the released files: see [Released files](#released-files) and the [reason codes](#reason-codes).
- **Cleaning logs from similar low-cost loggers** (no RTC battery, SD-card copies, GPS): see [Adapting it to your own data](#adapting-it-to-your-own-data).

## Units and names

The code works with **lab ids**, the folder names of the SD-card copies. Released files use **published names**. Each unit is named after the walking route *k* of the mobile campaign that passes its site (`I_k` indoor, `O_k` outdoor). The mapping is in `src/octopus_fixed/names.py`. Intermediate tables use lab ids, and everything under `output/release/` uses published names.

| Published | Lab id | Site | Released |
|---|---|---|---|
| I_1 | I_2 | Praia de Ramos | no: no valid clock, no GPS, no daily cycle |
| O_1 | O_1 | Praia de Ramos | no: GPS fix on < 1 % of rows, damped daily cycle |
| I_2 | I_1 | Casa das Mulheres | yes |
| O_2 | O_4 | Casa das Mulheres | yes |
| I_3 | I_4 | Areninha | yes |
| O_3 | O_3 | Areninha | yes |
| I_4 | I_3 | Capanema | yes |
| O_4 | O_2 | Capanema | yes |

All eight folders are read even though only six units are released. The other two are needed to detect files copied into the wrong folder.

## Pipeline

`python -m octopus_fixed <step>` runs one step. `all` runs them all in this order. Each step reads the outputs of the previous one from `--out` (default `./output`).

1. **`ingest`** (S1) reads every hourly file and keeps each row's provenance (`file_uid`, `line_in_file`). It dates rows logged without a time from their position in the file stream. Writes `raw_lab/S1_*`.
2. **`attribute`** (S2) handles the campaign window, clock jumps, duplicates and cross-folder copies, misfiled files (decided by GPS majority), GPS excursions, salvage of removed blocks, and rebuilding of frozen clocks. Every row gets a `status` (`keep`, `reassigned`, `drop`) and a reason code. Writes `raw_lab/S2_*`.
3. **`kestrel`** runs the end-of-campaign check of temperature and humidity against a Kestrel 5400. It only selects which records are released and does not correct them. Writes `calib_kestrel_stats.csv`.
4. **`warm-bias`** (S3) finds the days when an outdoor box heated itself (fan stopped). Writes `raw_lab/S3_warm_bias_days.csv`. It is an internal check behind the temperature and humidity selection and the figure. It is not a column of the released files.
5. **`sites`** computes the static coordinates of each unit and site. Writes `fixed_sensor_locations.csv`.
6. **`availability`** counts the complete days per unit and variable. Writes `release/metadata/`.
7. **`release`** writes one gzipped CSV per released unit, `fixed_sites.csv` and `manifest.csv` to `release/`. With `--all-trh` it writes an internal variant to `release_all_trh/` instead, with the raw temperature and humidity on every row (no selection), for checks; it is not part of the published dataset.
8. **`figures`** draws the two figures justifying the released temperature and humidity (data descriptor): the June check for temperature and humidity, and the night-time test of the three outdoor units.

`release` and `availability` need only `attribute` and `sites`.

The full run takes about 4 minutes on a laptop, with a peak memory of about 3.5 GB in `attribute`.

## Method

**S1, ingest.** Raw timestamps are UTC. Local time is UTC−3, with no daylight saving time during the campaign. Rows without a time (`N/A`, `NO-TIME`) are dated from the file stream at the measured logger step of 5.017 s (98.3 % of steps are 5 s, the rest 6 s).

**S2, attribution.**
1. *Window and clock jumps.* Rows outside 1 Dec 2025 – 30 Apr 2026 (local time) are dropped. An impossible date between two valid rows is re-dated if the gap equals the number of rows × 5.017 s. Otherwise those rows are set aside.
2. *Duplicates.* Identical rows are kept once. When a file is copied into two folders, the copy whose GPS matches its folder's site is kept. If the GPS cannot tell (including the indoor and outdoor folders of the same site), both copies are removed.
3. *Misfiled files.* Each site has a radius: 30, 50, 100 and 120 m for routes 2, 3, 4 and 1, and the sites are at least 800 m apart. A file belongs to another site if more than half of its GPS points fall within that site's radius. It is moved only if exactly one unit of that site has no data at that time. Otherwise it is removed.
4. *GPS.* Short excursions (≤ 30 min) are kept. A GPS frozen on old fixes keeps its rows, with `gps_doubtful = 1` in the intermediate tables.
5. *Salvage.* A removed block is given back to its unit only if all three conditions hold: it overlaps that unit's own data by at most 1 %, it joins that data without a temperature jump (≤ 1 °C), and it follows another unit (r ≥ 0.7 on 10-min means).
6. *Frozen clocks.* Runs of a repeated time are re-spread by line number at 5.017 s if the gap they fill matches (ratio 0.95–1.10, or within 60 s). Runs longer than 1 h must also follow a neighbouring unit (r ≥ 0.8).

**Temperature and humidity: selection, no calibration.** A Kestrel 5400 was co-located with the units on 25–28 June 2026. Published I_2, I_3 and O_3 tracked it (r ≥ 0.95, SD of the difference ≤ 0.5 °C, 10-min means). O_2, O_4 and I_4 read 7–8 °C too warm. By June the boxes were dirty and degraded, so offsets measured then would not describe the campaign and none is applied. The check only decides what is released: a unit that still tracks the reference after five months was very likely sound during them, if its hardware did not change. I_2 was never repaired, so it is released for the whole campaign. O_3's fan was repaired and I_3's board replaced on 19 March 2026, so both are released from 20 March. The setting is `TRH_RELEASE` in `src/octopus_fixed/release.py`.

**S3, warm_bias (internal check).** When the fan of an outdoor box stops, the electronics heat it, by about +5 °C at night and up to +11 °C at midday. This is not a constant offset, so it cannot be corrected. Every night (01:00–04:59 local, ≥ 2 h of common 10-min means), the raw temperature of the outdoor unit is compared with that of the indoor unit at the same site. A night more than +2 °C warmer is a warm night, and an episode ends only after 3 normal nights. A day without a measured night takes the state of the neighbouring nights if both agree, or of a dated field-notebook event (O_3 fan repaired, 19 March 2026). Otherwise the day is `unknown`. The check shows O_3 self-heating until its fan repair and never after it, which supports releasing its temperature and humidity only from 20 March. Since no released period contains a warm_bias day, the flag is not published.

### Parameters

| Parameter | Value | Where (`src/octopus_fixed/`) |
|---|---|---|
| Campaign window (local) | 2025-12-01 → 2026-05-01 (excluded) | `pipeline.WINDOW_LOCAL` |
| Logger step | 5.017 s | `pipeline.CADENCE_S` |
| Site radii | route 2: 30, route 3: 50, route 4: 100, route 1: 120 m | `pipeline.HOUSE_RADIUS_M` |
| Majority share for a misfiled file | 0.5 | `pipeline.FILE_SHARE_MIN` |
| GPS excursion | ≤ 30 min, gaps ≤ 5 min | `pipeline.EXC_MAX`, `EXC_GAP` |
| Salvage | overlap ≤ 1 %, edge jump ≤ 1 °C, r ≥ 0.7 | `pipeline.SALVAGE_*`, `EDGE_DT_MAX` |
| Kestrel check | r ≥ 0.95, SD ≤ 0.5 °C, 25–28 June 2026 | `kestrel.R_MIN`, `SD_MAX`, `STATS_WIN` |
| T/RH released | I_2 all; I_3, O_3 from 2026-03-20 | `release.TRH_RELEASE` |
| warm_bias | nights 01–05 h, ≥ 12 bins, > +2 °C, ends after 3 normal nights | `pipeline.WB_*` |
| Complete day | ≥ 23 of 24 h, an hour having ≥ 50 % of its rows | `availability.MIN_HOURS` |

### Reason codes

These are the codes in the intermediate table `raw_lab/S2_decisions.parquet`. They are stored in French.

| Code | Status | Meaning |
|---|---|---|
| *(empty)* | keep | nothing to report |
| `gps_excursion` | keep | short GPS excursion off the site |
| `gps_douteux_autre` | keep | GPS frozen or off site, values consistent |
| `horloge_reconstruite` | keep | frozen clock, time rebuilt |
| `heure_interpolee` | keep | row without time, dated between two timed rows |
| `heure_par_visites` | keep | dated from the field visits (lab I_2 only, not released) |
| `saut_horloge_corrige` | keep | clock jump corrected |
| `reattribue_<a>_vers_<b>` | reassigned | file in folder *a* recorded at *b*'s site, given to *b* |
| `apres_releve` | drop | row dated after the card was downloaded |
| `doublon_meme_dossier` | drop | duplicate in the same folder |
| `copie_dans_mauvais_dossier` | drop | copy of another unit's file |
| `copie_ambigue` | drop | copy in two folders, and the GPS cannot tell which is right |
| `hors_site_autre` | drop | off site, not at any site |
| `horloge_figee` | drop | frozen clock that could not be rebuilt |
| `autre_site_non_resolu` | drop | at another site, but the receiving unit is ambiguous |
| `fichiers_superposes` | drop | two files of one unit interleaved in time, so the one off its site is removed |

Manual decisions on blocks, if any, go in `src/octopus_fixed/config/attribution_overrides.csv`. That file is empty in the released version.

## Released files

```
output/release/
  data/fixed/<unit>_20251201-20260430.csv.gz   one per released unit, 5-s rows
  metadata/fixed_sites.csv                     static coordinates of the units
  metadata/sensor_daily_availability.csv       all 8 units: data yes/no per local day
  metadata/usable_days_by_day.csv              released units: state of PM and T/RH per local day
  manifest.csv                                 rows, time range, T/RH rows and SHA-256 of each data file
```

The gzip files are written without a timestamp in their header, so the same inputs always give byte-identical files.

| Column of `data/fixed/*.csv.gz` | Unit | Description |
|---|---|---|
| `timestamp` | local time | `YYYY-MM-DD HH:MM:SS`, UTC−3, cleaned |
| `latitude`, `longitude` | degrees | static position of the unit's site, the same in every row |
| `temperature` | °C | raw value, not calibrated. Empty except for I_2 (whole campaign) and I_3 and O_3 (from 2026-03-20) |
| `humidity` | % RH | same rule as `temperature` |
| `pm2.5_raw` | µg/m³ | raw value, calibrated downstream |

In `usable_days_by_day.csv`, `pm` is `no_data` or `usable`, and `t_rh` is `no_data`, `released` or `not_released`.

Timestamps rebuilt by the cleaning (frozen clocks, rows without time, clock jumps) are not marked in the released files. They are listed in the intermediate table `raw_lab/S2_attributed_*.parquet` (`t_reconstructed`).

## Setup and tests

Python ≥ 3.10. Dependencies are pinned exactly, because reproducing the released files byte for byte depends on the behaviour of these versions.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m pytest
```

No test needs the raw data.

## Re-running the pipeline (requires the raw files)

The inputs are laid out as follows:

```
<raw>/                          hourly files as copied from the SD cards
  I_1/ … O_4/                   one folder per lab id
    <download date dd-mm-yyyy>/[inside|outside]/LOGn.CSV or YYMMDDHH.CSV
<calibration>/                  lab co-location, June 2026 (kestrel and figures only)
  RefTemp/*.csv                 Kestrel 5400 export, local time
  I1/ I3/ I4/ O2/ O3/ O4/       Octopus files of the same period, UTC
```

Run the pipeline with:

```bash
octopus-fixed --raw <raw> --calibration <calibration> --out output all
# or one step at a time, e.g. splitting ingest by unit:
octopus-fixed --raw <raw> --out output ingest --sensors I_1 I_2
```

The paths can also be set with `OCTOPUS_RAW_DIR`, `OCTOPUS_CALIBRATION_DIR` and `OCTOPUS_OUT_DIR`.

## Adapting it to your own data

The code was written for this campaign, so reusing it means editing a handful of campaign-specific settings:

| What | Where (`src/octopus_fixed/`) |
|---|---|
| Unit list, lab ids → published names, sites | `names.py` |
| File reader (column names, `N/A` / `NO-TIME` markers, file-name patterns) | `pipeline.py`, S1 section |
| Campaign window and logger step | `pipeline.WINDOW_LOCAL`, `CADENCE_S` |
| Site radii and positions | `pipeline.HOUSE_RADIUS_M`, `sites.py` |
| Outdoor/indoor pairs and dated field events for warm_bias | `pipeline.WB_PAIRS`, `WB_EVENTS` |
| Reference-instrument check | `kestrel.py` |
| Which T/RH records are released | `release.TRH_RELEASE` |

The time repairs (dating untimed rows, clock jumps, frozen clocks) and the GPS-majority attribution of misfiled files do not depend on the sensors. They are the parts most likely to carry over to other loggers without a real-time clock.

## License and citation

The code is released under the [MIT License](LICENSE). To cite it, use the metadata in [`CITATION.cff`](CITATION.cff) (GitHub's "Cite this repository" button reads it), and cite the dataset with its DOI above.
