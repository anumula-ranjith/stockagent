"""After-close technical indicators for the Nifty 500 membership effective on a session.

Each row is a complete operational snapshot in public, independent of the immutable
trading release. The dashboard reads its small summary. All per-ticker values are
retained with the same publication transaction for audits and exports.
"""
from __future__ import annotations

from datetime import UTC, date, datetime
import json
import math

from fastapi import HTTPException
from sqlalchemy import text

from stock_agents.common.price_basis import VALID_OHLCV_SQL
from stock_agents.jobs.pipeline_stages import warehouse_writer
from stock_agents.jobs.pipelines import TZ, market_calendar
from stock_agents.jobs.queue import sync_engine


def _lookbacks(q):
    return {
        "sma": q.sma_period, "sma_50": 50, "sma_200": 200,
        "ema_fast": q.ema_fast, "ema_slow": q.ema_slow,
        "rsi": q.rsi_period + 1, "roc": q.roc_period + 1,
        "macd": q.macd_slow, "macd_signal": q.macd_slow + q.macd_signal - 1,
        "macd_hist": q.macd_slow + q.macd_signal - 1,
        "atr": q.atr_period + 1, "atr_pct": q.atr_period + 1,
        "adx": q.adx_period * 2, "plus_di": q.adx_period + 1, "minus_di": q.adx_period + 1,
        "bb_upper": q.bb_period, "bb_middle": q.bb_period, "bb_lower": q.bb_period,
        "bb_pct": q.bb_period, "bb_width": q.bb_period,
        "stoch_k": q.stoch_period, "williams_r": q.stoch_period,
        "stoch_d": q.stoch_period + q.stoch_smooth - 1,
        "obv": 1, "volume_ratio": q.volume_period + 1,
    }


def _reason(history, ticker, key, needed):
    close = history.close[ticker]
    first = close.first_valid_index()
    observations = int(close.count())
    if not math.isfinite(close.iloc[-1]):
        return "The session close has no verified adjustment."
    if observations < needed:
        return f"{observations} verified closing prices available. This indicator requires at least {needed} sessions."
    window = close.loc[first:] if key == "obv" else close.tail(needed)
    missing = int(window.isna().sum())
    if missing:
        return f"{missing} closing-price observations missing within the required history."
    if key in ("obv", "volume_ratio"):
        if history.volume is None or history.volume.loc[window.index, ticker].isna().any():
            return "Volume is missing within the required history."
    if key == "bb_pct" and window.nunique() == 1:
        return "Bollinger bands coincide because the closing prices are constant."
    return "Indicator is undefined for the available inputs."


def _verified_session(day, history, official, audit):
    from stock_agents.ingest.nifty_history_backfill import final_evidence

    members = set(history.members)
    if not audit or audit.get("session") != day.isoformat() or audit.get("members") != len(members):
        raise ValueError("A verified history audit for this session and membership is required")
    missing_list = audit["latest_official_pending"]
    missing = set(missing_list)
    if (audit["status"] not in {"complete", "partial"} or not missing <= members
            or sorted(missing) != missing_list or (missing and audit["status"] != "partial")
            or len(members - missing) < .95 * len(members)):
        raise ValueError("Insufficient confirmed final NSE observations")
    confirmed = members - missing
    if not confirmed <= official.keys() or not confirmed:
        raise ValueError("The database has unexplained missing official closes")
    for t in confirmed:
        price, volume = official[t]
        if (not math.isfinite(price) or price <= 0 or volume <= 0
                or history.latest_sources.get(t) != "nse_bhavcopy"
                or history.raw[t].iloc[-1] != price or history.volume[t].iloc[-1] != volume):
            raise ValueError(f"Official session candle was not selected for {t}")
    if audit.get("final_evidence") != final_evidence(
        day, members, {t: official[t] for t in confirmed}, missing
    ):
        raise ValueError("The dated archive no longer matches the selected NSE session candles")
    return missing


