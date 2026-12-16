"""Completed-session crossover scans, durable snapshots and daily email delivery."""

import json
import logging
from dataclasses import replace
from datetime import datetime, time
from email.message import EmailMessage
from hashlib import sha256
from html import escape
from typing import Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

from stock_agents.api.screener import History, Screen, ema, evaluate, load_history
from stock_agents.common.mail import MailDeliveryError, deliver_message
from stock_agents.engine.daily_picks import IST, closed_through
from stock_agents.engine.rank_universe import UniverseSelection, universe_metadata
from stock_agents.engine.ranker import RankSettings, score_book
from stock_agents.engine.ranker_inputs import snapshot_inputs
from stock_agents.factors.screen_technical import relative_strength_index
from stock_agents.storage.warehouse import connect

log = logging.getLogger(__name__)


class StrategyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    screen: Screen = Field(default_factory=Screen)
    ema_lookback: int = Field(3, ge=1, le=20)
    macd_lookback: int = Field(4, ge=1, le=20)
    combined_lookback: int = Field(3, ge=1, le=20)
    require_above: bool = True
    signal_mode: Literal["either", "both_with_today", "histogram_turn", "rsi_recovery", "rsi_crossover", "custom_screen"] = "either"
    top_combined: int | None = Field(None, ge=1, le=500)
    min_histogram_pct: float | None = Field(None, gt=0, le=100, allow_inf_nan=False)

    direction: Literal["buy", "sell"] = "buy"

    @model_validator(mode="after")
    def validate_histogram_filter(self):
        if self.min_histogram_pct is not None and self.signal_mode == "histogram_turn":
            raise ValueError("The minimum histogram percentage applies to crossover signals.")
        return self

    def fingerprint(self):
        excluded = {"direction"} if self.direction == "buy" else set()
        if self.min_histogram_pct is None:
            excluded.add("min_histogram_pct")
        return sha256(self.model_dump_json(exclude=excluded).encode()).hexdigest()


def through(history: History, day) -> History:
    """Trim every price field together so no future candle enters a historical scan."""
    fields = {}
    for key in ("close", "high", "low", "raw", "open", "volume"):
        frame = getattr(history, key)
        fields[key] = frame.loc[frame.index <= pd.Timestamp(day)] if frame is not None else None
    return replace(history, **fields, latest_sources={}, latest_trades={})


def crossing(diff: pd.DataFrame) -> pd.DataFrame:
    """A positive sample must have an observed nonpositive immediately prior sample."""
    return diff.gt(0) & diff.shift().le(0)


def crossovers(diff: pd.DataFrame, count: int) -> dict[str, list[str]]:
    events = crossing(diff).tail(count)
    return {
        ticker: [d.date().isoformat() for d in events.index[events[ticker]]]
        for ticker in diff.columns
    }


def rule1_config():
    return StrategyConfig(
        screen=Screen(index_code="NIFTY100"),
        ema_lookback=3,
        macd_lookback=4,
        signal_mode="both_with_today",
        top_combined=30,
    )


def combined_ranking(conn, day, config):
    """Rank within the chosen universe BEFORE crossover and price-condition filters."""
    raw, price_date = snapshot_inputs(conn, day)
    if price_date != day or raw.empty:
        raise ValueError(f"Combined scores are unavailable for price session {day}")
    groups, industries = universe_metadata(conn, day)
    q = config.screen
    selection = UniverseSelection(
        index_code=q.index_code, cap=q.cap or "", industry=q.industry or "", fo_only=q.fo_only
    )
    if q.index_code != "NIFTY500" and q.index_code not in groups:
        raise ValueError(f"Membership for {q.index_code} is unavailable on {day}")
    eligible = selection.eligible(raw.index, groups, industries)
    scored, _books = score_book(raw.loc[raw.index.isin(eligible)], RankSettings())
    scores = scored["composite"].dropna().sort_index().sort_values(ascending=False, kind="stable")
    rows = [
        {"ticker": ticker, "combined_score": round(float(score), 6), "combined_rank": i}
        for i, (ticker, score) in enumerate(scores.head(config.top_combined).items(), 1)
    ]
    return (
        {
            "ranking_asof": str(price_date),
            "ranking_requested": config.top_combined,
            "ranking_available": len(scores),
            "ranked_universe": rows,
        },
        groups,
        industries,
    )


def scan(conn, history, config):
    ranking = None
    if config.top_combined is not None and len(history.close.index):
        ranking, groups, industries = combined_ranking(conn, history.close.index[-1].date(), config)
        history = replace(history, groups=groups, industries=industries)
    return evaluate_strategy(history, config, ranking=ranking)


