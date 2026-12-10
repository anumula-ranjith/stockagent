from contextlib import contextmanager
from datetime import date, datetime
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

from stock_agents.api.auth import get_current_user
from stock_agents.api.schemas import UserOut
from stock_agents.api.screener import History, Screen
from stock_agents.engine.daily_picks import IST
from stock_agents.engine.strategies import StrategyConfig, crossovers, evaluate_strategy, through


def prices(length=47):
    values = [100.0] * 40 + [95, 90, 85, 84, 84, 85, 86, 89, 94, 99]
    close = pd.DataFrame(
        {"CROSS": values[:length], "OLD": np.arange(length) + 100.0, "MISSING": np.nan},
        index=pd.bdate_range("2026-01-01", periods=length),
    )
    return History(
        close.columns,
        close,
        close * 1.02,
        close * 0.98,
        close,
        industries={"CROSS": "Banks", "OLD": "IT"},
        open=close,
        volume=close * 1000,
    )


def rules(**patch):
    return StrategyConfig(
        screen=Screen(ema_fast=2, ema_slow=3, macd_fast=2, macd_slow=5, macd_signal=2), **patch
    )


def test_crossovers_require_observed_transition_and_count_trading_sessions():
    diff = pd.DataFrame(
        {"CROSS": [-1.0, 0, 2, 3], "OLD": [1.0, 2, 3, 4], "GAP": [-1, np.nan, 2, 3]},
        index=pd.to_datetime(["2026-04-01", "2026-04-02", "2026-04-06", "2026-04-07"]),
    )
    assert crossovers(diff, 2) == {"CROSS": ["2026-04-06"], "OLD": [], "GAP": []}
    assert crossovers(diff, 1)["CROSS"] == []


def test_crossover_buy_histogram_is_an_additional_filter():
    original = rules(signal_mode="both_with_today")
    before = evaluate_strategy(prices(), original)
    assert [row["ticker"] for row in before["rows"]] == ["CROSS"]
    filtered = evaluate_strategy(prices(), rules(signal_mode="both_with_today", min_histogram_pct=0.10))
    assert filtered["rows"][0]["histogram_pct"] >= 0.10
    assert not evaluate_strategy(prices(), rules(signal_mode="both_with_today", min_histogram_pct=20))["rows"]
    assert evaluate_strategy(prices(), original) == before


def test_extreme_buy_combines_different_days_and_windows_expire():
    result = evaluate_strategy(prices(), rules())
    assert [r["ticker"] for r in result["rows"]] == ["CROSS"]
    row = result["rows"][0]
    assert row["signal"] == "extreme_buy"
    assert row["ema_crossover_date"] == "2026-03-06"
    assert row["macd_crossover_date"] == "2026-03-04"
    assert row["ema_buy"] and row["macd_buy"]
    # Monday expires the MACD cross for Extreme Buy but retains its four-session Buy.
    row = evaluate_strategy(prices(48), rules())["rows"][0]
    assert row["signal"] == "buy" and row["ema_buy"] and row["macd_buy"]
    row = evaluate_strategy(prices(49), rules())["rows"][0]
    assert row["ema_buy"] and not row["macd_buy"]
    assert evaluate_strategy(prices(50), rules())["rows"] == []
    assert evaluate_strategy(prices(50), rules(ema_lookback=4))["rows"][0]["signal"] == "buy"


def test_screener_filters_and_custom_periods_apply_to_signals():
    config = rules()
    assert (
        evaluate_strategy(
            prices(),
            config.model_copy(
                update={"screen": config.screen.model_copy(update={"industry": "IT"})}
            ),
        )["rows"]
        == []
    )
    restrictive = StrategyConfig(
        screen={
            **config.screen.model_dump(),
            "technical_rules": [{"metric": "rsi", "operator": "at_least", "value": 101}],
        }
    )
    assert evaluate_strategy(prices(), restrictive)["rows"] == []
    slower = StrategyConfig(screen={**config.screen.model_dump(), "ema_slow": 4})
    row = evaluate_strategy(prices(), slower)["rows"][0]
    assert not row["ema_buy"] and row["macd_buy"] and row["signal"] == "buy"


