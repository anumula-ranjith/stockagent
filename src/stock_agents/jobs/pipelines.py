"""Durable, idempotent market-pipeline orchestration. Celery carries IDs only."""
import logging
from datetime import UTC, datetime, time, timedelta
from functools import lru_cache
from threading import Event, Thread
from uuid import uuid4
from zoneinfo import ZoneInfo

import pandas_market_calendars as calendars
from sqlalchemy import and_, case, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError

from stock_agents.common.config import load_settings
from stock_agents.jobs.pipeline_models import PipelineRun, PipelineSchedule
from stock_agents.jobs.queue import sync_engine

TZ = ZoneInfo("Asia/Kolkata")
ACTIVE = ("queued", "running", "retrying")
TERMINAL = ("success", "partial", "failed", "cancelled")
PIPELINE_LOCK = 490122880
SUBMIT_LOCK = 490122881
QUOTA_WAIT = "Awaiting EODHD quota reset"


def blocking_runs():
    return and_(PipelineRun.status.in_(ACTIVE), ~and_(PipelineRun.status == "retrying",
        PipelineRun.error.is_not(None), PipelineRun.error == QUOTA_WAIT,
        PipelineRun.next_attempt_at.is_not(None), PipelineRun.next_attempt_at > datetime.now(UTC)))


PIPELINES = {
    "angel_live": ("angel_quotes", "publish"),
    "daily": ("preflight", "reference", "eod", "providers", "insider", "short_selling", "news", "sentiment", "validate", "scores", "publish"),
    "prices": ("preflight", "eod", "validate", "scores", "publish"),
    "reference": ("preflight", "reference", "publish"),
    "providers": ("preflight", "providers", "insider", "short_selling", "publish"),
    "news": ("preflight", "news", "sentiment", "publish"),
    "scores": ("preflight", "validate", "scores", "publish"),
    "validate": ("preflight", "validate"),
}
class IncompleteStage(RuntimeError):
    """A completed request has not produced a complete usable stage."""


def require_complete(result):
    if not isinstance(result, dict):
        raise IncompleteStage("Stage returned no structured outcome")
    if result.get("status", "ok") not in ("ok", "success"):
        raise IncompleteStage("Stage has incomplete coverage")
    for key in ("errors", "failures", "vendor_errors", "missing", "missing_prices", "missing_adjusted",
                "missing_sectors", "invalid_prices", "unresolved", "pending", "unavailable", "unmatched_volume",
                "errors_count", "failures_count", "missing_count", "unresolved_count"):
        if result.get(key):
            raise IncompleteStage("Stage reports unresolved inputs")



@lru_cache(maxsize=1)
def market_calendar():
    return calendars.get_calendar(load_settings().market_calendar)


def latest_session(now=None):
    now = (now or datetime.now(UTC)).astimezone(TZ)
    last = now.date() if now.time() >= time(18, 30) else now.date() - timedelta(days=1)
    days = market_calendar().valid_days(last - timedelta(days=31), last)
    if days.empty:
        raise ValueError("No completed trading session found")
    return days[-1].date()


def due_slots(now, schedules):
    local = now.astimezone(TZ)
    slots = []
    for schedule in schedules:
        if not schedule["enabled"]:
            continue
        at = datetime.combine(local.date(), time(schedule["hour"], schedule["minute"]), TZ)
        if at > local:
            at -= timedelta(days=1)
        if local - at < timedelta(days=1):
            slots.append((f"{schedule['id']}:{at.date()}", latest_session(at)))
    return slots


class PipelineBusy(Exception):
    pass


def _verified_close_ready(day):
    """Allow a manual daily run before 18:30 only after the official archive audit."""
    now = datetime.now(TZ)
    if day != now.date():
        return False
    schedule = market_calendar().schedule(day, day)
    if schedule.empty or now < schedule.market_close.iloc[-1]:
        return False
    with sync_engine().connect() as conn:
        report = conn.scalar(text(
            "SELECT report FROM public.technical_coverage_reports WHERE session=:day"
        ), {"day": day})
    audit = (report or {}).get("history_status") or {}
    return (bool(report) and report.get("session") == day.isoformat()
            and audit.get("status") == "complete" and audit.get("latest_official_pending") == []
            and audit.get("members", 0) > 0 and audit["members"] == report.get("universe"))