def evaluate_strategy(history: History, config: StrategyConfig, *, ranking=None) -> dict:
    q = config.screen
    ranked = {}
    if config.top_combined is not None:
        if ranking is None and len(history.close.index):
            raise ValueError("A Combined-score snapshot is required for ranked strategies")
        ranked = {r["ticker"]: r for r in (ranking or {}).get("ranked_universe", [])}
        history = replace(history, members=history.members[history.members.isin(ranked)])
    result = evaluate(history, q)
    result.update(ranking or {})
    result["direction"] = config.direction
    if config.signal_mode == "custom_screen":
        return {**result, "signal_mode": config.signal_mode, "events": [],
                "condition_metrics": list(dict.fromkeys(rule.metric for rule in q.technical_rules)),
                "rows": [{**row, "signal": config.direction} for row in result["rows"]
                         if row["close"] is not None]}
    if not result["asof"]:
        return {**result, "events": [], "rows": []}
    close = history.close
    if config.signal_mode == "rsi_crossover":
        rsi = relative_strength_index(close, q.rsi_period)
        average = rsi.rolling(14).mean()
        spread = rsi - average if config.direction == "buy" else average - rsi
        crossed = (spread.gt(0) & spread.shift().le(0)).iloc[-1]
        rows = []
        for row in result["rows"]:
            ticker = row["ticker"]
            if crossed[ticker]:
                rows.append({**row, "signal": config.direction, "rsi": float(rsi[ticker].iloc[-1]),
                             "previous_rsi": float(rsi[ticker].iloc[-2]), "rsi_average": float(average[ticker].iloc[-1])})
        return {**result, "signal_mode": config.signal_mode, "rows": rows, "events": []}
    if config.signal_mode == "rsi_recovery":
        rsi = relative_strength_index(close, q.rsi_period)
        crossed = (rsi.gt(30) & rsi.shift().le(30)).iloc[-1]
        rows = [
            {**row, "signal": "buy", "rsi": float(rsi[row["ticker"]].iloc[-1]),
             "previous_rsi": float(rsi[row["ticker"]].iloc[-2])}
            for row in result["rows"] if crossed[row["ticker"]]
        ]
        return {**result, "direction": "buy", "signal_mode": config.signal_mode,
                "rows": rows, "events": []}
    ema_diff = ema(close, q.ema_fast) - ema(close, q.ema_slow)
    macd = ema(close, q.macd_fast) - ema(close, q.macd_slow)
    macd_diff = macd - ema(macd, q.macd_signal)
    histogram_pct = None
    if config.min_histogram_pct is not None:
        last_close = close.iloc[-1]
        histogram_pct = 100 * macd_diff.iloc[-1] / last_close.where(last_close.gt(0))
        result["min_histogram_pct"] = config.min_histogram_pct
    if config.signal_mode == "histogram_turn":
        # A buy is a negative histogram that starts rising. A sell mirrors it.
        oriented = macd_diff if config.direction == "buy" else -macd_diff
        slope = oriented.diff()
        turned = oriented.lt(0) & slope.gt(0) & slope.shift().le(0)
        rows = []
        for row in result["rows"]:
            ticker = row["ticker"]
            if row["close"] is not None and bool(turned[ticker].iloc[-1]):
                rows.append({**row, "signal": config.direction,
                             "histogram": float(macd_diff[ticker].iloc[-1]),
                             "histogram_previous": float(macd_diff[ticker].iloc[-2])})
        return {**result, "signal_mode": config.signal_mode, "rows": rows, "events": []}
    if config.direction == "sell":
        ema_diff = -ema_diff
        macd_diff = -macd_diff
    count = max(config.ema_lookback, config.macd_lookback, config.combined_lookback)
    ema_events, macd_events = crossovers(ema_diff, count), crossovers(macd_diff, count)
    dates = close.index

    def within(events, window):
        first = dates[max(0, len(dates) - window)].date().isoformat()
        return [day for day in events if day >= first]

    rows, events = [], []
    for row in result["rows"]:
        ticker = row["ticker"]
        ed, md = ema_events[ticker], macd_events[ticker]
        events.extend(
            {"ticker": ticker, "indicator": indicator, "date": day}
            for indicator, days in (("EMA", ed), ("MACD", md))
            for day in days
        )
        # Missing latest prices or indicators never qualify as a currently bullish relationship.
        ema_ok = not config.require_above or bool(ema_diff[ticker].iloc[-1] > 0)
        macd_ok = not config.require_above or bool(macd_diff[ticker].iloc[-1] > 0)
        eb = bool(within(ed, config.ema_lookback)) and ema_ok
        mb = bool(within(md, config.macd_lookback)) and macd_ok
        extreme = (
            bool(within(ed, config.combined_lookback) and within(md, config.combined_lookback))
            and ema_ok
            and macd_ok
        )
        crossed_today = [
            name for name, days in (("EMA", ed), ("MACD", md)) if result["asof"] in days
        ]
        qualifies = eb or mb or extreme
        if config.signal_mode == "both_with_today":
            qualifies = eb and mb and bool(crossed_today)
            extreme = qualifies
        if histogram_pct is not None:
            strength = histogram_pct[ticker] if config.direction == "buy" else -histogram_pct[ticker]
            qualifies = qualifies and bool(strength >= config.min_histogram_pct)
        if ticker in ranked:
            ranked[ticker].update(
                {
                    "ema_crossover_date": ed[-1] if ed else None,
                    "macd_crossover_date": md[-1] if md else None,
                    f"ema_{config.direction}": eb,
                    f"macd_{config.direction}": mb,
                    "crossed_today": crossed_today,
                }
            )
        if row["close"] is not None and qualifies:
            rows.append(
                {
                    **row,
                    "signal": f"extreme_{config.direction}" if extreme else config.direction,
                    **({"histogram_pct": float(histogram_pct[ticker])} if histogram_pct is not None else {}),
                    f"ema_{config.direction}": eb,
                    f"macd_{config.direction}": mb,
                    "ema_dates": ed,
                    "macd_dates": md,
                    "ema_crossover_date": ed[-1] if ed else None,
                    "macd_crossover_date": md[-1] if md else None,
                    "crossed_today": crossed_today,
                    **{
                        key: value
                        for key, value in ranked.get(ticker, {}).items()
                        if key != "ticker"
                    },
                }
            )
    rows.sort(key=lambda r: (not r["signal"].startswith("extreme_"), r.get("combined_rank", 0), r["ticker"]))
    return {**result, "rows": rows, "events": events}