def test_reversal_option_missing_latest_prices_and_historical_cutoff():
    # EMA crossed on the earlier session, but is bearish again at the new close.
    h = prices(48)
    h.close.iloc[-1, 0] = h.raw.iloc[-1, 0] = 60
    assert evaluate_strategy(h, rules())["rows"] == []
    assert evaluate_strategy(h, rules(require_above=False))["rows"][0]["signal"] == "buy"
    h.raw.iloc[-1, 0] = np.nan
    assert evaluate_strategy(h, rules(require_above=False))["rows"] == []
    before = through(prices(50), date(2026, 3, 6))
    assert evaluate_strategy(before, rules())["rows"][0]["signal"] == "extreme_buy"
    assert before.close.index[-1].date() == date(2026, 3, 6)
    assert before.volume.index.equals(before.close.index)


@pytest.mark.parametrize(
    "patch",
    [
        {"ema_lookback": 0},
        {"macd_lookback": 21},
        {"combined_lookback": -1},
        {"screen": {"ema_fast": 21}},
    ],
)
def test_invalid_config(patch):
    with pytest.raises(ValidationError):
        StrategyConfig(**patch)


@pytest.fixture
def strategy_client(auth_database, monkeypatch):
    from stock_agents.api import strategies
    from stock_agents.engine import strategies as engine
    from stock_agents.storage.warehouse import Warehouse

    users = [str(uuid4()), str(uuid4())]
    portfolio = str(uuid4())
    with auth_database.begin() as conn:
        for user in users:
            conn.execute(
                text("INSERT INTO users(id,email) VALUES (:id,:email)"),
                {"id": user, "email": user + "@example.com"},
            )
        conn.execute(
            text("INSERT INTO portfolio_accounts(id,user_id,name) VALUES (:id,:user,'Signals')"),
            {"id": portfolio, "user": users[0]},
        )

    @contextmanager
    def connect(**_kwargs):
        with auth_database.begin() as conn:
            yield Warehouse(conn)

    user = UserOut(
        id=users[0], email=users[0] + "@example.com", is_admin=False, email_verified=True
    )
    app = FastAPI()
    app.include_router(strategies.router)
    app.dependency_overrides[get_current_user] = lambda: user
    monkeypatch.setattr(strategies, "connect", connect)
    monkeypatch.setattr(engine, "connect", connect)
    monkeypatch.setattr(strategies, "cached_history", prices)
    monkeypatch.setattr(engine, "load_history", prices)
    sent = []
    monkeypatch.setattr(engine, "deliver_message", sent.append)
    with TestClient(app) as client:
        yield client, users, portfolio, sent


def test_saved_scans_are_private_versioned_idempotent_and_link_candidates(strategy_client):
    client, users, portfolio, sent = strategy_client
    body = {
        "name": "Fresh crosses",
        "config": rules().model_dump(),
        "portfolio_id": portfolio,
        "portfolio_signal": "extreme_buy",
        "email_enabled": True,
    }
    response = client.post("/strategies", json=body)
    assert response.status_code == 200, response.text
    strategy = response.json()
    sid = strategy["id"]
    first = client.post(f"/strategies/{sid}/run").json()
    second = client.post(f"/strategies/{sid}/run").json()
    assert first == second
    assert first["result"]["rows"][0]["signal"] == "extreme_buy"
    history = client.get(f"/strategies/{sid}/history").json()
    assert len(history) == 4
    candidates = client.get(f"/strategies/portfolio/{portfolio}").json()
    assert len(candidates) == 1 and candidates[0]["current"]
    assert not sent  # Save and manual run do not send email.
    assert client.post(f"/strategies/{sid}/email").json()["status"] == "sent"
    assert client.post(f"/strategies/{sid}/email").json()["status"] == "already_sent"
    assert len(sent) == 1
    body["config"]["combined_lookback"] = 1
    assert client.put(f"/strategies/{sid}", json=body).status_code == 200
    assert not client.get(f"/strategies/portfolio/{portfolio}").json()[0]["current"]
    changed = client.post(f"/strategies/{sid}/run").json()
    assert changed["result"]["rows"][0]["signal"] == "buy"
    assert len(client.get(f"/strategies/{sid}/history").json()) == 8
    assert (
        client.get(
            f"/strategies/{sid}/history?asof={first['asof']}&revision={strategy['revision']}"
        ).json()["result"]
        == first["result"]
    )
    assert client.get(f"/strategies/{uuid4()}/history").status_code == 404
    assert (
        client.post("/strategies", json={**body, "portfolio_id": str(uuid4())}).status_code == 404
    )
    client.app.dependency_overrides[get_current_user] = lambda: UserOut(
        id=users[1], email=users[1] + "@example.com", is_admin=False, email_verified=True
    )
    assert client.get("/strategies").json()["strategies"] == []
    assert client.get(f"/strategies/{sid}/history").status_code == 404
    assert client.post(f"/strategies/{sid}/run").status_code == 404
    assert client.post(f"/strategies/{sid}/email").status_code == 404
    assert client.put(f"/strategies/{sid}", json=body).status_code == 404
    assert client.get(f"/strategies/portfolio/{portfolio}").status_code == 404


