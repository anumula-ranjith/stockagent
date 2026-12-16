"""Strategy-only Angel One quotes. Requests share one complete market snapshot."""
import json
import logging
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import text

from stock_agents.api.screener import cached_history, overlay_quotes
from stock_agents.engine.strategies import StrategyConfig, evaluate_strategy, through
from stock_agents.ingest.angel_prices import _bar
from stock_agents.jobs.pipelines import TZ, market_calendar
from stock_agents.jobs.queue import sync_engine
from stock_agents.sources.angel_market import fetch_full_quotes
from stock_agents.storage.publication import current, dataset, scope
from stock_agents.storage.warehouse import connect

log = logging.getLogger(__name__)


def feed_status():
    with sync_engine().connect() as conn:
        return dict(conn.execute(text("""
            SELECT attempted_at, captured_at, trade_date, detail, summary
            FROM public.strategy_quote_feed WHERE id=1
        """)).mappings().one())


def strategy_history(history):
    from stock_agents.api.provisional import visible_snapshot
    shared = visible_snapshot()
    with sync_engine().connect() as conn:
        row = conn.execute(text("""
            SELECT captured_at, trade_date, payload FROM public.strategy_quote_feed WHERE id=1
        """)).mappings().one()
    candidates = sorted((item for item in (row, shared) if item and item["captured_at"]),
                        key=lambda item: item["captured_at"], reverse=True)
    capture = next(iter(candidates), None)
    if not capture or history.raw.empty or capture["trade_date"] < history.raw.index[-1].date():
        return history, None
    # A broker capture from the same session must yield to the published EOD data.
    version = scope.get()
    release = current(sync_engine(), version) if version else None
    if release and capture["trade_date"] <= release["trade_date"]:
        return history, None
    if capture["trade_date"] == datetime.now(TZ).date():
        tracked = live_strategy_history()
        session = capture["trade_date"]
        members = set(tracked.members)
        capture = next((item for item in candidates if item["trade_date"] == session
                        and members.issubset(item["payload"])), None)
        if not capture:
            return history, None
        history = tracked
    base = through(history, capture["trade_date"] - timedelta(days=1))
    return overlay_quotes(base, capture)


def live_strategy_history():
    """Match intraday scans to the operational universe used for Angel One captures."""
    with dataset(None):
        return cached_history()


def refresh(*, manual=False):
    now = datetime.now(TZ)
    calendar = market_calendar().schedule(now.date()-timedelta(days=14), now.date())
    opened = calendar[calendar.market_open <= now]
    if opened.empty:
        raise HTTPException(503, "No recent NSE session is available.")
    day = opened.index[-1].date()
    if not manual and not opened.iloc[-1].market_open <= now <= opened.iloc[-1].market_close:
        return
    engine = sync_engine()
    with engine.begin() as conn:
        if not conn.scalar(text("SELECT pg_try_advisory_xact_lock(59012601)")):
            if manual:
                raise HTTPException(409, "A strategy refresh is already running.")
            return
        previous = conn.execute(text("SELECT attempted_at FROM public.strategy_quote_feed WHERE id=1")).scalar()
        if not manual and previous and now-previous < timedelta(seconds=60):
            return
        conn.execute(text("UPDATE public.strategy_quote_feed SET attempted_at=now() WHERE id=1"))
        try:
            release = current(engine)
            with dataset(release['schema_name'] if release else None):
                history = live_strategy_history()
                members = sorted(set(history.members))
                if not members:
                    raise ValueError("No Nifty 500 members are available.")
                payload = {}
                for instrument, quote in fetch_full_quotes(members, now.date()):
                    bar = _bar(instrument.ticker, quote, day, now.date())
                    if bar:
                        payload[instrument.ticker] = dict(open=bar['open'], high=bar['high'], low=bar['low'],
                            price=bar['close'], volume=bar['volume'], time=bar['exchange_trade_at'].isoformat())
                missing = set(members)-payload.keys()
                if missing:
                    raise ValueError(f"Valid Angel One quotes for {len(payload)} of {len(members)} stocks. Missing: " + ", ".join(sorted(missing)[:8]))
                captured = datetime.now(TZ)
                base = through(history, day-timedelta(days=1))
                if base.raw.empty or base.raw.index[-1].date() != opened.index[-2].date():
                    raise ValueError("The previous trading session's candle history is incomplete.")
                h, _ = overlay_quotes(base, {"trade_date":day,"payload":payload})
                summary = {"members":len(members), "signals":[]}
                with connect(read_only=True) as db:
                    for side in ("Buy","Sell"):
                        name = f"Crossover {side} Signal"
                        configs = db.execute("SELECT DISTINCT config FROM strategies WHERE name=?", [name]).all()
                        if len(configs)!=1:
                            raise ValueError(f"Expected one shared configuration for {name}.")
                        config = StrategyConfig.model_validate(configs[0][0]).model_copy(update={"top_combined":None})
                        result = evaluate_strategy(h,config)
                        for row in result["rows"]:
                            summary["signals"].append({k:row[k] for k in ("ticker","ema_crossover_date","macd_crossover_date")} | {"side":side})
                conn.execute(text("""UPDATE public.strategy_quote_feed SET trade_date=:day,captured_at=:at,
                    payload=CAST(:quotes AS jsonb),summary=CAST(:summary AS jsonb),detail=NULL WHERE id=1"""),
                    dict(day=day,at=captured,quotes=json.dumps(payload),summary=json.dumps(summary)))
        except Exception as exc:
            log.exception("Strategy quote refresh failed")
            detail = str(exc) if type(exc) is ValueError else "Refresh failed. Check the Angel One connection and strategy service logs."
            conn.execute(text("UPDATE public.strategy_quote_feed SET detail=:detail WHERE id=1"), {"detail":detail[:500]})