def capture(conn, strategy, history: History, *, now=None):
    """Backfill the recent window and reuse immutable saved snapshots on later runs."""
    config = StrategyConfig.model_validate(strategy["config"])
    history = through(history, closed_through(now=now))
    names = dict(conn.execute("SELECT ticker,company_name FROM company_reference").all())
    count = max(config.ema_lookback, config.macd_lookback, config.combined_lookback,
                2 if strategy.get("email_new_matches_only") else 1)
    for day in history.close.index[-count:]:
        saved = conn.execute(
            """SELECT 1 FROM strategy_batches
            WHERE strategy_id=? AND revision=? AND asof=?""",
            [strategy["id"], strategy["revision"], day.date()],
        ).scalar()
        if saved:
            continue
        result = scan(conn, through(history, day), config)
        for row in [*result["rows"], *result.get("ranked_universe", [])]:
            row["company_name"] = names.get(row["ticker"])
        conn.execute(
            """INSERT INTO strategy_batches(strategy_id,revision,asof,config,result)
            VALUES (?,?,?,CAST(? AS jsonb),CAST(? AS jsonb)) ON CONFLICT DO NOTHING""",
            [
                strategy["id"],
                strategy["revision"],
                day.date(),
                config.model_dump_json(),
                json.dumps(result),
            ],
        )
    batch = (
        conn.execute(
            """SELECT asof,result,emailed_at,email_error,saved_at FROM strategy_batches
        WHERE strategy_id=? AND revision=? ORDER BY asof DESC LIMIT 1""",
            [strategy["id"], strategy["revision"]],
        )
        .mappings()
        .first()
    )
    if batch and strategy["portfolio_id"]:
        for row in batch["result"]["rows"]:
            if strategy["portfolio_signal"] == "extreme_buy" and not row["signal"].startswith("extreme_"):
                continue
            conn.execute(
                """INSERT INTO strategy_candidates
                (portfolio_id,strategy_id,revision,asof,ticker,signal,details)
                VALUES (?,?,?,?,?,?,CAST(? AS jsonb)) ON CONFLICT DO NOTHING""",
                [
                    strategy["portfolio_id"],
                    strategy["id"],
                    strategy["revision"],
                    batch["asof"],
                    row["ticker"],
                    row["signal"],
                    json.dumps(row),
                ],
            )
    return batch


