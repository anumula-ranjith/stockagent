"""Account-owned crossover strategies and portfolio research candidates."""

import json
from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from stock_agents.api.auth import CurrentUser
from stock_agents.api.screener import cached_history, load_history
from stock_agents.common.strategy_mail import selected_signals_message
from stock_agents.common.config import load_settings
from stock_agents.common.mail import MailDeliveryError, deliver_message
from stock_agents.engine.daily_picks import TRADED, closed_through
from stock_agents.engine.strategies import (
    StrategyConfig,
    capture,
    scan,
    send_batch,
    through,
)
from stock_agents.storage.warehouse import connect

router = APIRouter(prefix="/strategies", tags=["strategies"])
HISTOGRAM_STRATEGIES = {"buy": "Crossover Buy + Histogram", "sell": "Crossover Sell + Histogram"}
BUILTIN_NAMES = {"Crossover Buy Signal", "Crossover Sell Signal", *HISTOGRAM_STRATEGIES.values()}


class StrategyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    config: StrategyConfig = Field(default_factory=StrategyConfig)
    enabled: bool = True
    email_enabled: bool = False
    email_recipient: EmailStr | None = Field(None, max_length=320)
    run_hour: int = Field(19, ge=16, le=23)
    run_minute: int = Field(0, ge=0, le=59)
    portfolio_id: UUID | None = None
    portfolio_signal: str = Field("extreme_buy", pattern="^(buy|extreme_buy)$")


class StrategyEmail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient: EmailStr | None = Field(None, max_length=320)


