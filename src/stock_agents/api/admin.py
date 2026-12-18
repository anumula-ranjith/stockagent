"""Authenticated operations portal API. Every endpoint requires an administrator."""
import csv
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from sqlalchemy import func, select, text, update
from starlette.concurrency import run_in_threadpool

from stock_agents.api.auth import AdminUser, Session, audit
from stock_agents.common.config import load_settings
from stock_agents.common.snapshot_cache import SnapshotCache
from stock_agents.jobs.pipeline_models import PipelineRun, PipelineSchedule
from stock_agents.jobs.pipeline_stages import coverage
from stock_agents.jobs.pipelines import (
    ACTIVE,
    PIPELINES,
    TZ,
    PipelineBusy,
    dispatch_pending,
    blocking_runs,
    latest_session,
    submit,
)
from stock_agents.jobs.queue import _redis, redis_url
from stock_agents.storage.postgres import AuditLog, Base, User

router = APIRouter(prefix="/admin", tags=["admin"])
quality_cache = SnapshotCache(ttl=30, max_age=60, capacity=4)


@router.get("/factor-coverage")
def factor_coverage(user: AdminUser):
    folder = load_settings().paths.log_dir / "price-coverage"
    reports = sorted(folder.glob("nifty500-factor-pending-????-??-??.csv"))
    if not reports:
        return {"session": None, "members": 0, "factors": []}
    with reports[-1].open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    return {
        "session": rows[0]["session"], "members": int(rows[0]["universe"]),
        "factors": [{"tab": r["tab"], "factor": r["factor"], "available": int(r["available"]),
                     "pending": r["pending_tickers"].split()} for r in rows],
    }


class AngelCodeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: SecretStr = Field(min_length=6, max_length=6)


@router.get("/angel-one")
async def angel_status(user: AdminUser):
    from stock_agents.sources.angel_session import connection_status
    return await run_in_threadpool(connection_status)


class CaptureCoverage(BaseModel):
    members: int | None = None
    priced: int | None = None
    missing: list[str] | None = None


class ScheduledPriceRun(CaptureCoverage):
    trade_date: date
    finished_at: datetime
    status: Literal["ok", "partial", "failed"]
    stocks_updated: int | None


class ScheduledPriceHistory(BaseModel):
    runs: list[ScheduledPriceRun]
    next_before: date | None


@router.get("/angel-one/scheduled-runs", response_model=ScheduledPriceHistory)
async def scheduled_price_history(user: AdminUser, session: Session, before: date | None = None):
    log = Base.metadata.tables["run_log"].c
    query = select(log.run_id, log.ended_at, log.status, log.rows_written, log.warnings).where(
        log.job == "angel_market", log.run_id.like("angel-market-%"),
        log.ended_at.is_not(None), log.status.in_(("ok", "partial", "failed")),
    )
    # The scheduler keys one final outcome per trading day by its ISO date.
    if before:
        query = query.where(log.run_id < f"angel-market-{before.isoformat()}")
    rows = (await session.execute(query.order_by(log.run_id.desc()).limit(11))).all()
    runs = []
    for row in rows[:10]:
        try:
            coverage = CaptureCoverage.model_validate_json(row.warnings or "{}")
        except ValidationError:
            coverage = CaptureCoverage()  # Older log entries may contain plain-text warnings.
        runs.append(ScheduledPriceRun(
            trade_date=date.fromisoformat(row.run_id.removeprefix("angel-market-")),
            finished_at=row.ended_at.replace(tzinfo=UTC), status=row.status,
            stocks_updated=row.rows_written,
            **coverage.model_dump(),
        ))
    return ScheduledPriceHistory(runs=runs, next_before=runs[-1].trade_date if len(rows) > 10 else None)


@router.post("/angel-one/connect")
async def angel_connect(body: AngelCodeInput, request: Request, user: AdminUser, session: Session):
    from stock_agents.sources.angel_one import AngelOneError
    from stock_agents.sources.angel_session import connect_code
    code = body.code.get_secret_value()
    if not code.isascii() or not code.isdigit():
        raise HTTPException(422,"Enter the current six-digit authenticator code")
    try:
        result = await run_in_threadpool(connect_code, code)
    except AngelOneError as exc:
        raise HTTPException(502,str(exc)) from None
    audit(session,request,user.id,"angel.connect",{})
    await session.commit()
    return result


class RunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pipeline: Literal["angel_live", "daily", "prices", "reference", "providers", "news", "scores", "validate"]
    trade_date: date | None = None
    idempotency_key: UUID


class ScheduleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class RoleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_admin: bool


class RetryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: UUID


