"""Read-only inventory of Quantora schedules and their latest observable outcomes."""

import json
import os
import re
import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from celery.schedules import crontab
from redis.exceptions import RedisError

from stock_agents.common.config import load_settings
from stock_agents.common.snapshot_cache import SnapshotCache
from stock_agents.jobs.celery_app import app
from stock_agents.jobs.pipelines import TZ, market_calendar
from stock_agents.jobs.queue import _redis, redis_url
from stock_agents.storage.warehouse import connect

BEAT = {
    "company-directory-daily": (
        "Company directory",
        "Refresh the company directory used for news and filings.",
    ),
    "market-signals-universe": (
        "Market signals universe",
        "Sync the companies tracked for market signals.",
    ),
    "market-signals-morning": ("Morning market signals", "Refresh recent market signals."),
    "market-signals-evening": ("Evening market signals", "Refresh recent market signals."),
    "company-nse-filings": ("NSE filings", "Fetch recent company announcements from NSE."),
    "company-media-headlines": (
        "Media headlines",
        "Collect company headlines and refresh search and sentiment.",
    ),
    "recover-and-deliver": (
        "Pipeline recovery",
        "Dispatch due work and retry interrupted pipeline runs.",
    ),
    "daily-paper-portfolios": (
        "Paper portfolios",
        "Save due paper picks from published sessions. Today's picks become eligible at 18:30.",
    ),
    "daily-crossover-strategies": (
        "Saved strategy checks",
        "Run enabled strategies that have reached their scheduled time.",
    ),
}

WINDOWS = {
    "QUANTORA Angel One Market Data": "Capture provisional NSE prices after the close. The normal capture window is 16:00–16:30.",
    "QUANTORA Company News nse": "Run the Windows NSE company filings collector.",
    "QUANTORA Company News media": "Run the Windows company media collector.",
    "QUANTORA Pipeline Services": "Start the worker supervisor at logon and check it periodically.",
    "Stock Agents NSE Daily EOD": "Legacy Windows end-of-day price update.",
}

windows_cache = SnapshotCache(ttl=45, max_age=60, capacity=1)


def item(name, description, owner, schedule, next_run=None, last=None, status=None, enabled=True):
    return dict(
        name=name,
        description=description,
        owner=owner,
        schedule=schedule,
        next_run=next_run,
        last_run=last,
        status=status or "No run recorded",
        enabled=enabled,
    )


def next_clock(now, hour, minute):
    slot = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return slot if slot > now else slot + timedelta(days=1)


def database_tasks(db, user_id, now):
    rows = []
    for s in db.execute("""SELECT s.*,r.status,r.last_run FROM pipeline_schedules s
        LEFT JOIN LATERAL (SELECT status,coalesce(finished_at,started_at,created_at) AS last_run
        FROM pipeline_runs WHERE trigger='schedule' AND dedupe_key LIKE 'schedule:'||s.id||':%'
        ORDER BY created_at DESC LIMIT 1) r ON true ORDER BY hour,minute""").mappings():
        hour, minute = s["hour"], s["minute"]
        description = (
            "Catch up the latest completed NSE session."
            if s["id"] == "morning"
            else "Refresh prices, reference data, news and scores, then validate and publish the session."
        )
        rows.append(
            item(
                s["label"],
                description,
                "Pipeline",
                f"{hour:02}:{minute:02} daily",
                next_clock(now, hour, minute) if s["enabled"] else None,
                s["last_run"],
                s["status"],
                s["enabled"],
            )
        )
    for s in db.execute(
        """SELECT s.*,b.saved_at,b.email_error,b.emailed_at FROM strategies s
        LEFT JOIN LATERAL (SELECT saved_at,email_error,emailed_at FROM strategy_batches
        WHERE strategy_id=s.id AND revision=s.revision ORDER BY saved_at DESC LIMIT 1) b ON true
        WHERE user_id=? ORDER BY enabled DESC,name""",
        [user_id],
    ).mappings():
        hour, minute = s["run_hour"], s["run_minute"]
        desc = "Scan using your saved strategy settings."
        if s["email_enabled"]:
            desc += (
                " Email newly qualifying companies."
                if s["email_new_matches_only"]
                else " Email qualifying results."
            )
        # The worker checks strategies on quarter hours, including catch-up after the daily slot.
        slot = now.replace(second=0, microsecond=0) + timedelta(minutes=15 - now.minute % 15)
        threshold = slot.replace(hour=hour, minute=minute)
        if slot < threshold:
            slot = threshold + timedelta(minutes=(-minute) % 15)
        status = "Scan saved" if s["saved_at"] else None
        if s["email_error"]:
            status = "Email failed"
        elif s["emailed_at"]:
            status = "Email sent"
        row = item(
            s["name"],
            desc,
            "Your strategies",
            f"From {hour:02}:{minute:02} · every 15 min",
            slot if s["enabled"] else None,
            s["emailed_at"] or s["saved_at"],
            status,
            s["enabled"],
        )
        row["id"] = str(s["id"])
        rows.append(row)
    return rows


