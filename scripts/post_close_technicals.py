"""Backfill Nifty 500 candles and publish the dated dashboard indicator report."""

import argparse
import json
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import text

from stock_agents.common.config import load_settings
from stock_agents.jobs.pipelines import TZ, market_calendar
from stock_agents.jobs.queue import sync_engine
from stock_agents.sources.nse import EODNotReady, NSEClient


RUN_LOCK = 490123009
DAY = timedelta(days=1)


def final_archive_exists(day):
    client = NSEClient()
    try:
        return bool(client.bhavcopy(day))
    except EODNotReady:
        return False
    finally:
        client.close()


def due_sessions(now, saved, requested=None, *, has_archive=final_archive_exists):
    """Recover missed sessions. A final NSE archive also identifies special sessions."""
    today = now.astimezone(TZ).date()
    if requested and requested > today:
        raise ValueError("Choose a completed NSE session")
    end = requested or today
    start = requested or min(saved, default=today - timedelta(days=21))
    schedule = market_calendar().schedule(start, end)
    closed = {stamp.date() for stamp, close in schedule.market_close.items() if close <= now}
    regular = {stamp.date() for stamp in schedule.index}
    if requested:
        if requested in closed or (requested not in regular and has_archive(requested)):
            return [requested]
        raise ValueError("NSE has not closed or published an off-calendar session on this date")

    if not saved:
        # On installation start with the latest completed session, including special weekends.
        start = max(closed, default=start)
        closed = {day for day in closed if day >= start}
    # Discover newly published off-calendar files on catch-up, including delayed weekend files.
    probe = max(start, min(max(saved, default=start), today - timedelta(days=7)))
    while probe <= end:
        if probe not in regular and probe not in saved and has_archive(probe):
            closed.add(probe)
        probe += DAY
    if not saved:
        return [max(closed)] if closed else []
    closed.update(day for day, state in saved.items() if state != "complete" and day <= end)
    return sorted(day for day in closed if saved.get(day) != "complete")


def refresh_session(day, folder):
    from stock_agents.ingest.nifty_history_backfill import refresh_history
    from stock_agents.jobs.technical_coverage import refresh_technical_coverage

    history = refresh_history(day, folder)
    if history["status"] not in ("complete", "partial"):
        raise RuntimeError("History backfill did not finish")
    report = refresh_technical_coverage(day, history_status=history)
    if report["status"] != "ok" or report["indicators"] != 25 or report["session"] != day.isoformat():
        raise RuntimeError("Indicator publication did not finish")
    return {
        "session": str(day),
        "universe": report["universe"],
        "indicators": report["indicators"],
        "complete": report["complete"],
        "pending_values": report["pending_values"],
        "history_status": history["status"],
        "retry_needed": history["retry_needed"],
    }


def run(requested=None):
    folder = load_settings().paths.log_dir / "price-coverage"
    with sync_engine().connect() as conn:
        if not conn.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": RUN_LOCK}):
            raise RuntimeError("Another NSE indicator refresh is running")
        try:
            saved = dict(conn.execute(text("""
                SELECT session, CASE WHEN report->'history_status'->>'retry_needed' = 'false'
                                     THEN 'complete' ELSE report->'history_status'->>'status' END
                FROM public.technical_coverage_reports ORDER BY session
            """)).all())
            conn.commit()
            probe_errors = []

            def check_archive(day):
                try:
                    return final_archive_exists(day)
                except Exception as exc:
                    # A delayed special-session file should not block an already known regular close.
                    probe_errors.append({"session": str(day), "source": "NSE archive", "error": type(exc).__name__})
                    return False

            days = due_sessions(datetime.now(UTC), saved, requested, has_archive=check_archive)
            exit_code = 1 if probe_errors else 0
            for error in probe_errors:
                print(json.dumps(error), flush=True)
            for day in days:
                try:
                    result = refresh_session(day, folder)
                except Exception as exc:
                    # Keep processing newer sessions. Provider exceptions may include authenticated URLs.
                    if requested:
                        raise RuntimeError(f"{day} indicator refresh failed ({type(exc).__name__})") from None
                    print(json.dumps({"session": str(day), "status": "failed", "error": type(exc).__name__}), flush=True)
                    exit_code = 1
                    continue
                print(json.dumps(result), flush=True)
                if exit_code == 0 and result["retry_needed"]:
                    exit_code = 2
            if not days and not probe_errors:
                print("No NSE close is due for an indicator refresh.", flush=True)
            return exit_code
        finally:
            conn.rollback()
            conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": RUN_LOCK})
            conn.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, help="Explicitly reprocess one closed NSE session")
    code = run(parser.parse_args().date)
    if code in (0, 2):
        from stock_agents.ingest.nse_stocks import refresh
        try:
            refresh()
        except Exception as exc:
            print(f"NSE stock directory refresh failed ({type(exc).__name__})")
            return 2
    return code


if __name__ == "__main__":
    raise SystemExit(main())