def _build_report(day, history, official, audit):
    from stock_agents.api.screener import Screen, evaluate

    members = set(history.members)
    if (not members or len(members) != len(history.members) or history.raw.empty
            or history.raw.index[-1].date() != day):
        raise ValueError("No valid final NSE session in screener history")
    missing_final = _verified_session(day, history, official, audit)

    query = Screen(screen_universe=True)
    result = evaluate(history, query)
    rows = result["rows"]
    if (result["asof"] != day.isoformat() or len(rows) != len(members)
            or {r["ticker"] for r in rows} != members):
        raise ValueError("Technical screener returned an incomplete session")
    catalog = result["technical_catalog"]
    lookbacks = _lookbacks(query)
    expected = set(lookbacks)
    if len(catalog) != len(expected) or {c["key"] for c in catalog} != expected:
        raise ValueError("Unexpected technical indicator catalog")

    values = {}
    # Some screen formulas ignore missing interior observations (e.g. EMA).
    # Publish smoothed values only once their minimum verified window is available.
    smooth = {"ema_fast", "ema_slow", "rsi", "macd", "macd_signal", "macd_hist",
              "atr", "atr_pct", "adx", "plus_di", "minus_di"}
    sufficient = {n: history.close.tail(n).count().ge(n) for n in {lookbacks[k] for k in smooth}}
    for row in rows:
        ticker = row["ticker"]
        if ticker in missing_final:
            values[ticker] = dict.fromkeys(lookbacks)
            continue
        technical = row["technical"]
        if (set(technical) != expected or row["close"] != round(official[ticker][0], 4)
                or any(v is not None and not math.isfinite(v) for v in technical.values())):
            raise ValueError(f"Invalid technical values for {ticker}")
        for key in smooth:
            if not sufficient[lookbacks[key]][ticker]:
                technical[key] = None
        values[ticker] = technical

    indicators = []
    incomplete = set()
    for item in catalog:
        key = item["key"]
        pending = sorted(t for t in members if values[t][key] is None)
        incomplete.update(pending)
        reasons = {t: ("No verified final traded NSE candle for this ticker on the session."
                       if t in missing_final else _reason(history, t, key, lookbacks[key]))
                   for t in pending}
        indicators.append({**item, "available": len(members) - len(pending),
                           "pending_tickers": pending, "pending_reasons": reasons})

    report = {
        "session": day.isoformat(), "completed_at": datetime.now(UTC).isoformat(),
        "universe": len(members), "complete": len(members) - len(incomplete),
        "pending_values": sum(len(i["pending_tickers"]) for i in indicators),
        "coverage_status": "indicator_gaps" if incomplete else "complete",
        "history_status": {**{key: int(audit[key]) for key in (
            "members", "sessions", "expected_bars", "written", "raw_pending", "adjusted_pending")},
            "status": audit["status"],
            "retry_needed": bool(audit.get("retry_needed", audit["status"] == "partial")),
            "source_error_count": len(audit["source_errors"]),
            "latest_official_pending": sorted(missing_final)},
        "indicators": indicators,
    }
    return report, values


def refresh_technical_coverage(day: date, *, history_status: dict | None = None) -> dict:
    from stock_agents.api.screener import load_history

    now = datetime.now(TZ)
    schedule = market_calendar().schedule(day, day)
    # Special trading sessions may be absent from the calendar. A dated, verified
    # final NSE file is required in both cases.
    if day > now.date() or (not schedule.empty and schedule.iloc[0].market_close > now):
        raise ValueError("A completed NSE session is required")
    # Coordinate with the existing warehouse write path during evaluation and publish.
    with warehouse_writer() as conn:
        if conn.scalar(text("SELECT current_schema()")) != "public":
            raise RuntimeError("Technical coverage must run against the public warehouse")
        history = load_history(asof=day, price_known_on=now.date(), verified_only=True)
        candles = conn.execute(text(f"""
            SELECT ticker, close, volume FROM public.prices_daily
            WHERE ticker=ANY(:tickers) AND date=:day AND known_date<=:known
              AND source='nse_bhavcopy' AND {VALID_OHLCV_SQL}
        """), {"tickers": list(history.members), "day": day, "known": now.date()}).all()
        final = {t: (close, volume) for t, close, volume in candles}
        if len(final) != len(candles):
            raise ValueError("Duplicate final NSE session rows")
        report, values = _build_report(day, history, final, history_status)
        previous = conn.scalar(text("""
            SELECT report FROM public.technical_coverage_reports WHERE session=:day
        """), {"day": day})
        if previous and report["history_status"]["status"] == "partial":
            old_pending = {i["key"]: set(i["pending_tickers"]) for i in previous["indicators"]}
            if (previous["history_status"]["status"] == "complete"
                    or any(set(i["pending_tickers"]) - old_pending[i["key"]] for i in report["indicators"])):
                raise ValueError("Partial retry would degrade previously published coverage")
        conn.execute(text("""
            INSERT INTO public.technical_coverage_reports(session, completed_at, report, indicator_values)
            VALUES (:day, :completed_at, CAST(:report AS jsonb), CAST(:values AS jsonb))
            ON CONFLICT (session) DO UPDATE SET completed_at=excluded.completed_at,
                report=excluded.report, indicator_values=excluded.indicator_values
        """), {"day": day, "completed_at": report["completed_at"],
               "report": json.dumps(report, allow_nan=False),
               "values": json.dumps(values, allow_nan=False)})
    return {**report, "indicators": len(report["indicators"]), "status": "ok"}


def read_technical_coverage(session: date | None = None) -> dict | None:
    with sync_engine().connect() as conn:
        if session is None:
            return conn.scalar(text("""
                SELECT report FROM public.technical_coverage_reports ORDER BY session DESC LIMIT 1
            """))
        report = conn.scalar(text("""
            SELECT report FROM public.technical_coverage_reports WHERE session=:day
        """), {"day": session})
    if report is None:
        raise HTTPException(404, "No completed technical coverage report for this session")
    return report