def test_worker_schedule_retry_and_completed_session(strategy_client, monkeypatch):
    from stock_agents.common.mail import MailDeliveryError
    from stock_agents.engine import strategies as engine

    client, _, _, sent = strategy_client
    body = {
        "name": "Daily",
        "config": rules().model_dump(),
        "email_enabled": True,
        "email_recipient": "daily@example.com",
        "run_hour": 19,
        "run_minute": 0,
    }
    sid = client.post("/strategies", json=body).json()["id"]
    assert engine.capture_due(datetime(2026, 3, 6, 18, 59, tzinfo=IST))["checked"] == 0
    assert not client.get(f"/strategies/{sid}/history").json()

    def fail(_message):
        raise MailDeliveryError("Offline sender")

    monkeypatch.setattr(engine, "deliver_message", fail)
    assert engine.capture_due(datetime(2026, 3, 6, 19, 1, tzinfo=IST))["checked"] == 1
    assert client.get(f"/strategies/{sid}/history").json()[0]["email_error"] == "Offline sender"
    monkeypatch.setattr(engine, "deliver_message", sent.append)
    engine.capture_due(datetime(2026, 3, 6, 19, 16, tzinfo=IST))
    engine.capture_due(datetime(2026, 3, 6, 19, 31, tzinfo=IST))
    assert len(sent) == 1
    assert str(sent[0]["To"]) == "daily@example.com"
    engine.capture_due(datetime(2026, 3, 7, 19, 1, tzinfo=IST))
    assert len(sent) == 1  # Weekend never redelivers Friday's results.


def test_manual_capture_excludes_intraday_and_reuses_saved_history(strategy_client):
    from stock_agents.engine import strategies as engine

    client, _, _, _ = strategy_client
    sid = client.post(
        "/strategies", json={"name": "Completed only", "config": rules().model_dump()}
    ).json()["id"]
    with engine.connect() as conn:
        strategy = conn.execute("SELECT * FROM strategies WHERE id=?", [sid]).mappings().one()
        before = engine.capture(
            conn, strategy, prices(), now=datetime(2026, 3, 6, 15, 29, tzinfo=IST)
        )
        assert before["asof"] == date(2026, 3, 5)
        after = engine.capture(
            conn, strategy, prices(), now=datetime(2026, 3, 6, 15, 30, tzinfo=IST)
        )
        assert after["asof"] == date(2026, 3, 6)
        saved = conn.execute(
            "SELECT result FROM strategy_batches WHERE strategy_id=? AND asof=?",
            [sid, before["asof"]],
        ).scalar()
        assert saved == before["result"]
    assert len(client.get(f"/strategies/{sid}/history").json()) == 5


