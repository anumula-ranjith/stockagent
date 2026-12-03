import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError
from stock_agents.api.screener import Screen, History, evaluate
from stock_agents.factors.screen_technical import rma


def history(n=250):
    close = pd.DataFrame(
        {"UP": np.arange(1, n + 1, dtype=float), "FLAT": np.repeat(50.0, n)},
        index=pd.bdate_range("2025-01-01", periods=n),
    )
    return History(
        close.columns, close, close + 2, close - 0.5, close * 2, open=close, volume=close * 0 + 100
    )


def test_wilder_seed_and_values():
    s = pd.DataFrame({"x": [np.nan, 1.0, 2.0, 3.0, 6.0]})
    assert np.isnan(rma(s, 3).x.iloc[2])
    assert rma(s, 3).x.iloc[3] == 2
    assert rma(s, 3).x.iloc[4] == pytest.approx(10 / 3)
    rows = {r["ticker"]: r["technical"] for r in evaluate(history(), Screen())["rows"]}
    assert rows["UP"]["rsi"] == 100
    assert rows["FLAT"]["rsi"] == 50
    assert rows["UP"]["adx"] == 100
    assert rows["UP"]["sma"] == 481  # Mean 231..250, expressed in latest raw-price units.
    assert rows["UP"]["atr"] == 6  # True range includes the gap from the previous close.
    assert rows["UP"]["volume_ratio"] == 1
    assert rows["UP"]["obv"] == 24900
    assert rows["UP"]["bb_lower"] < rows["UP"]["bb_middle"] < rows["UP"]["bb_upper"]
    assert rows["FLAT"]["bb_pct"] is None


def test_insufficient_history_and_missing_volume_never_pass():
    h = history(10)
    rows = evaluate(h, Screen())["rows"]
    assert all(r["technical"]["rsi"] is None and r["technical"]["sma_200"] is None for r in rows)
    assert not evaluate(h, Screen(technical_rules=[{"metric": "rsi", "value": 0}]))["rows"]
    h = history()
    h.volume.iloc[-2] = np.nan
    rows = evaluate(h, Screen())["rows"]
    assert all(
        r["technical"]["obv"] is None and r["technical"]["volume_ratio"] is None for r in rows
    )


def test_conditions_combine_and_catalog_is_complete():
    h = history()
    q = Screen(
        technical_rules=[{"metric": "rsi", "value": 70}, {"metric": "volume_ratio", "value": 2}]
    )
    assert not evaluate(h, q)["rows"]
    q.technical_mode = "any"
    result = evaluate(h, q)
    assert [r["ticker"] for r in result["rows"]] == ["UP"]
    assert len(result["technical_catalog"]) == 25
    assert {i["key"] for i in result["technical_catalog"]} == set(result["rows"][0]["technical"])
    with pytest.raises(ValidationError):
        Screen(technical_rules=[{"metric": "imaginary", "value": 1}])
    with pytest.raises(ValidationError):
        Screen(bb_std=float("nan"))
    with pytest.raises(ValidationError):
        Screen(rsi_period=1)
    with pytest.raises(ValidationError):
        Screen(technical_rules=[{"metric": "rsi", "value": 1}] * 13)


def test_custom_periods_change_values_and_price_unit_filters():
    h = history()
    a = evaluate(h, Screen(sma_period=10))["rows"][0]["technical"]
    b = evaluate(h, Screen(sma_period=20))["rows"][0]["technical"]
    assert a["sma"] != b["sma"]
    result = evaluate(h, Screen(sma_period=10, technical_rules=[{"metric": "sma", "value": 490}]))
    assert [r["ticker"] for r in result["rows"]] == ["UP"]


def test_obv_does_not_skip_an_unknown_price_direction():
    h=history()
    h.close.iloc[-4]=np.nan
    assert all(r['technical']['obv'] is None for r in evaluate(h,Screen())['rows'])
