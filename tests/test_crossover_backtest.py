import pandas as pd
import pytest

from stock_agents.api.screener import History
from stock_agents.engine.crossover_backtest import ledger, replay
from stock_agents.engine.strategies import StrategyConfig, evaluate_strategy, through


def test_one_share_and_reentry():
    dates = pd.date_range("2026-01-01", periods=6)
    prices = pd.DataFrame({"A": [100, 102, 105, 98, 97, None]}, index=dates)
    buy = prices.isin([100, 102, 98])
    sell = prices.isin([105])
    result = ledger(prices, buy, sell)
    assert len(result["closed"]) == len(result["positions"]) == 1
    assert result["closed"][0]["days"] == 2
    assert result["realized"] == 5
    assert result["closed"][0]["reason"] == "Sell signal"
    assert result["positions"][0]["date"] == dates[4].date()
    assert result["unrealized"] == -1
    assert result["curve"][-1]["pnl"] == 4
    assert not ledger(prices, buy & False, sell)["closed"]


@pytest.mark.parametrize("opening,high,low,fill,reason", [
    (100, 105, 96, 96, "Stop-loss"),
    (100, 112, 99, 112, "Target"),
    (100, 114, 95, 96, "Stop-loss"),
    (90, 114, 88, 90, "Stop-loss (gap)"),
    (115, 116, 90, 112, "Target"),
])
def test_intraday_exits_before_sell_signal(opening, high, low, fill, reason):
    def frame(a, b):
        return pd.DataFrame({"A": [a, b]}, index=pd.date_range("2026-01-01", periods=2))
    result = ledger(frame(100, 101), frame(True, False), frame(False, True),
                    opening=frame(100, opening), highs=frame(150, high), lows=frame(50, low))
    assert not result["positions"]
    trade = result["closed"][0]
    assert (trade["days"], trade["price"], trade["reason"]) == (1, fill, reason)
    assert result["curve"][-1]["pnl"] == result["realized"] == fill - 100


def test_no_same_day_reentry_and_new_levels():
    prices = pd.DataFrame({"A": [100, 115, 125]}, index=pd.date_range("2026-01-01", periods=3))
    result = ledger(prices, prices.gt(0), prices.lt(0))
    assert result["closed"][0]["price"] == 112
    position = result["positions"][0]
    assert (position["cost"], position["stop"], position["target"]) == (125, 120, 140)


@pytest.mark.parametrize("stop,target", [(0, 12), (100, 12), (4, -2), (4, float("nan"))])
def test_invalid_exit_percentages(stop, target):
    with pytest.raises(ValueError, match="Enter a"):
        ledger(None, None, None, stop_pct=stop, target_pct=target)


def test_custom_levels_and_comparison():
    values = [100] * 45 + [110, 116, 100]
    prices = pd.DataFrame({"A": values}, index=pd.bdate_range("2026-01-01", periods=len(values)))
    h = History(prices.columns, prices, prices, prices, prices)
    configs = [StrategyConfig(direction=d, signal_mode="both_with_today", macd_lookback=3)
               for d in ("buy", "sell")]
    result = replay(h, *configs, stop_pct=2.5, target_pct=5.25, compare=(3, 9))
    other = replay(h, *configs, stop_pct=3, target_pct=9)
    assert result["closed"][0]["stop"] == 107.25
    assert result["closed"][0]["price"] == 115.775
    assert result["closed"][0]["reason"] == "Target"
    assert result["comparison"]["curve"] == other["curve"]
    assert result["comparison"]["realized"] == -3.3
    assert result["comparison"]["closed"] == len(other["closed"])
    assert "comparison" not in replay(h, *configs)


def test_range_and_scanner_parity():
    values = [100] * 45 + [110, 111, 75, 80, 130]
    prices = pd.DataFrame({"A": values}, index=pd.bdate_range("2026-01-01", periods=len(values)))
    h = History(prices.columns, prices, prices, prices, prices)
    buy, sell = [StrategyConfig(direction=d, signal_mode="both_with_today", macd_lookback=3)
                 for d in ("buy", "sell")]
    days = prices.index[-5:].date
    for config, expected in [(buy, [days[0], days[4]]), (sell, [days[2]])]:
        assert [d for d in days if evaluate_strategy(through(h, d), config)["rows"]] == expected
    report = replay(h, buy, sell)
    assert report["closed"][0]["date"] == days[2]
    assert report["closed"][0]["price"] == 105.6
    adjusted = History(prices.columns, prices / 2, prices / 2, prices / 2, prices, open=prices / 2)
    assert replay(adjusted, buy, sell)["closed"][0]["price"] == 75
    assert report["positions"][0]["entry"] == days[4]
    assert replay(h, buy, sell, end=days[1])["unrealized"] == 1
    assert not replay(h, buy, sell, start=days[1])["closed"]
    with pytest.raises(ValueError, match="No trading sessions"):
        replay(h, buy, sell, start=days[3], end=days[0])