class DailyAlertRecipients(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipients: list[EmailStr]


def owned(conn, strategy_id, user, *, lock=False):
    row = (
        conn.execute(
            "SELECT * FROM strategies WHERE id=? AND user_id=?" + (" FOR UPDATE" if lock else ""),
            [str(strategy_id), user.id],
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, "Strategy not found")
    return row


def shared_strategy(conn, strategy_id, user):
    row = conn.execute("SELECT revision,user_id FROM strategies WHERE id=?",
                       [str(strategy_id)]).mappings().first()
    if row is None:
        raise HTTPException(404, "Strategy not found")
    return row


def strategy_listing(row, user):
    row = {**row, "is_custom": row["name"] not in BUILTIN_NAMES}
    if str(row["user_id"]) == str(user.id):
        return {**row, "can_edit": True}
    fields = ("id", "name", "is_custom", "config", "enabled", "revision", "asof", "matches", "saved_at")
    return {**{key: row.get(key) for key in fields}, "can_edit": False}


def validate_destination(conn, body, user):
    if (
        body.portfolio_id
        and not conn.execute(
            "SELECT 1 FROM portfolio_accounts WHERE id=? AND user_id=?",
            [str(body.portfolio_id), user.id],
        ).scalar()
    ):
        raise HTTPException(404, "Portfolio not found")
    if body.email_enabled and not user.email_verified:
        raise HTTPException(422, "Verify your account email before enabling strategy emails")


def company_names(conn, result):
    names = dict(conn.execute("SELECT ticker,company_name FROM company_reference").all())
    return {
        **result,
        "rows": [{**r, "company_name": names.get(r["ticker"])} for r in result["rows"]],
        **(
            {
                "ranked_universe": [
                    {**r, "company_name": names.get(r["ticker"])} for r in result["ranked_universe"]
                ]
            }
            if "ranked_universe" in result
            else {}
        ),
    }


@router.get("")
def list_strategies(user: CurrentUser):
    with connect(read_only=True) as conn:
        rows = (
            conn.execute(
                """SELECT s.*, b.asof,b.emailed_at,b.email_error,b.saved_at,
            jsonb_array_length(b.result->'rows') AS matches
            FROM strategies s LEFT JOIN LATERAL (
                SELECT * FROM strategy_batches WHERE strategy_id=s.id AND revision=s.revision
                ORDER BY asof DESC LIMIT 1) b ON true
            WHERE (s.name=ANY(?) AND s.id=(
                SELECT first_copy.id FROM strategies first_copy
                WHERE first_copy.name=s.name ORDER BY first_copy.id LIMIT 1
            )) OR (NOT (s.name=ANY(?)) AND s.config->>'top_combined' IS NULL)
            ORDER BY s.name,s.id""", [sorted(BUILTIN_NAMES), sorted(BUILTIN_NAMES)],
            )
            .mappings()
            .all()
        )
    settings = load_settings()
    return {
        "strategies": [strategy_listing(r, user) for r in rows],
        "email_recipient": user.email,
        "email_ready": bool(settings.env("EMAIL") and settings.env("EMAIL_PASSWORD")),
    }


@router.put("/{strategy_id}/daily-alert-recipients")
def save_daily_alert_recipients(strategy_id: UUID, body: DailyAlertRecipients, user: CurrentUser):
    recipients = list(dict.fromkeys(address.lower() for address in body.recipients))
    with connect() as conn:
        owned(conn, strategy_id, user, lock=True)
        if recipients and not user.email_verified:
            raise HTTPException(422, "Verify your account email before enabling strategy emails")
        conn.execute(
            """UPDATE strategies SET daily_email_recipients=CAST(? AS varchar(320)[]),
               email_enabled=?, email_new_matches_only=true WHERE id=? AND user_id=?""",
            [recipients, bool(recipients), str(strategy_id), user.id],
        )
    return {"recipients": recipients, "email_enabled": bool(recipients)}


@router.get("/crossover-backtest")
def crossover_backtest(
    _user: CurrentUser, start: date | None = None, end: date | None = None,
    stop_pct: float = 4, target_pct: float = 12,
    compare_stop: float = 4, compare_target: float = 12,
):
    from stock_agents.api.strategy_quotes import refresh, strategy_history
    from stock_agents.engine.crossover_backtest import replay, validate_levels

    try:
        validate_levels(stop_pct, target_pct)
        validate_levels(compare_stop, compare_target)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    with connect(read_only=True) as conn:
        configs = []
        for side in ("Buy", "Sell"):
            row = conn.execute(
                "SELECT config FROM strategies WHERE name=? ORDER BY id LIMIT 1",
                [f"Crossover {side} Signal"],
            ).mappings().first()
            if not row:
                raise HTTPException(503, f"Crossover {side} Signal is unavailable.")
            configs.append(StrategyConfig.model_validate(row["config"]))
    if end is None:
        refresh()
    history, quote = strategy_history(cached_history())
    if not quote:
        history = through(history, closed_through())
    try:
        result = replay(history, *configs, start=start, end=end, stop_pct=stop_pct,
                        target_pct=target_pct, compare=(compare_stop, compare_target))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if quote and result["end"] == quote["trade_date"]:
        result["provisional_at"] = quote["captured_at"]
    return result


@router.post("/preview")
def preview(body: StrategyConfig, _user: CurrentUser, asof: date | None = None):
    from stock_agents.api.strategy_quotes import feed_status, refresh, strategy_history
    if body.top_combined is not None:
        raise HTTPException(422, "Strategy scans use technical indicators across the selected universe.")
    if asof is None:
        refresh()
    last_completed = closed_through()
    history, capture = strategy_history(cached_history()) if asof is None or asof >= last_completed else (None, None)
    if capture and (asof is None or asof == capture["trade_date"]):
        pass  # Use the chart candle for the requested session.
    elif asof is None:
        history = through(history, last_completed)
    else:
        capture = None
        if asof > last_completed:
            raise HTTPException(422, "Choose a completed trading session.")
        history = load_history(asof=asof)
        if history.close.empty or history.close.index[-1].date() != asof:
            raise HTTPException(404, f"No completed price session is available for {asof}.")
        # The selected session satisfies "today only" relative to this historical run.
        if body.screen.session_scope == "today":
            body = body.model_copy(update={"screen": body.screen.model_copy(update={"session_scope": "latest"})})
    with connect(read_only=True) as conn:
        try:
            result = scan(conn, history, body)
            if asof is None:
                warning = feed_status()["detail"]
                if warning:
                    result["quote_warning"] = warning + " Showing the latest available prices."
            if capture:
                result["provisional"] = True
                result["captured_at"] = capture["captured_at"].isoformat()
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        return company_names(conn, result)


@router.post("")
def create_strategy(body: StrategyInput, user: CurrentUser):
    if body.config.signal_mode != "custom_screen":
        raise HTTPException(409, "Choose an existing strategy or create a custom screener strategy.")
    validate_custom(body)
    with connect() as conn:
        validate_destination(conn, body, user)
        row = conn.execute("""INSERT INTO strategies
            (user_id,name,config,revision,enabled,email_enabled,run_hour,run_minute,portfolio_id,portfolio_signal,email_recipient)
            VALUES (?,?,CAST(? AS jsonb),?,?,?,?,?,?,?,?) RETURNING *""",
            [user.id, body.name, body.config.model_dump_json(), body.config.fingerprint(), body.enabled,
             body.email_enabled, body.run_hour, body.run_minute, str(body.portfolio_id) if body.portfolio_id else None,
             body.portfolio_signal, body.email_recipient]).mappings().one()
        return strategy_listing(row, user)


def validate_custom(body):
    if (body.name.casefold() in {name.casefold() for name in BUILTIN_NAMES}
            or body.config.signal_mode != "custom_screen" or body.config.top_combined is not None
            or body.config.min_histogram_pct is not None):
        raise HTTPException(422, "Use a custom name and screener-only settings.")


@router.post("/histogram-{direction}")
def create_histogram_strategy(direction: Literal["buy", "sell"], user: CurrentUser):
    name = HISTOGRAM_STRATEGIES[direction]
    source_name = f"Crossover {direction.title()} Signal"
    with connect() as conn:
        # Lock the shared base strategy so concurrent first opens create one variant.
        source = conn.execute("""SELECT user_id,config,run_hour,run_minute FROM strategies
            WHERE name=? ORDER BY id LIMIT 1 FOR UPDATE""", [source_name]).mappings().first()
        if not source:
            raise HTTPException(404, f"The shared {source_name} is unavailable.")
        existing = conn.execute("SELECT * FROM strategies WHERE name=? ORDER BY id LIMIT 1",
                                [name]).mappings().first()
        if existing:
            return strategy_listing(existing, user)
        config = StrategyConfig.model_validate({**source["config"], "min_histogram_pct": 0.10})
        row = conn.execute("""INSERT INTO strategies(user_id,name,config,revision,run_hour,run_minute)
            VALUES (?,?,CAST(? AS jsonb),?,?,?) RETURNING *""", [str(source["user_id"]), name,
            config.model_dump_json(),config.fingerprint(),source["run_hour"],source["run_minute"]]).mappings().one()
        return strategy_listing(row, user)


@router.put("/{strategy_id}")
def update_strategy(strategy_id: UUID, body: StrategyInput, user: CurrentUser):
    with connect() as conn:
        current = owned(conn, strategy_id, user, lock=True)
        direction = {"Crossover Buy Signal": "buy", "Crossover Sell Signal": "sell",
                     **{name: side for side, name in HISTOGRAM_STRATEGIES.items()}}.get(current["name"])
        if current["config"].get("signal_mode") == "custom_screen":
            validate_custom(body)
        elif (body.config.signal_mode == "custom_screen" or body.name != current["name"] or body.config.direction != direction
                or body.config.screen.index_code != "NIFTY500" or body.config.top_combined is not None):
            raise HTTPException(422, "Use the saved Buy or Sell direction and the full Nifty 500 universe.")
        if (body.config.min_histogram_pct is not None) != (current["name"] in HISTOGRAM_STRATEGIES.values()):
            raise HTTPException(422, "A minimum histogram percentage belongs to a Crossover + Histogram strategy only.")
        validate_destination(conn, body, user)
        row = (
            conn.execute(
                """UPDATE strategies SET name=?,config=CAST(? AS jsonb),revision=?,enabled=?,
            email_enabled=?,run_hour=?,run_minute=?,portfolio_id=?,portfolio_signal=?,email_recipient=?
            WHERE id=? AND user_id=? RETURNING *""",
                [
                    body.name,
                    body.config.model_dump_json(),
                    body.config.fingerprint(),
                    body.enabled,
                    body.email_enabled,
                    body.run_hour,
                    body.run_minute,
                    str(body.portfolio_id) if body.portfolio_id else None,
                    body.portfolio_signal,
                    str(body.email_recipient).lower() if body.email_recipient else None,
                    str(strategy_id),
                    user.id,
                ],
            )
            .mappings()
            .one()
        )
        return dict(row)


@router.get("/portfolio/{portfolio_id}")
def portfolio_candidates(portfolio_id: UUID, user: CurrentUser):
    with connect(read_only=True) as conn:
        if not conn.execute(
            "SELECT 1 FROM portfolio_accounts WHERE id=? AND user_id=?",
            [str(portfolio_id), user.id],
        ).scalar():
            raise HTTPException(404, "Portfolio not found")
        rows = (
            conn.execute(
                """SELECT c.*,s.name AS strategy_name,
            c.asof=(SELECT max(b.asof) FROM strategy_batches b
                WHERE b.strategy_id=s.id AND b.revision=s.revision)
                AND c.revision=s.revision AND s.enabled AND s.portfolio_id=c.portfolio_id AS current
            FROM strategy_candidates c JOIN strategies s ON s.id=c.strategy_id
            WHERE c.portfolio_id=? AND s.user_id=?
            ORDER BY c.asof DESC,c.ticker LIMIT 500""",
                [str(portfolio_id), user.id],
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]


@router.post("/{strategy_id}/run")
def run_strategy(strategy_id: UUID, user: CurrentUser, asof: date | None = None, revision: str | None = None):
    from stock_agents.api.strategy_quotes import strategy_history
    _, capture_now = strategy_history(cached_history())
    if capture_now and asof in (None, capture_now["trade_date"]):
        with connect(read_only=True) as conn:
            strategy = owned(conn, strategy_id, user)
            if revision is not None and revision != strategy["revision"]:
                raise HTTPException(409, "Strategy settings changed. Run the range again.")
        latest = preview(StrategyConfig.model_validate(strategy["config"]), user, asof)
        if latest.get("provisional"):
            return {"asof": latest["asof"], "revision": None, "result": latest}
    if asof is not None:
        with connect(read_only=True) as conn:
            strategy = owned(conn, strategy_id, user)
            if revision is not None and revision != strategy["revision"]:
                raise HTTPException(409, "Strategy settings changed. Run the range again.")
            params = [str(strategy_id), strategy["revision"], asof]
            batch = conn.execute(
                "SELECT * FROM strategy_batches WHERE strategy_id=? AND revision=? AND asof=?", params
            ).mappings().first()
            if batch:
                values = dict(batch) if str(strategy["user_id"]) == str(user.id) else {
                key: batch[key] for key in ("revision", "asof", "saved_at")
            }
            return {**values, "result": company_names(conn, batch["result"])}
        config = StrategyConfig.model_validate(strategy["config"])
        result = preview(config, user, asof=asof)
        with connect() as conn:
            current = owned(conn, strategy_id, user, lock=True)
            if current["revision"] != strategy["revision"]:
                raise HTTPException(409, "Strategy settings changed. Run the date again.")
            conn.execute(
                """INSERT INTO strategy_batches(strategy_id,revision,asof,config,result)
                VALUES (?,?,?,CAST(? AS jsonb),CAST(? AS jsonb)) ON CONFLICT DO NOTHING""",
                [*params, config.model_dump_json(), json.dumps(jsonable_encoder(result))],
            )
            return dict(conn.execute(
                "SELECT * FROM strategy_batches WHERE strategy_id=? AND revision=? AND asof=?", params
            ).mappings().one())
    # Load before locking; holding the lock serializes snapshot capture and delivery.
    history = cached_history()
    with connect() as conn:
        strategy = owned(conn, strategy_id, user, lock=True)
        try:
            batch = capture(conn, strategy, history)
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        if not batch:
            raise HTTPException(409, "No completed price sessions are available")
        return {**dict(batch), "revision": strategy["revision"], "result": company_names(conn, batch["result"])}


@router.get("/{strategy_id}/history")
def strategy_history(
    strategy_id: UUID, user: CurrentUser, asof: date | None = None, revision: str | None = None
):
    with connect(read_only=True) as conn:
        strategy = shared_strategy(conn, strategy_id, user)
        if asof:
            batch = (
                conn.execute(
                    """SELECT * FROM strategy_batches
                WHERE strategy_id=? AND revision=? AND asof=?""",
                    [str(strategy_id), revision or strategy["revision"], asof],
                )
                .mappings()
                .first()
            )
            if not batch:
                raise HTTPException(404, "Saved scan not found")
            values = dict(batch) if str(strategy["user_id"]) == str(user.id) else {
                key: batch[key] for key in ("revision", "asof", "saved_at")
            }
            return {**values, "result": company_names(conn, batch["result"])}
        rows = (
            conn.execute(
                """SELECT revision,asof,saved_at,emailed_at,email_error,
            jsonb_array_length(result->'rows') AS matches FROM strategy_batches
            WHERE strategy_id=? ORDER BY asof DESC,saved_at DESC LIMIT 100""",
                [str(strategy_id)],
            )
            .mappings()
            .all()
        )
        if str(strategy["user_id"]) != str(user.id):
            return [{key: r[key] for key in ("revision", "asof", "saved_at", "matches")} for r in rows]
        return [dict(r) for r in rows]


@router.get("/{strategy_id}/sessions")
def range_sessions(strategy_id: UUID, user: CurrentUser, from_date: date, to_date: date):
    if from_date > to_date or to_date > closed_through():
        raise HTTPException(422, "Choose an ordered range ending on or before the latest completed day.")
    with connect(read_only=True) as conn:
        strategy = owned(conn, strategy_id, user)
        saved = set(conn.execute(
            """SELECT asof FROM strategy_batches WHERE strategy_id=? AND revision=?
            AND asof BETWEEN ? AND ?""", [str(strategy_id), strategy["revision"], from_date, to_date],
        ).scalars())
        observed = set(conn.execute(
            f"""SELECT DISTINCT p.date FROM prices_daily p WHERE p.date BETWEEN ? AND ?
            AND p.known_date<=p.date AND {TRADED}""", [from_date, to_date],
        ).scalars())
    return {"revision": strategy["revision"], "saved": len(saved), "pending": sorted(observed - saved)}


@router.get("/{strategy_id}/crossovers")
def crossover_history(strategy_id: UUID, user: CurrentUser, before: date | None = None,
                      from_date: date | None = None, to_date: date | None = None):
    with connect(read_only=True) as conn:
        strategy = shared_strategy(conn, strategy_id, user)
        # Page by matching session so a busy session is never split across pages.
        batches = conn.execute(
            """SELECT asof,result->'rows' FROM strategy_batches
            WHERE strategy_id=? AND revision=? AND jsonb_array_length(result->'rows')>0
            AND (CAST(? AS date) IS NULL OR asof<?)
            AND (CAST(? AS date) IS NULL OR asof>=?) AND (CAST(? AS date) IS NULL OR asof<=?)
            ORDER BY asof DESC LIMIT 11""",
            [str(strategy_id), strategy["revision"], before, before, from_date, from_date, to_date, to_date],
        ).all()
        rows = [
            {"asof": day, **{key: match.get(key) for key in (
                "ticker", "company_name", "signal", "ema_crossover_date", "macd_crossover_date"
            )}}
            for day, matches in batches[:10] for match in matches
        ]
        return {"rows": rows, "before": batches[9][0] if len(batches) > 10 else None}


class SignalSelection(BaseModel):
    asof: date
    ticker: str = Field(min_length=1, max_length=64)


class ResultAction(BaseModel):
    action: Literal["email", "preview", "watchlist", "portfolio"]
    revision: str = Field(min_length=1, max_length=64)
    rows: list[SignalSelection] = Field(min_length=1)
    recipient: EmailStr | None = None
    destination: UUID | None = None


@router.post("/{strategy_id}/actions")
def act_on_results(strategy_id: UUID, body: ResultAction, user: CurrentUser):
    requested = {(row.asof, row.ticker) for row in body.rows}
    with connect() as conn:
        strategy = owned(conn, strategy_id, user)
        batches = conn.execute(
            """SELECT asof,result->'rows' FROM strategy_batches
            WHERE strategy_id=? AND revision=? AND asof=ANY(?) ORDER BY asof DESC""",
            [str(strategy_id), body.revision, sorted({day for day, _ in requested})],
        ).all()
        matches = [(day, row) for day, rows in batches for row in rows if (day, row["ticker"]) in requested]
        if len(matches) != len(requested):
            raise HTTPException(409, "The selected rows do not match this saved scan.")
        if body.action in ("preview", "email"):
            if body.action == "email" and not user.email_verified:
                raise HTTPException(422, "Verify your email before sending strategy results.")
            recipient = body.recipient or strategy["email_recipient"] or user.email
            message = selected_signals_message(strategy["name"], matches, recipient)
            if body.action == "preview":
                return {"subject": str(message["Subject"]), "html": message.get_body(("html",)).get_content()}
        else:
            if not body.destination:
                raise HTTPException(422, "Choose a destination.")
            destination = str(body.destination)
            table = "watchlists" if body.action == "watchlist" else "portfolio_accounts"
            if not conn.execute(f"SELECT id FROM {table} WHERE id=? AND user_id=? FOR UPDATE",
                                [destination, user.id]).scalar():
                raise HTTPException(404, "Destination not found.")
            if body.action == "watchlist":
                tickers = sorted({row["ticker"] for _, row in matches})
                conn.executemany("INSERT INTO watchlist_items(watchlist_id,ticker) VALUES (?,?) ON CONFLICT DO NOTHING",
                                 [(destination, ticker) for ticker in tickers])
                return {"message": f"Watchlist updated for {len(tickers)} companies."}
            conn.executemany(
                """INSERT INTO strategy_candidates(portfolio_id,strategy_id,revision,asof,ticker,signal,details)
                VALUES (?,?,?,?,?,?,CAST(? AS jsonb)) ON CONFLICT (portfolio_id,strategy_id,revision,asof,ticker)
                DO UPDATE SET details=EXCLUDED.details""",
                [(destination, str(strategy_id), body.revision, day, row["ticker"], row["signal"],
                  json.dumps({**row, "added_by_user": True})) for day, row in matches],
            )
            return {"message": f"Added {len(matches)} signals to portfolio candidates."}
    try:
        deliver_message(message)
    except MailDeliveryError as exc:
        raise HTTPException(503, "Email could not be sent. Try again later.") from exc
    return {"message": f"Sent {len(matches)} signals to {recipient}."}


@router.post("/{strategy_id}/email")
def email_strategy(strategy_id: UUID, user: CurrentUser, body: StrategyEmail | None = None):
    if not user.email_verified:
        raise HTTPException(422, "Verify your email first")
    with connect() as conn:
        strategy = owned(conn, strategy_id, user, lock=True)
        batch = (
            conn.execute(
                """SELECT * FROM strategy_batches WHERE strategy_id=? AND revision=?
            ORDER BY asof DESC LIMIT 1""",
                [str(strategy_id), strategy["revision"]],
            )
            .mappings()
            .first()
        )
        if not batch:
            raise HTTPException(409, "Run and save this strategy before emailing")
        enriched = {**dict(batch), "result": company_names(conn, batch["result"])}
        recipient = str(
            (body.recipient if body else None) or strategy["email_recipient"] or user.email
        ).lower()
        status = send_batch(conn, strategy, enriched, recipient)
    # Commit the failure so the user can inspect and retry it.
    if status == "failed":
        raise HTTPException(503, "Email delivery failed. Check sender settings and retry.")
    return {"status": status, "recipient": recipient}