def service_status():
    configured = load_settings()
    try:
        redis = _redis(redis_url())
        redis.ping()
        control = redis.get("quantora:control-heartbeat")
        worker = redis.get("quantora:pipeline-worker-heartbeat")
        return {"broker": True, "scheduler": bool(control), "worker": bool(worker),
                "scheduler_seen": control.decode() if control else None,
                "worker_seen": worker.decode() if worker else None,
                "eodhd_configured": bool(configured.env("EODHD_API_KEY")),
                "timezone": "Asia/Kolkata"}
    except Exception:
        return {"broker": False, "scheduler": False, "worker": False, "timezone": "Asia/Kolkata",
                "eodhd_configured": bool(configured.env("EODHD_API_KEY"))}


@router.get("/overview")
async def overview(user: AdminUser, session: Session):
    last = await session.scalar(select(PipelineRun).order_by(PipelineRun.created_at.desc()).limit(1))
    active = await session.scalar(select(func.count()).select_from(PipelineRun).where(blocking_runs()))
    return {"latest_session": latest_session(), "active_runs": active,
            "services": await run_in_threadpool(service_status),
            "latest_run": row_out(last) if last else None,
            "pipelines": {k: list(v) for k, v in PIPELINES.items()},
            "cache_note": "Market snapshots refresh in the background; open browser data may remain cached for up to five minutes."}


def row_out(row):
    return {column.name: getattr(row, column.name) for column in PipelineRun.__table__.columns}


@router.get("/runs")
async def runs(user: AdminUser, session: Session, pipeline: Literal["angel_live"] | None = None, offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100),
               status: Literal["queued", "running", "retrying", "success", "partial", "failed", "cancelled"] | None = None):
    query = select(PipelineRun)
    count = select(func.count()).select_from(PipelineRun)
    if pipeline:
        query = query.where(PipelineRun.pipeline == pipeline)
        count = count.where(PipelineRun.pipeline == pipeline)
    if status:
        query = query.where(PipelineRun.status == status)
        count = count.where(PipelineRun.status == status)
    values = (await session.scalars(query.order_by(PipelineRun.created_at.desc(), PipelineRun.id).offset(offset).limit(limit))).all()
    return {"total": await session.scalar(count), "items": [row_out(row) for row in values]}


@router.get("/runs/{run_id}")
async def run_detail(run_id: UUID, user: AdminUser, session: Session):
    row = await session.get(PipelineRun, str(run_id))
    if not row:
        raise HTTPException(404, "Pipeline run not found")
    return row_out(row)