def test_recipient_override_validation_and_per_recipient_deduplication(strategy_client):
    client, users, _, sent = strategy_client
    body = {
        "name": "Destinations",
        "config": rules().model_dump(),
        "email_recipient": "Saved@Example.com",
    }
    saved = client.post("/strategies", json=body).json()
    sid = saved["id"]
    assert saved["email_recipient"] == "saved@example.com"
    assert client.post(f"/strategies/{sid}/run").status_code == 200
    assert client.post(f"/strategies/{sid}/email").json() == {
        "status": "sent",
        "recipient": "saved@example.com",
    }
    assert (
        client.post(f"/strategies/{sid}/email", json={"recipient": "other@example.com"}).json()[
            "status"
        ]
        == "sent"
    )
    assert (
        client.post(f"/strategies/{sid}/email", json={"recipient": "OTHER@example.com"}).json()[
            "status"
        ]
        == "already_sent"
    )
    assert len(sent) == 2
    assert str(sent[1]["To"]) == "other@example.com"
    assert (
        client.get("/strategies").json()["strategies"][0]["email_recipient"] == "saved@example.com"
    )
    assert (
        client.post(f"/strategies/{sid}/email", json={"recipient": "not-an-address"}).status_code
        == 422
    )
    assert client.post("/strategies", json={**body, "email_recipient": "bad"}).status_code == 422
    assert (
        client.put(f"/strategies/{sid}", json={**body, "email_recipient": None}).status_code == 200
    )
    assert client.post(f"/strategies/{sid}/email").json()["recipient"] == users[0] + "@example.com"
    assert len(sent) == 3


def test_email_has_both_groups_all_dates_and_escaped_company_names():
    from stock_agents.engine.strategies import strategy_message

    result = evaluate_strategy(prices(), rules())
    result["rows"][0]["company_name"] = "<Example & Co>"
    message = strategy_message(
        {"name": "Daily\nReport", "config": rules().model_dump()},
        {"asof": date(2026, 3, 6), "result": result},
        "sample@example.com",
    )
    plain = message.get_body(preferencelist=("plain",)).get_content()
    html = message.get_body(preferencelist=("html",)).get_content()
    assert "EXTREME BUY (1)" in plain and "BUY (0)" in plain
    assert "2026-03-06" in plain and "2026-03-04" in plain
    assert "&lt;Example &amp; Co&gt;" in html and "<Example & Co>" not in html
    assert "Daily Report" in str(message["Subject"])
    assert "0 Buy / 1 Extreme Buy" in str(message["Subject"])


def test_paired_rule_requires_today_and_respects_each_window():
    config = rules(signal_mode="both_with_today")
    row = evaluate_strategy(prices(), config)["rows"][0]
    assert row["signal"] == "extreme_buy" and row["crossed_today"] == ["EMA"]
    # Both crossovers remain recent on Monday, but neither happened on Monday.
    assert evaluate_strategy(prices(48), config)["rows"] == []
    # EMA today + MACD three sessions earlier passes, independent of the old combined window.
    monday = config.model_copy(update={"screen": config.screen.model_copy(update={"ema_slow": 4})})
    row = evaluate_strategy(prices(48), monday)["rows"][0]
    assert row["ema_crossover_date"] == "2026-03-09"
    assert row["macd_crossover_date"] == "2026-03-04"
    assert row["crossed_today"] == ["EMA"]
    assert (
        evaluate_strategy(prices(48), monday.model_copy(update={"macd_lookback": 3}))["rows"] == []
    )
    h = prices(41)
    for frame in (h.close, h.raw, h.open):
        frame.loc[:, "CROSS"] = [100.0] * 40 + [101.0]
    both = evaluate_strategy(h, StrategyConfig(signal_mode="both_with_today"))["rows"][0]
    assert both["crossed_today"] == ["EMA", "MACD"]


