from datetime import date, timedelta

from stock_agents.api.us_agent_history import score_history


def test_scores_use_only_data_available_by_each_close():
    day = date(2026, 1, 20)
    candles = [{"date": (day - timedelta(days=i)).isoformat(), "adj_close": 10}
               for i in range(275, -1, -1)]
    earnings = {str(i): {"reportDate": (day - timedelta(days=i)).isoformat(),
                         "epsActual": 2, "epsEstimate": 1} for i in (1, 30, 60, 90)}
    news = [{"date": day.isoformat(), "count": 5, "normalized": -0.5}]
    history = score_history(candles, news, earnings)
    final = {p["agent"]: p["score"] for p in history[-4:]}
    assert final == {"technical": 50, "momentum": 50, "sentiment": 25, "fundamental": 100}
    assert all(p["score"] is None for p in history[-8:-4] if p["agent"] in ("sentiment", "fundamental"))
    assert len(history) == 90 * 4
