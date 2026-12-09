import pandas as pd
from octopus_fixed import pipeline as fc


def _write(lab, nights_dT):
    """10-min temperatures for consecutive nights: indoor 28 °C, outdoor = indoor + dT."""
    rows = []
    for k, dT in enumerate(nights_dT):
        day = pd.Timestamp("2026-01-05") + pd.Timedelta(days=k)
        t = pd.date_range(day + pd.Timedelta("1h"), day + pd.Timedelta("4h50min"), freq="10min")
        rows.append(pd.DataFrame({"t": t, "dT": dT}))
    df = pd.concat(rows)
    t_utc = df.t.dt.tz_localize(fc.LOCAL_TZ).dt.tz_convert("UTC")
    pd.DataFrame({"t_utc": t_utc, "temp_c": 28.0}).to_parquet(fc.OUT / f"S2_attributed_{fc.WB_PAIRS[lab]}.parquet")
    pd.DataFrame({"t_utc": t_utc, "temp_c": 28.0 + df.dT.to_numpy()}).to_parquet(fc.OUT / f"S2_attributed_{lab}.parquet")


def test_episode_rule(out):
    #       normal ×3      warm ×2   1 normal  warm   normal ×3
    dT = [-3, -3, -3, 5, 5, -3, 5, -3, -3, -3]
    _write("O_3", dT)
    s = fc.warm_bias_days("O_3").state.tolist()
    assert s[:3] == ["ok"] * 3
    assert s[3:7] == ["warm_bias"] * 4          # the isolated normal night stays inside the episode
    assert s[7:] == ["ok"] * 3                  # three normal nights end it


def test_threshold_is_strictly_above_two_degrees(out):
    _write("O_3", [2.0, 2.1])
    nights = fc.warm_bias_days("O_3").night_state.tolist()
    assert nights == ["ok", "warm_bias"]
