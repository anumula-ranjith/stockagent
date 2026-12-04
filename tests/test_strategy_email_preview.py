from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from stock_agents.api import strategies


def test_selected_email_preview_matches_delivery_without_sending(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(strategies, "connect", lambda: db)
    monkeypatch.setattr(strategies, "owned", lambda *_: {"name": "Crossovers", "email_recipient": None})
    send = MagicMock()
    monkeypatch.setattr(strategies, "deliver_message", send)
    day = date(2026, 12, 1)
    rows = [{"ticker": ticker, "signal": "buy", "ema_crossover_date": "2026-11-30",
             "macd_crossover_date": "2026-11-27"} for ticker in ("GAIL", "OTHER")]
    db.__enter__.return_value.execute.return_value.all.return_value = [(day, rows)]
    params = dict(revision="abc", rows=[dict(asof=day, ticker="GAIL")])
    owner = SimpleNamespace(email_verified=True, email="reader@example.org")
    strategy_id = uuid4()
    preview = strategies.act_on_results(strategy_id, strategies.ResultAction(action="preview", **params), owner)
    send.assert_not_called()
    assert all(value in preview["html"] for value in ("GAIL", "2026-11-27", "2026-11-30"))
    assert "OTHER" not in preview["html"]
    strategies.act_on_results(strategy_id, strategies.ResultAction(action="email", **params), owner)
    message = send.call_args.args[0]
    assert preview == {"subject": message["Subject"], "html": message.get_body(("html",)).get_content()}
