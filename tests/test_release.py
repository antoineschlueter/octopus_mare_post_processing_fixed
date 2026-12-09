import numpy as np
import pandas as pd
from octopus_fixed import pipeline as fc, release


def _utc(*local):
    return pd.Series(pd.to_datetime(list(local)).tz_localize(fc.LOCAL_TZ).tz_convert("UTC"))


def test_trh_mask_whole_campaign_and_start_date():
    t = _utc("2026-03-19 23:59", "2026-03-20 00:00", "2026-03-21 12:00")
    ok = np.array(["ok"] * 3, dtype=object)
    assert release.trh_mask("I_1", t, ok).tolist() == [True, True, True]      # published I_2: whole campaign
    assert release.trh_mask("O_3", t, ok).tolist() == [False, True, True]     # from 20 March, local time
    assert release.trh_mask("O_4", t, ok).tolist() == [False, False, False]   # published O_2: never


def test_trh_mask_empties_warm_bias_days():
    t = _utc("2026-04-01 12:00", "2026-04-02 12:00")
    wb = np.array(["warm_bias", "ok"], dtype=object)
    assert release.trh_mask("O_3", t, wb).tolist() == [False, True]


def _fake_unit(out, lab):
    t = pd.date_range("2026-03-25", periods=200, freq="5s", tz="UTC")
    pd.DataFrame({"t_utc": t, "temp_c": np.linspace(25, 27, len(t)), "rh_pct": 70.0, "pm25": 0.5,
                  "t_reconstructed": False, "gps_doubtful": False}).to_parquet(fc.OUT / f"S2_attributed_{lab}.parquet")
    pd.DataFrame({"sensor": ["O_3"], "house_lat": [-22.858576], "house_lon": [-43.240852]}).to_csv(
        out / "fixed_sensor_locations.csv", index=False)


def test_release_file_is_byte_identical_on_rerun(out):
    _fake_unit(out, "O_3")
    dest = out / "rel"; dest.mkdir()
    h1 = release.release_unit("O_3", dest)["sha256"]
    h2 = release.release_unit("O_3", dest)["sha256"]
    assert h1 == h2
    d = pd.read_csv(dest / "O_3_20251201-20260430.csv.gz")
    assert list(d.columns) == ["timestamp", "latitude", "longitude", "temperature", "humidity",
                               "pm2.5_raw", "time_inferred", "warm_bias"]
    assert d.temperature.notna().all()          # O_3 after 20 March, no warm_bias file → not_tested/unknown