def test_top_combined_ranks_within_index_and_breaks_ties_by_ticker(monkeypatch):
    from stock_agents.engine import strategies as engine

    day = date(2026, 3, 6)
    raw = pd.DataFrame(
        {"ret_1m": [0.99, 0.8, 0.7, 0.8], "sector": ["IT"] * 4},
        index=pd.Index(["OUT", "B", "C", "A"], name="ticker"),
    )
    monkeypatch.setattr(engine, "snapshot_inputs", lambda conn, asof: (raw, day))
    monkeypatch.setattr(
        engine, "universe_metadata", lambda conn, asof: ({"NIFTY100": {"A", "B", "C"}}, {})
    )
    config = StrategyConfig(screen=Screen(index_code="NIFTY100"), top_combined=2)
    result, _, _ = engine.combined_ranking(None, day, config)
    assert [r["ticker"] for r in result["ranked_universe"]] == ["A", "B"]
    assert (
        result["ranked_universe"][0]["combined_score"]
        == result["ranked_universe"][1]["combined_score"]
    )
    assert result["ranking_available"] == 3
    with pytest.raises(ValueError, match="unavailable"):
        engine.combined_ranking(None, date(2026, 3, 9), config)


def test_shortlist_is_selected_before_crossovers_without_replacement():
    config = rules(signal_mode="both_with_today", top_combined=1)
    ranking = {"ranked_universe": [{"ticker": "OLD", "combined_score": 95, "combined_rank": 1}]}
    result = evaluate_strategy(prices(), config, ranking=ranking)
    assert result["rows"] == [] and result["members"] == 1
    assert result["ranked_universe"][0]["crossed_today"] == []
    ranking["ranked_universe"] = [{"ticker": "CROSS", "combined_score": 90, "combined_rank": 1}]
    row = evaluate_strategy(prices(), config, ranking=ranking)["rows"][0]
    assert row["combined_score"] == 90 and row["combined_rank"] == 1
    with pytest.raises(ValueError, match="snapshot is required"):
        evaluate_strategy(prices(), config)


def test_rule1_saved_history_uses_that_sessions_shortlist(strategy_client, monkeypatch):
    from stock_agents.engine import strategies as engine

    client, _, _, _ = strategy_client
    calls = []

    def ranking(conn, day, config):
        calls.append(day)
        return (
            {
                "ranking_asof": str(day),
                "ranking_requested": 30,
                "ranking_available": 3,
                "ranked_universe": [
                    {"ticker": "CROSS", "combined_score": 88.0, "combined_rank": 1}
                ],
            },
            {"NIFTY100": {"CROSS", "OLD", "MISSING"}},
            {},
        )

    monkeypatch.setattr(engine, "combined_ranking", ranking)
    config = rules(signal_mode="both_with_today", top_combined=30)
    config.screen.index_code = "NIFTY100"
    response = client.post("/strategies", json={"name": "Rule1", "config": config.model_dump()})
    assert response.status_code == 200
    sid = response.json()["id"]
    result = client.post(f"/strategies/{sid}/run").json()["result"]
    assert len(result["rows"]) == 1 and result["rows"][0]["combined_rank"] == 1
    assert calls == [d.date() for d in prices().close.index[-4:]]
    assert result["ranking_asof"] == result["asof"]
    client.post(f"/strategies/{sid}/run")
    assert len(calls) == 4  # Saved historical ranks and results are reused.


def test_preview_for_date_uses_exact_session_and_relative_today(strategy_client, monkeypatch):
    from stock_agents.api import strategies

    client, _, _, sent = strategy_client
    monkeypatch.setattr(strategies, "closed_through", lambda: date(2026, 3, 10))
    monkeypatch.setattr(strategies, "load_history", lambda *, asof: through(prices(49), asof))
    config = rules(signal_mode="both_with_today")
    config.screen.session_scope = "today"
    response = client.post("/strategies/preview?asof=2026-03-06", json=config.model_dump())
    assert response.status_code == 200
    assert response.json()["asof"] == "2026-03-06"
    assert [r["ticker"] for r in response.json()["rows"]] == ["CROSS"]
    assert response.json()["rows"][0]["crossed_today"] == ["EMA"]
    for day, status in [("2026-03-07", 404), ("2026-03-11", 422), ("invalid", 422)]:
        assert client.post(f"/strategies/preview?asof={day}", json=config.model_dump()).status_code == status
    assert client.get("/strategies").json()["strategies"] == [] and not sent