def submit(pipeline, day, key, *, user_id=None, trigger="manual", parent_id=None):
    if pipeline not in PIPELINES:
        raise ValueError("Unsupported pipeline")
    if pipeline == "angel_live":
        if day != datetime.now(TZ).date():
            raise ValueError("Live quotes require today's India trading date")
    else:
        last = latest_session()
        if day < last - timedelta(days=31) or (day > last and not (
            pipeline == "daily" and trigger == "manual" and _verified_close_ready(day)
        )):
            raise ValueError("Choose a completed trading session within the last 31 days")
    if market_calendar().valid_days(day, day).empty:
        raise ValueError("Choose an NSE trading session")
    table = PipelineRun.__table__
    with sync_engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": SUBMIT_LOCK})
        previous = conn.execute(select(table).where(table.c.dedupe_key == key)).mappings().first()
        if previous:
            if previous["pipeline"] != pipeline or previous["trade_date"] != day:
                raise ValueError("Idempotency key was used with different inputs")
            return dict(previous)
        active = conn.scalar(select(table.c.id).where(blocking_runs()).limit(1))
        if active:
            raise PipelineBusy(f"Pipeline {active} is already active")
        run_id = str(uuid4())
        conn.execute(insert(table).values(id=run_id, pipeline=pipeline, trade_date=day,
            status="queued", trigger=trigger, dedupe_key=key, user_id=user_id,
            parent_id=parent_id, stages=[], attempt=0, cancel_requested=False))
        return dict(conn.execute(select(table).where(table.c.id == run_id)).mappings().one())


def set_run(run_id, **values):
    if values.get("status") in ("success", "partial", "failed", "retrying"):
        # Evaluate at the UPDATE's row lock, so an accepted cancellation cannot
        # be overwritten by completion or failure from an in-flight stage.
        cancelled = PipelineRun.cancel_requested.is_(True)
        values["status"] = case((cancelled, "cancelled"), else_=values["status"])
        values["finished_at"] = case((cancelled, datetime.now(UTC)), else_=values.get("finished_at"))
        next_attempt = values.get("next_attempt_at")
        values["next_attempt_at"] = case((cancelled, None), else_=next_attempt) if next_attempt else None
    with sync_engine().begin() as conn:
        conn.execute(update(PipelineRun).where(PipelineRun.id == run_id).values(**values))


def dispatch_pending():
    from stock_agents.jobs.celery_app import execute_pipeline
    table = PipelineRun.__table__
    now = datetime.now(UTC)
    # A stale delivery is resent. The worker's PostgreSQL lock makes redelivery safe.
    with sync_engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": SUBMIT_LOCK})
        rows = conn.execute(select(table).where(table.c.status.in_(ACTIVE))).mappings().all()
        for row in rows:
            if row["status"] == "running" and row["heartbeat_at"] and now - row["heartbeat_at"] < timedelta(minutes=3):
                continue
            if row["next_attempt_at"] and row["next_attempt_at"] > now:
                continue
            if row["dispatched_at"] and now - row["dispatched_at"] < timedelta(minutes=2):
                continue
            try:
                execute_pipeline.apply_async(args=[row["id"]], task_id=row["id"], queue="quantora-pipelines", retry=False)
            except Exception:
                # Durable row remains queued; safe text only, never broker credentials.
                conn.execute(update(table).where(table.c.id == row["id"]).values(error="Awaiting broker delivery; retrying automatically"))
            else:
                conn.execute(update(table).where(table.c.id == row["id"]).values(dispatched_at=now))


def tick():
    from stock_agents.jobs.queue import _redis, redis_url
    _redis(redis_url()).set("quantora:control-heartbeat", datetime.now(UTC).isoformat(), ex=180)
    dispatch_pending()
    with sync_engine().connect() as conn:
        schedules = conn.execute(select(PipelineSchedule.__table__)).mappings().all()
    for slot, day in due_slots(datetime.now(UTC), schedules):
        try:
            submit("daily", day, "schedule:" + slot, trigger="schedule")
        except PipelineBusy:
            continue
    dispatch_pending()


def _heartbeat(run_id, stopped):
    while not stopped.wait(15):
        try:
            set_run(run_id, heartbeat_at=datetime.now(UTC))
        except Exception:
            pass