@router.post("/runs", status_code=202)
async def run_pipeline(body: RunInput, request: Request, user: AdminUser, session: Session):
    try:
        day = body.trade_date or (datetime.now(TZ).date() if body.pipeline == "angel_live" else latest_session())
        result = await run_in_threadpool(submit, body.pipeline, day,
                                        f"manual:{user.id}:{body.idempotency_key}", user_id=user.id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except PipelineBusy as exc:
        raise HTTPException(409, str(exc)) from None
    audit(session, request, user.id, "pipeline.submit", {"run_id": result["id"], "pipeline": body.pipeline})
    await session.commit()
    await run_in_threadpool(dispatch_pending)
    return jsonable_encoder(result)


@router.post("/runs/{run_id}/cancel")
async def cancel(run_id: UUID, request: Request, user: AdminUser, session: Session):
    row = await session.scalar(select(PipelineRun).where(PipelineRun.id == str(run_id)).with_for_update())
    if not row:
        raise HTTPException(404, "Pipeline run not found")
    if row.status not in ACTIVE:
        raise HTTPException(409, "Only active runs can be cancelled")
    row.cancel_requested = True
    if row.status in ("queued", "retrying"):
        row.status, row.finished_at = "cancelled", datetime.now(UTC)
    audit(session, request, user.id, "pipeline.cancel", {"run_id": str(run_id)})
    await session.commit()
    return {"status": "cancellation_requested", "note": "Running stages finish safely; committed data is retained."}


@router.post("/runs/{run_id}/retry", status_code=202)
async def retry(run_id: UUID, body: RetryInput, request: Request, user: AdminUser, session: Session):
    row = await session.get(PipelineRun, str(run_id))
    if not row:
        raise HTTPException(404, "Pipeline run not found")
    if row.status not in ("failed", "partial", "cancelled"):
        raise HTTPException(409, "Only failed, partial or cancelled runs can be retried")
    try:
        result = await run_in_threadpool(submit, row.pipeline, row.trade_date, f"retry:{run_id}:{body.idempotency_key}",
                                        user_id=user.id, parent_id=str(run_id), trigger="retry")
    except (ValueError, PipelineBusy) as exc:
        raise HTTPException(409, str(exc)) from None
    audit(session, request, user.id, "pipeline.retry", {"parent_id": str(run_id), "run_id": result["id"]})
    await session.commit()
    await run_in_threadpool(dispatch_pending)
    return jsonable_encoder(result)


@router.get("/scheduled-tasks")
def scheduled_tasks(user: AdminUser):
    from stock_agents.jobs.schedule_inventory import schedule_inventory
    return schedule_inventory(user.id)


@router.get("/schedules")
async def schedules(user: AdminUser, session: Session):
    now = datetime.now(TZ)
    result = []
    for row in (await session.scalars(select(PipelineSchedule).order_by(PipelineSchedule.hour))).all():
        due = now.replace(hour=row.hour, minute=row.minute, second=0, microsecond=0)
        if due <= now:
            due += timedelta(days=1)
        result.append({"id": row.id, "label": row.label, "hour": row.hour, "minute": row.minute,
                       "enabled": row.enabled, "timezone": "Asia/Kolkata", "next_run": due if row.enabled else None})
    return result


@router.patch("/schedules/{schedule_id}")
async def set_schedule(schedule_id: Literal["morning", "evening"], body: ScheduleInput,
                       request: Request, user: AdminUser, session: Session):
    await session.execute(update(PipelineSchedule).where(PipelineSchedule.id == schedule_id).values(enabled=body.enabled))
    audit(session, request, user.id, "schedule." + schedule_id, body.model_dump())
    await session.commit()
    return {"enabled": body.enabled}


@router.get("/quality")
async def quality(user: AdminUser):
    day = latest_session()
    return await run_in_threadpool(quality_cache.get, day, lambda: coverage(day))


@router.get("/users")
async def users(user: AdminUser, session: Session, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    rows = (await session.execute(select(User.id, User.email, User.is_admin, User.email_verified, User.suspended, User.created_at)
                                  .order_by(User.created_at, User.id).offset(offset).limit(limit))).mappings().all()
    return {"total": await session.scalar(select(func.count()).select_from(User)), "items": [dict(row) for row in rows]}


@router.patch("/users/{user_id}/role")
async def role(user_id: UUID, body: RoleInput, request: Request, user: AdminUser, session: Session):
    await session.execute(text("SELECT pg_advisory_xact_lock(490122882)"))
    target = await session.get(User, str(user_id))
    if not target:
        raise HTTPException(404, "Account not found")
    if target.is_admin and not target.suspended and not body.is_admin:
        admins = await session.scalar(select(func.count()).select_from(User).where(User.is_admin.is_(True), User.suspended.is_(False)))
        if admins <= 1:
            raise HTTPException(409, "The final administrator cannot be demoted")
    target.is_admin = body.is_admin
    audit(session, request, user.id, "user.role", {"user_id": str(user_id), "is_admin": body.is_admin})
    await session.commit()
    return {"id": str(user_id), "is_admin": body.is_admin}


@router.get("/audit")
async def audit_history(user: AdminUser, session: Session, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    rows = (await session.execute(select(AuditLog.id, AuditLog.user_id, AuditLog.action, AuditLog.occurred_at)
                                  .order_by(AuditLog.occurred_at.desc(), AuditLog.id.desc()).offset(offset).limit(limit))).mappings().all()
    return {"items": [dict(row) for row in rows], "total": await session.scalar(select(func.count()).select_from(AuditLog))}

@router.get("/crossover-email")
async def crossover_email(user: AdminUser, session: Session):
    from stock_agents.jobs.crossover_email import QUANT, QUANT_START, RECIPIENTS
    from stock_agents.jobs.pipelines import market_calendar

    today = datetime.now(TZ).date()
    trading_days = await run_in_threadpool(market_calendar().valid_days, today - timedelta(days=31), today)
    rows = await session.execute(text("""
        WITH days AS (
            SELECT CAST(:latest AS date) AS trade_date
            UNION SELECT trade_date FROM public.crossover_email_delivery
            UNION SELECT trade_date FROM public.crossover_email_report
            UNION SELECT trade_date FROM public.angel_price_publication
            ORDER BY trade_date DESC LIMIT 30
        )
        SELECT days.trade_date, r.recipient, d.attempted_at, d.sent_at, d.detail, coalesce(p.paused,false) AS paused,
            (report.trade_date IS NOT NULL AND r.recipient=ANY(CAST(:recipients AS text[]))) AS archived,
            CASE WHEN d.status='sending' AND d.attempted_at < now()-interval '10 minutes'
                 THEN 'unknown' ELSE coalesce(d.status, 'pending') END AS status
        FROM days CROSS JOIN LATERAL (
            SELECT unnest(CAST(:recipients AS text[])) AS recipient
            UNION SELECT past.recipient FROM public.crossover_email_delivery past
            WHERE past.trade_date=days.trade_date
        ) r
        LEFT JOIN public.crossover_email_delivery d USING (trade_date, recipient)
        LEFT JOIN public.crossover_email_preference p ON p.recipient=r.recipient
        LEFT JOIN public.crossover_email_report report ON report.trade_date=days.trade_date
        WHERE r.recipient <> :quant OR days.trade_date >= :quant_start OR d.recipient IS NOT NULL
        ORDER BY days.trade_date DESC, r.recipient
    """), {"recipients": list(RECIPIENTS), "latest": trading_days[-1].date(),
           "quant": QUANT, "quant_start": QUANT_START})
    return [dict(row) for row in rows.mappings()]

class AccessAction(BaseModel):
    action: Literal["suspend", "reactivate", "signout"]


@router.post("/users/{user_id}/access")
async def account_access(user_id: UUID, body: AccessAction, request: Request, user: AdminUser, session: Session):
    from stock_agents.api.auth import auth_provider

    await session.execute(text("SELECT pg_advisory_xact_lock(490122882)"))
    target = await session.get(User, str(user_id), with_for_update=True)
    if not target:
        raise HTTPException(404, "Account not found")
    if body.action == "suspend" and str(user_id) == user.id:
        raise HTTPException(409, "You cannot suspend your own administrator account.")
    if body.action == "suspend" and target.is_admin and not target.suspended:
        count = await session.scalar(select(func.count()).select_from(User).where(
            User.is_admin.is_(True), User.suspended.is_(False)))
        if count <= 1:
            raise HTTPException(409, "The final active administrator cannot be suspended.")
    if body.action == "signout" and auth_provider() == "clerk":
        raise HTTPException(409, "Revoke sessions in the configured Clerk dashboard.")
    if body.action == "signout" or (body.action == "suspend" and not target.suspended):
        target.session_version += 1
    if body.action != "signout":
        target.suspended = body.action == "suspend"
    audit(session, request, user.id, "user." + body.action, {"user_id": str(user_id)})
    await session.commit()
    return {"action": body.action}


class RecipientPreference(BaseModel):
    recipient: str
    paused: bool


class RetryReport(BaseModel):
    recipient: str
    trade_date: date


def check_recipient(recipient):
    from stock_agents.jobs.crossover_email import RECIPIENTS
    if recipient not in RECIPIENTS:
        raise HTTPException(422, "Unknown daily crossover report recipient.")


@router.post("/crossover-email/preference")
async def report_preference(body: RecipientPreference, request: Request, user: AdminUser, session: Session):
    check_recipient(body.recipient)
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:recipient))"), {"recipient": body.recipient})
    await session.execute(text("""
        INSERT INTO public.crossover_email_preference VALUES (:recipient,:paused)
        ON CONFLICT (recipient) DO UPDATE SET paused=excluded.paused
    """), body.model_dump())
    audit(session, request, user.id, "crossover.pause" if body.paused else "crossover.resume", body.model_dump())
    await session.commit()
    return {"paused": body.paused}


@router.post("/crossover-email/retry")
async def retry_report(body: RetryReport, request: Request, user: AdminUser, session: Session):
    from stock_agents.jobs.crossover_email import dispatch
    from stock_agents.jobs.queue import sync_engine

    check_recipient(body.recipient)
    audit(session, request, user.id, "crossover.retry", body.model_dump(mode="json"))
    await session.commit()
    status = await run_in_threadpool(dispatch, sync_engine(), body.trade_date, body.recipient, retry_only=True)
    if status != "sent":
        errors = {"paused": "Resume emails for this recipient before retrying.",
                  "ineligible": "Only confirmed failed deliveries can be retried.",
                  "unavailable": "The original report is unavailable for this date.",
                  "failed": "The retry failed. Check the delivery details.",
                  "unknown": "Delivery could not be confirmed. Check with the mail provider before retrying."}
        raise HTTPException(409, errors.get(status, "A delivery is already in progress."))
    return {"status": status}

@router.get("/crossover-email/preferences")
async def report_preferences(user: AdminUser, session: Session):
    from stock_agents.jobs.crossover_email import RECIPIENTS
    rows = await session.execute(text("""
        SELECT r.recipient, coalesce(p.paused,false) AS paused
        FROM unnest(CAST(:recipients AS text[])) AS r(recipient)
        LEFT JOIN public.crossover_email_preference p USING (recipient)
        ORDER BY r.recipient
    """), {"recipients": list(RECIPIENTS)})
    return [dict(r) for r in rows.mappings()]

@router.get("/technical-strategies")
def technical_strategies_status(user: AdminUser):
    from stock_agents.api.strategy_quotes import feed_status
    return feed_status()


@router.post("/technical-strategies")
def refresh_technical_strategies(user: AdminUser):
    from stock_agents.api.strategy_quotes import feed_status, refresh
    refresh(manual=True)
    return feed_status()