def test_result_actions_use_selected_saved_signals(strategy_client, auth_database, monkeypatch):
    from stock_agents.api import strategies

    client, users, portfolio, _ = strategy_client
    sent = []
    monkeypatch.setattr(strategies, "deliver_message", sent.append)
    sid = client.post("/strategies", json={"name": "Action test", "config":rules().model_dump()}).json()["id"]
    batch = client.post(f"/strategies/{sid}/run").json()
    selection = {"revision": batch["revision"], "rows": [{"asof": batch["asof"], "ticker": "CROSS"}]}
    url = f"/strategies/{sid}/actions"
    watchlist = str(uuid4())
    with auth_database.begin() as conn:
        conn.execute(text("INSERT INTO symbology(ticker) VALUES ('CROSS')"))
        conn.execute(text("INSERT INTO watchlists(id,user_id,name) VALUES (:id,:user,'Signals')"),
                     {"id":watchlist, "user":users[0]})
    for action, destination in [("watchlist",watchlist),("portfolio",portfolio)]:
        body = {**selection, "action":action, "destination":destination}
        assert client.post(url,json=body).is_success
        assert client.post(url,json=body).is_success
        assert client.post(url,json={**body,"destination":str(uuid4())}).status_code == 404
    with auth_database.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM watchlist_items WHERE watchlist_id=:id"),{"id":watchlist}).scalar_one()==1
    candidates=client.get(f"/strategies/portfolio/{portfolio}").json()
    assert len(candidates)==1 and candidates[0]["details"]["added_by_user"]
    body = {**selection, "action":"email", "recipient":"report@example.com"}
    assert client.post(url,json={**body,"rows":[{"asof":batch["asof"],"ticker":"WRONG"}]}).status_code==409
    assert client.post(url,json=body).is_success
    assert len(sent)==1 and sent[0]["To"]=="report@example.com"
    assert "CROSS | Extreme Buy | 2026-03-06 | 2026-03-04" in sent[0].get_content()
    client.app.dependency_overrides[get_current_user] = lambda: UserOut(id=users[1],email="b@example.com")
    assert client.post(url,json=body).status_code==404


def test_saved_dated_run_populates_crossover_history_once(strategy_client, monkeypatch):
    from stock_agents.api import strategies

    client, users, _, sent = strategy_client
    trade_time = pd.Timestamp("2026-03-06T15:29:00+05:30")

    def dated_prices(*, asof):
        history = through(prices(49), asof)
        history.latest_trades = {"CROSS": trade_time}
        return history

    monkeypatch.setattr(strategies, "load_history", dated_prices)
    monkeypatch.setattr(strategies, "closed_through", lambda: date(2026, 3, 10))
    sid = client.post("/strategies", json={"name":"Replay", "config":rules().model_dump()}).json()["id"]
    url = f"/strategies/{sid}"
    dated = url + "/run?asof=2026-03-06"
    first = client.post(dated)
    assert first.status_code == 200
    assert first.json()["result"]["exchange_trade_at"] == trade_time.isoformat()
    assert client.post(dated).json() == first.json()
    assert client.get(url + "/crossovers").json()["rows"] == [{
        "asof":"2026-03-06", "ticker":"CROSS", "company_name":None, "signal":"extreme_buy",
        "ema_crossover_date":"2026-03-06", "macd_crossover_date":"2026-03-04",
    }]
    assert client.get(url + "/crossovers?before=2026-03-06").json()["rows"] == []
    assert client.post(url + "/run?asof=2026-03-07").status_code == 404
    assert len(client.get(url + "/history").json()) == 1 and not sent
    client.app.dependency_overrides[get_current_user] = lambda: UserOut(id=users[1],email="b@example.com")
    assert client.get(url + "/crossovers").status_code == 404
    assert client.post(dated).status_code == 404