def execute(run_id):
    from stock_agents.jobs.pipeline_stages import run_stage
    table = PipelineRun.__table__
    with sync_engine().connect() as lock:
        acquired = lock.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": PIPELINE_LOCK})
        lock.commit()
        if not acquired:
            return
        stopped = Event()
        try:
            row = lock.execute(select(table).where(table.c.id == run_id)).mappings().first()
            lock.commit()
            if not row or row["status"] in TERMINAL:
                return
            if row["cancel_requested"]:
                set_run(run_id, status="cancelled", finished_at=datetime.now(UTC))
                return
            if row["next_attempt_at"] and row["next_attempt_at"] > datetime.now(UTC):
                return
            attempt = row["attempt"] + 1
            if attempt > 3:
                set_run(run_id, status="failed", error="Worker recovery limit reached; retry manually", finished_at=datetime.now(UTC))
                return
            from stock_agents.storage.publication import prepare, dataset, promote
            try:
                candidate = prepare(sync_engine(), run_id, row['trade_date']) if row['pipeline']=='daily' else None
            except Exception:
                set_run(run_id,status="failed",error="Candidate creation failed; published data unchanged",finished_at=datetime.now(UTC))
                raise
            stages = list(row["stages"] or [])
            set_run(run_id, status="running", attempt=attempt, started_at=row["started_at"] or datetime.now(UTC),
                    heartbeat_at=datetime.now(UTC), error=None, next_attempt_at=None)
            heartbeat = Thread(target=_heartbeat, args=(run_id, stopped), daemon=True)
            heartbeat.start()
            for name in PIPELINES[row["pipeline"]]:
                if any(s["name"] == name and s["status"] == "success" for s in stages):
                    continue
                cancel = lock.scalar(select(table.c.cancel_requested).where(table.c.id == run_id))
                lock.commit()
                if cancel:
                    set_run(run_id, status="cancelled", finished_at=datetime.now(UTC), stages=stages)
                    return
                stages = [s for s in stages if s["name"] != name]
                stage = {"name": name, "status": "running", "started_at": datetime.now(UTC).isoformat(), "attempt": attempt}
                stages.append(stage)
                set_run(run_id, stages=stages)
                try:
                    with dataset(candidate):
                        if name == "publish" and candidate:
                            result={"status":"ok","candidate":candidate}
                        elif name == "angel_quotes":
                            def progress(snapshot):
                                stage["result"] = snapshot
                                set_run(run_id, stages=stages, heartbeat_at=datetime.now(UTC))
                            result = run_stage(name, row["trade_date"], progress=progress)
                        else:
                            result = run_stage(name, row["trade_date"])
                    stage["result"] = result
                    state = result.get("status", "ok")
                    if state == "awaiting_quota":
                        retry_at = datetime.fromisoformat(result["retry_at"])
                        if retry_at.tzinfo is None or retry_at <= datetime.now(UTC):
                            raise ValueError("Invalid quota retry time")
                        stage.update(status="retrying", result=result, finished_at=datetime.now(UTC).isoformat())
                        set_run(run_id, stages=stages, status="retrying", error=QUOTA_WAIT,
                            next_attempt_at=retry_at, finished_at=None, attempt=attempt-1)
                        return
                    if state in ("busy", "awaiting_exchange", "awaiting_data"):
                        raise RuntimeError("Source data is not ready or another writer is active")
                    require_complete(result)
                    stage.update(status="success", result=result)
                except Exception as exc:
                    logging.getLogger(__name__).error("Pipeline %s stage %s failed: %s sqlstate=%s",
                        run_id, name, type(exc).__name__, getattr(getattr(exc, "orig", None), "pgcode", None))
                    # Vendor payloads and exception messages can contain keys/SQL; expose type only.
                    stage.update(status="failed",
                                 error=f"{type(exc).__name__}: {name} did not complete; inspect stage result and source configuration")
                    retry = attempt < 3 and not isinstance(exc, (ValueError, TypeError, KeyError))
                    stage["finished_at"] = datetime.now(UTC).isoformat()
                    set_run(run_id, stages=stages, status="retrying" if retry else "failed",
                            error=stage["error"], next_attempt_at=datetime.now(UTC)+timedelta(minutes=5) if retry else None,
                            finished_at=None if retry else datetime.now(UTC))
                    return
                stage["finished_at"] = datetime.now(UTC).isoformat()
                set_run(run_id, stages=stages, heartbeat_at=datetime.now(UTC))
            status = "success"
            if candidate:
                try:
                    promote(sync_engine(), run_id, stages)
                except Exception:
                    set_run(run_id,status="failed",error="Atomic publication did not commit; previous release retained",finished_at=datetime.now(UTC))
                    raise
                try:
                    from stock_agents.jobs.queue import _redis, redis_url
                    _redis(redis_url()).incr("quantora:market-generation")
                except Exception:
                    logging.getLogger(__name__).warning("Publication committed; cache signal unavailable")
            else:
                set_run(run_id, status=status, stages=stages, finished_at=datetime.now(UTC))
        finally:
            stopped.set()
            lock.rollback()
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": PIPELINE_LOCK})
            lock.commit()