def beat_tasks(now, logs):
    dispatched = {}
    try:
        with (logs / "pipeline-beat.log").open("rb") as stream:
            stream.seek(max(0, stream.seek(0, 2) - 2_000_000))
            for stamp, name in re.findall(
                rb"\[([\d :-]+),\d+: INFO/[^\]]+\] Scheduler: Sending due task ([\w-]+)",
                stream.read(),
            ):
                if name.decode() in BEAT:
                    dispatched[name.decode()] = datetime.fromisoformat(stamp.decode()).replace(
                        tzinfo=TZ
                    )
    except FileNotFoundError:
        pass
    try:
        outcomes = {
            k.decode(): json.loads(v)
            for k, v in _redis(redis_url()).hgetall("quantora:schedule-outcomes").items()
        }
    except RedisError:
        outcomes = {}
    rows = []
    for key, (name, description) in BEAT.items():
        schedule = app.conf.beat_schedule[key]["schedule"]
        last = dispatched.get(key)
        if isinstance(schedule, crontab):
            slots = [next_clock(now, h, m) for h in schedule.hour for m in schedule.minute]
            due = min(slots)
            cadence = "Every 15 min" if len(slots) > 1 else f"{due:%H:%M} daily"
        else:
            seconds = int(schedule)
            cadence = f"Every {seconds // 60} min" if seconds % 60 == 0 else f"Every {seconds} sec"
            due = last + timedelta(seconds=seconds) if last else None
            if due and due <= now:
                due += timedelta(seconds=((now - due).total_seconds() // seconds + 1) * seconds)
        status = "Dispatched" if last else None
        if key in outcomes:
            finished = datetime.fromisoformat(outcomes[key]["at"])
            if last is None or finished >= last:
                last, status = finished, outcomes[key]["status"]
        rows.append(item(name, description, "App scheduler", cadence, due, last, status))
    return rows


def windows_tasks():
    if os.name != "nt":
        return []
    command = """
    $ErrorActionPreference='Stop'
    $tasks=Get-ScheduledTask -TaskName 'QUANTORA *','Stock Agents NSE Daily EOD'
    $rows=foreach($t in $tasks) {
      $i=Get-ScheduledTaskInfo -InputObject $t
      $trigger=$t.Triggers | Where-Object {$_.StartBoundary} | Select-Object -First 1
      $last=if($i.LastRunTime.Year -gt 2000){$i.LastRunTime.ToUniversalTime().ToString('o')}
      $next=if($t.State -ne 'Disabled' -and $i.NextRunTime -and $i.NextRunTime.Year -gt 2000){$i.NextRunTime.ToUniversalTime().ToString('o')}
      [pscustomobject]@{name=$t.TaskName;state="$($t.State)";code=$i.LastTaskResult;last=$last;next=$next;
        interval=$trigger.Repetition.Interval;duration=$trigger.Repetition.Duration;start=$trigger.StartBoundary}
    }
    ConvertTo-Json -InputObject @($rows) -Compress
    """
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=12,
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    rows = []
    for t in json.loads(result.stdout):
        if t["name"] not in WINDOWS:
            continue
        interval = re.fullmatch(r"PT(\d+)M", t["interval"] or "")
        cadence = f"Every {interval[1]} min" if interval else "Windows trigger"
        if t["duration"] and t["start"]:
            start = datetime.fromisoformat(t["start"]).astimezone(TZ)
            cadence += f" from {start:%H:%M} for {t['duration'].removeprefix('PT').lower()}"
        status = "Running" if t["state"] == "Running" else None
        if not status and t["last"]:
            status = "Completed" if t["code"] == 0 else f"Windows result {t['code']}"
        rows.append(
            item(
                t["name"],
                WINDOWS[t["name"]],
                "Windows",
                cadence,
                t["next"] if isinstance(t["next"], str) else None,
                t["last"] if isinstance(t["last"], str) else None,
                status,
                t["state"] != "Disabled",
            )
        )
    return rows


def capture_task(now, db, enabled):
    from scripts.refresh_angel_market import CAPTURE_AT

    last = db.execute("""SELECT status,ended_at FROM run_log WHERE job='angel_market'
        AND ended_at IS NOT NULL ORDER BY ended_at DESC LIMIT 1""").first()
    upcoming = market_calendar().schedule(now.date(), now.date() + timedelta(days=30))
    slots = []
    for session, close in upcoming.market_close.items():
        start = max(
            datetime.combine(session.date(), CAPTURE_AT, TZ), close.to_pydatetime().astimezone(TZ)
        )
        # The Windows trigger wakes every quarter hour. The capture window lasts 30 minutes.
        first = start + timedelta(minutes=(-start.minute) % 15)
        slots.extend(
            slot
            for slot in (first, first + timedelta(minutes=15))
            if now < slot < start + timedelta(minutes=30)
        )
    return item(
        "Angel One closing snapshot",
        "Save provisional prices after the NSE close. The second check can recover an incomplete capture.",
        "Price capture",
        f"{CAPTURE_AT:%H:%M} on trading days · 15 min retry",
        min(slots, default=None) if enabled else None,
        last[1].replace(tzinfo=UTC) if last else None,
        last[0] if last else None,
        enabled,
    )


def desktop_tasks(now, logs, db):
    # Read only the two project automations; prompts, recipients and other chats stay private.
    base = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
    path = base / "sqlite" / "codex.db"
    ids = ("quantora-post-close-prices-and-coverage", "f4d86363-e9e2-4312-a8a3-a68190931797")
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1) as local:
        records = local.execute(
            "SELECT id,status,rrule,next_run_at FROM automations WHERE id IN (?,?)", ids
        ).fetchall()
    rows = []
    for key, state, rule, actual_next in records:
        fields = dict(part.split("=", 1) for part in rule.removeprefix("RRULE:").split(";"))
        hours = sorted(map(int, fields["BYHOUR"].split(",")))
        minute = int(fields["BYMINUTE"])
        active = state.upper() == "ACTIVE"
        if key == ids[1]:
            from stock_agents.jobs.crossover_email import RECIPIENTS

            delivery = db.execute(
                """SELECT coalesce(sent_at,attempted_at),status FROM public.crossover_email_delivery
                WHERE recipient=ANY(?) ORDER BY attempted_at DESC NULLS LAST LIMIT 1""",
                [list(RECIPIENTS)],
            ).first()
            rows.append(
                item(
                    "Nifty 500 crossover email",
                    "Send the combined buy/sell report after the Angel One capture, including zero-match sessions. Later checks retry missed delivery.",
                    "Codex",
                    ", ".join(f"{h:02}:{minute:02}" for h in hours),
                    datetime.fromtimestamp(actual_next / 1000, TZ)
                    if active and actual_next
                    else None,
                    delivery[0] if delivery else None,
                    delivery[1] if delivery else None,
                    active,
                )
            )
            continue
        for h in hours:
            market = "us" if h < 12 else "india"
            name, desc = (
                (
                    "US closing prices",
                    "Refresh US closes and IPO histories; catch up Indian technical indicators.",
                )
                if market == "us"
                else (
                    "Official India closes and rankings",
                    "Import the final NSE closes. Refresh Nifty 500 factors, rankings and 25 technical indicators.",
                )
            )
            report = max((logs / "price-coverage").glob(f"{market}-????-??-??.json"), default=None)
            at = status = None
            if report:
                data = json.loads(report.read_text(encoding="utf-8-sig"))
                at = data.get("checked_at")
                status = (
                    "Price coverage partial"
                    if data.get("missing") or data.get("invalid")
                    else "Price coverage verified"
                )
            rows.append(
                item(
                    name,
                    desc,
                    "Codex",
                    f"{h:02}:{minute:02} daily",
                    next_clock(now, h, minute) if active else None,
                    at,
                    status,
                    active,
                )
            )
    return rows


def schedule_inventory(user_id):
    now = datetime.now(TZ)
    logs = load_settings().paths.log_dir
    warnings = []
    with connect(read_only=True) as db:
        rows = database_tasks(db, user_id, now)
        try:
            rows.extend(desktop_tasks(now, logs, db))
        except (sqlite3.Error, OSError, ValueError, KeyError):
            warnings.append("Codex schedule details are unavailable on this server.")
    rows.extend(beat_tasks(now, logs))
    try:
        windows = windows_cache.get("quantora", windows_tasks)
        rows.extend(windows)
        capture = next((s for s in windows if s["name"] == "QUANTORA Angel One Market Data"), None)
        if capture:
            with connect(read_only=True) as db:
                rows.append(capture_task(now, db, capture["enabled"]))
    except (OSError, subprocess.SubprocessError, ValueError):
        warnings.append("Windows Task Scheduler could not be read.")

    def next_time(row):
        at = row["next_run"]
        if isinstance(at, str):
            at = datetime.fromisoformat(at)
        return (not row["enabled"], at is None, at or now, row["name"])

    return {"tasks": sorted(rows, key=next_time), "as_of": now, "warnings": warnings}