def test_date_range_inclusive_sessions_resume_and_history(strategy_client, auth_database, monkeypatch):
    from stock_agents.api import strategies

    client, users, _, sent = strategy_client
    monkeypatch.setattr(strategies, "load_history", lambda *, asof: through(prices(49), asof))
    monkeypatch.setattr(strategies, "closed_through", lambda: date(2026, 3, 10))
    with auth_database.begin() as conn:
        conn.execute(text("""INSERT INTO index_membership(index_code,ticker,joined_on,known_on)
            VALUES ('NIFTY500','CROSS','2026-01-01','2026-01-01')"""))
        conn.execute(text("""INSERT INTO prices_daily(ticker,date,close,adj_close,source,volume,known_date)
            SELECT 'CROSS',d,100,100,'eodhd',100,d FROM (VALUES
            (date '2026-03-05'),(date '2026-03-06'),(date '2026-03-09')) AS t(d)"""))
    strategy=client.post("/strategies",json={"name":"Range","config":rules().model_dump()}).json()
    base=f"/strategies/{strategy['id']}"
    bounds="?from_date=2026-03-06&to_date=2026-03-09"
    sessions=base+"/sessions"+bounds
    assert client.get(sessions).json()["pending"] == ["2026-03-06","2026-03-09"]
    for day in ["2026-03-05","2026-03-06","2026-03-09"]:
        assert client.post(base+"/run",params={"asof":day,"revision":strategy["revision"]}).is_success
    assert client.get(sessions).json() == {"revision":strategy["revision"],"saved":2,"pending":[]}
    rows=client.get(base+"/crossovers"+bounds).json()["rows"]
    assert [r["asof"] for r in rows] == ["2026-03-09","2026-03-06"]
    assert rows[0]["ema_crossover_date"] == "2026-03-06" and rows[0]["macd_crossover_date"] == "2026-03-04"
    assert client.get(base+"/crossovers"+bounds+"&before=2026-03-09").json()["rows"] == rows[1:]
    assert client.post(base+"/run?asof=2026-03-09&revision=other").status_code == 409
    assert client.get(base+"/sessions?from_date=2026-03-09&to_date=2026-03-06").status_code == 422
    assert client.get(base+"/sessions?from_date=2026-03-07&to_date=2026-03-08").json()["pending"] == []
    client.app.dependency_overrides[get_current_user] = lambda: UserOut(id=users[1],email="b@example.com")
    assert client.get(sessions).status_code == 404
    assert not sent


def test_dated_price_loader_uses_membership_and_prices_known_then(auth_database, monkeypatch):
    from stock_agents.api import screener
    from stock_agents.storage.warehouse import Warehouse

    @contextmanager
    def connect(**_kwargs):
        with auth_database.begin() as conn:
            yield Warehouse(conn)

    monkeypatch.setattr(screener, "connect", connect)
    with auth_database.begin() as conn:
        conn.execute(text("INSERT INTO symbology(ticker,active) VALUES ('OLDCO',false),('NEWCO',true)"))
        conn.execute(text("""INSERT INTO index_membership(index_code,ticker,joined_on,left_on,known_on)
            VALUES ('NIFTY500','OLDCO','2026-03-01','2026-03-10','2026-03-01'),
                   ('NIFTY500','NEWCO','2026-03-01',NULL,'2026-03-07')"""))
        conn.execute(text("""INSERT INTO prices_daily(ticker,date,close,adj_close,volume,source,known_date)
            VALUES ('OLDCO','2026-03-06',100,100,200,'eodhd','2026-03-06'),
                   ('OLDCO','2026-03-06',120,120,200,'nse_bhavcopy','2026-03-07'),
                   ('OLDCO','2026-03-09',130,130,200,'eodhd','2026-03-09')"""))
    history = screener.load_history(asof=date(2026, 3, 6))
    assert "OLDCO" in history.members and "NEWCO" not in history.members
    assert history.close.index[-1].date() == date(2026, 3, 6)
    assert history.close.iloc[-1]["OLDCO"] == 100


def test_rule1_preset_and_email_explain_the_today_requirement():
    from stock_agents.engine.strategies import rule1_config, strategy_message

    config = rule1_config()
    assert config.screen.index_code == "NIFTY100" and config.top_combined == 30
    assert config.ema_lookback == 3 and config.macd_lookback == 4
    message = strategy_message(
        {"name": "Rule1", "config": config.model_dump()},
        {"asof": date(2026, 3, 6), "result": {"rows": []}},
        "sample@example.com",
    )
    plain = message.get_body(preferencelist=("plain",)).get_content()
    assert "Top 30 NIFTY100" in plain
    assert "At least one crossover must occur on this session" in plain