def strategy_message(strategy, batch, recipient):
    """Readable plain text and HTML reports with separate signal groups."""
    rows = batch["result"]["rows"]
    config = StrategyConfig.model_validate(strategy["config"])
    q = config.screen
    side = config.direction.title()
    position = "above" if config.direction == "buy" else "below"
    extreme = [r for r in rows if r["signal"] == f"extreme_{config.direction}"]
    buys = [r for r in rows if r["signal"] == config.direction]
    message = EmailMessage()
    message["To"] = recipient
    title = " ".join(strategy["name"].splitlines())
    message["Subject"] = (
        f"QUANTORA — {title} — {batch['asof']} — {len(buys)} {side} / {len(extreme)} Extreme {side}"
    )
    description = (
        f"EMA {q.ema_fast}/{q.ema_slow}: crossover within {config.ema_lookback} trading sessions. "
        f"MACD {q.macd_fast}/{q.macd_slow}, signal {q.macd_signal}: crossover within {config.macd_lookback} sessions. "
        f"Extreme {side}: both crossovers within {config.combined_lookback} sessions; dates may differ."
    )
    if config.signal_mode == "both_with_today":
        description = (
            f"Both EMA {q.ema_fast}/{q.ema_slow} and MACD {q.macd_fast}/{q.macd_slow}/{q.macd_signal} "
            f"must have {'bullish' if config.direction == 'buy' else 'bearish'} crossovers. EMA window: {config.ema_lookback} sessions; "
            f"MACD window: {config.macd_lookback} sessions. At least one crossover must occur on this session."
        )
    if config.top_combined is not None:
        description = (
            f"Top {config.top_combined} {q.index_code} stocks by the default Combined score, "
            "selected before crossover filters. " + description
        )
    if config.min_histogram_pct is not None:
        description += f" The latest MACD histogram must reach {config.min_histogram_pct:g}% of the closing price in the {side} direction."
    lines = [
        f"{title} · completed session {batch['asof']}",
        f"{len(buys)} {side} companies | {len(extreme)} Extreme {side} companies",
        description,
        "Windows include the latest completed session and use stored daily prices.",
        "",
    ]
    html = [
        "<html><body style='font-family:Arial,sans-serif;color:#172d29'>",
        f"<h1>QUANTORA strategy signals</h1><h2>{escape(title)}</h2>",
        f"<p>Completed session: <strong>{batch['asof']}</strong><br>"
        f"{len(buys)} {side} companies · {len(extreme)} Extreme {side} companies</p>",
        f"<p>{escape(description)}</p>",
        "<p>Windows include the latest completed session and use stored daily prices.</p>",
    ]
    for label, group in ((f"Extreme {side}", extreme), (side, buys)):
        lines.extend(
            [
                f"{label.upper()} ({len(group)})",
                "Company | Ticker | EMA crossover | MACD crossover | Close (INR)",
            ]
        )
        html.extend(
            [
                f"<h2>{label} ({len(group)})</h2>",
                "<table cellpadding='8' cellspacing='0' border='1' style='border-collapse:collapse;border-color:#d9e3df;width:100%'>"
                "<thead><tr><th>Company</th><th>Ticker</th><th>EMA crossover</th><th>MACD crossover</th><th>Close (INR)</th></tr></thead><tbody>",
            ]
        )
        for row in group:
            values = [
                row.get("company_name") or row["ticker"],
                row["ticker"],
                row["ema_crossover_date"] or "—",
                row["macd_crossover_date"] or "—",
                f"{row['close']:,.2f}",
            ]
            lines.append(" | ".join(values))
            html.append("<tr>" + "".join(f"<td>{escape(value)}</td>" for value in values) + "</tr>")
        if not group:
            lines.append("No matching companies.")
            html.append("<tr><td colspan='5'>No matching companies.</td></tr>")
        html.append("</tbody></table>")
        lines.append("")
    note = (
        "Every listed company has both crossovers within their individual windows and at least one crossover on this session."
        if config.signal_mode == "both_with_today"
        else f"Dates show the most recent observed crossover in the retained window; a date may fall outside that indicator's individual {side} window. Extreme {side} uses its own combined window."
    )
    lines.extend(
        [
            note,
            f"Indicators must still be {position} their comparison line."
            if config.require_above
            else f"Remaining {position} is not required.",
        ]
    )
    lines.extend(
        [
            "",
            "Rule-based research signals. Review candidates in your portfolio before recording trades.",
        ]
    )
    message.set_content("\n".join(lines))
    html.extend(
        [
            f"<p>{escape(note)}</p>",
            "<p>Rule-based research signals. Review candidates in your portfolio before recording trades.</p></body></html>",
        ]
    )
    message.add_alternative("".join(html), subtype="html")
    return message