def test_scheduled_new_company_alerts(monkeypatch):
    from unittest.mock import Mock
    from stock_agents.engine import strategies as engine

    sessions = pd.to_datetime(["2026-11-06", "2026-11-08"])
    strategy = {"id": "demo", "revision": "revision", "email_new_matches_only": True}
    batch = {"asof": sessions[-1].date(), "result": {"rows": [{"ticker": "A"}, {"ticker": "B"}]}}
    conn = Mock()
    recipient = "recipient@example.com"
    send = Mock(return_value="sent")
    monkeypatch.setattr(engine, "send_batch", send)

    def notify(previous):
        conn.execute.return_value.scalar.return_value = previous
        return engine.send_scheduled_batch(conn, strategy, batch, recipient, sessions)

    assert notify({"rows": [{"ticker": "A"}]}) == "sent"
    assert send.call_args.args[2]["result"]["rows"] == [{"ticker": "B"}]
    assert conn.execute.call_args.args[1] == ["demo", "revision", sessions[0].date()]
    assert len(batch["result"]["rows"]) == 2
    assert notify({"rows": [{"ticker": "A"}, {"ticker": "B"}]}) == "no_new_matches"
    assert notify(None) == "awaiting_previous_session"
    assert send.call_count == 1
    assert notify({"rows": []}) == "sent"
    assert send.call_args.args[2]["result"]["rows"] == batch["result"]["rows"]
    batch["result"]["rows"] = []
    assert notify({"rows": [{"ticker": "A"}]}) == "no_new_matches"
    assert send.call_count == 2


def test_daily_recipients_receive_only_new_rows_and_continue_after_failure(monkeypatch):
    from unittest.mock import Mock
    from stock_agents.engine import strategies as engine

    recipients = ["first@example.com", "second@example.com"]
    strategy = {"id": "demo", "revision": "rev", "daily_email_recipients": recipients}
    sessions = pd.to_datetime(["2026-11-17", "2026-11-18"])
    batch = {"asof": sessions[-1].date(), "result": {"rows": [{"ticker": "A"}, {"ticker": "B"}]}}
    conn = Mock()
    conn.execute.return_value.scalar.return_value = {"rows": [{"ticker": "A"}]}
    send = Mock(side_effect=["failed", "sent", "sent", "already_sent"])
    monkeypatch.setattr(engine, "send_batch", send)

    def notify(days=sessions):
        return engine.send_scheduled_batch(conn, strategy, batch, "manual@example.com", days)

    assert notify(sessions[-1:]) == "awaiting_previous_session"
    assert notify() == "failed"
    assert notify() == "sent"
    assert [call.args[3] for call in send.call_args_list] == recipients * 2
    assert all(call.args[2]["result"]["rows"] == [{"ticker": "B"}] for call in send.call_args_list)
    conn.execute.return_value.scalar.return_value = batch["result"]
    assert notify() == "no_new_matches"
    assert send.call_count == 4

def test_sell_scan_mirrors_buy_windows_and_keeps_raw_prices():
    from dataclasses import replace

    h = prices()
    mirrored = 200 - h.close
    bearish = replace(h, close=mirrored, raw=mirrored, high=mirrored * 1.02, low=mirrored * .98)
    result = evaluate_strategy(bearish, rules(direction="sell"))
    row = next(r for r in result["rows"] if r["ticker"] == "CROSS")
    assert row["signal"] == "extreme_sell" and row["ema_sell"] and row["macd_sell"]
    assert row["ema_crossover_date"] == "2026-03-06"
    assert row["macd_crossover_date"] == "2026-03-04"
    assert row["close"] == mirrored["CROSS"].iloc[-1]
    assert all(r["ticker"] != "CROSS" for r in evaluate_strategy(bearish, rules())["rows"])
    filtered = evaluate_strategy(bearish, rules(direction="sell", min_histogram_pct=0.10))
    assert filtered["rows"][0]["histogram_pct"] <= -0.10
    assert not evaluate_strategy(bearish, rules(direction="sell", min_histogram_pct=20))["rows"]