def send_batch(conn, strategy, batch, recipient):
    """Caller holds the strategy row lock; deduplicate each session and recipient."""
    recipient = recipient.strip().lower()
    keys = [strategy["id"], strategy["revision"], batch["asof"], recipient]
    if conn.execute(
        """SELECT 1 FROM strategy_email_deliveries
        WHERE strategy_id=? AND revision=? AND asof=? AND recipient=?""",
        keys,
    ).scalar():
        return "already_sent"
    message = strategy_message(strategy, batch, recipient)
    try:
        deliver_message(message)
    except MailDeliveryError as exc:
        conn.execute(
            """UPDATE strategy_batches SET email_error=?
            WHERE strategy_id=? AND revision=? AND asof=?""",
            [str(exc), strategy["id"], strategy["revision"], batch["asof"]],
        )
        return "failed"
    conn.execute(
        """INSERT INTO strategy_email_deliveries(strategy_id,revision,asof,recipient)
        VALUES (?,?,?,?) ON CONFLICT DO NOTHING""",
        keys,
    )
    conn.execute(
        """UPDATE strategy_batches SET emailed_at=now(),email_error=NULL
        WHERE strategy_id=? AND revision=? AND asof=?""",
        [strategy["id"], strategy["revision"], batch["asof"]],
    )
    return "sent"


def send_scheduled_batch(conn, strategy, batch, recipient, sessions):
    recipients = strategy.get("daily_email_recipients")
    if recipients is None and not strategy.get("email_new_matches_only"):
        return send_batch(conn, strategy, batch, recipient)
    rows = batch["result"]["rows"]
    if not rows:
        return "no_new_matches"

    earlier = sessions[sessions < pd.Timestamp(batch["asof"])]
    if not len(earlier):
        return "awaiting_previous_session"
    prior = conn.execute(
        """SELECT result FROM strategy_batches WHERE strategy_id=? AND revision=? AND asof=?""",
        [strategy["id"], strategy["revision"], earlier[-1].date()],
    ).scalar()
    if prior is None:
        return "awaiting_previous_session"
    previous = {row["ticker"] for row in prior["rows"]}
    rows = [row for row in rows if row["ticker"] not in previous]
    if not rows:
        return "no_new_matches"
    alert = {**batch, "result": {**batch["result"], "rows": rows}}
    if recipients is None:
        return send_batch(conn, strategy, alert, recipient)

    outcomes = {address: send_batch(conn, strategy, alert, address) for address in recipients}
    failed = [address for address, status in outcomes.items() if status == "failed"]
    if failed:
        # A later success in this pass may have cleared an earlier recipient's error.
        conn.execute(
            """UPDATE strategy_batches SET email_error=? WHERE strategy_id=? AND revision=? AND asof=?""",
            ["Delivery failed for " + ", ".join(failed), strategy["id"], strategy["revision"], batch["asof"]],
        )
        return "failed"
    return "sent" if "sent" in outcomes.values() else "already_sent"


def capture_due(now=None):
    now = (now or datetime.now(IST)).astimezone(IST)
    with connect(read_only=True) as conn:
        ids = conn.execute("SELECT id FROM strategies WHERE enabled").scalars().all()
    if not ids:
        return {"checked": 0, "failed": 0}
    history = load_history()  # Fresh once per worker pass, shared across all accounts.
    checked = failed = 0
    for strategy_id in ids:
        try:
            with connect() as conn:
                strategy = (
                    conn.execute(
                        "SELECT * FROM strategies WHERE id=? AND enabled FOR UPDATE SKIP LOCKED",
                        [strategy_id],
                    )
                    .mappings()
                    .first()
                )
                if not strategy or now.time() < time(strategy["run_hour"], strategy["run_minute"]):
                    continue
                batch = capture(conn, strategy, history, now=now)
                # Do not email an old session again on holidays, or while today's ingestion is late.
                if batch and batch["asof"] == now.date() and strategy["email_enabled"]:
                    user = conn.execute(
                        "SELECT email,email_verified FROM users WHERE id=?", [strategy["user_id"]]
                    ).first()
                    if user and user.email_verified:
                        status = send_scheduled_batch(conn, strategy, batch, strategy["email_recipient"] or user.email,
                                                      history.close.index)
                        if status == "failed":
                            failed += 1
                checked += 1
        except Exception:
            failed += 1
            log.exception("Strategy scan failed for %s", strategy_id)
    return {"checked": checked, "failed": failed}
