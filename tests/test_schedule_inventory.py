import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from stock_agents.jobs import celery_app, queue, schedule_inventory as inventory


def test_dispatch_status_and_interval_phase_follow_the_latest_observation(tmp_path, monkeypatch):
    now = datetime(2026, 12, 9, 19, 0, tzinfo=inventory.TZ)
    (tmp_path / "pipeline-beat.log").write_text(
        "[2026-12-09 18:58:11,123: INFO/MainProcess] Scheduler: Sending due task recover-and-deliver (quantora.tick)\n"
    )
    cache = Mock()
    monkeypatch.setattr(inventory, "_redis", lambda _: cache)

    def recovery(at):
        cache.hgetall.return_value = {
            b"recover-and-deliver": json.dumps({"at": at.isoformat(), "status": "failure"}).encode()
        }
        return next(
            row for row in inventory.beat_tasks(now, tmp_path) if row["name"] == "Pipeline recovery"
        )

    earlier = recovery(now - timedelta(minutes=3))
    assert earlier["status"] == "Dispatched"
    assert earlier["next_run"] == now + timedelta(seconds=11)
    assert recovery(now - timedelta(seconds=10))["status"] == "failure"


def test_outcome_is_scoped_to_tagged_scheduler_jobs(monkeypatch):
    cache = Mock()
    monkeypatch.setattr(queue, "_redis", lambda _: cache)
    task = SimpleNamespace(request=SimpleNamespace(headers={}))
    celery_app.record_scheduled_outcome(task=task, state="SUCCESS", retval={})
    cache.hset.assert_not_called()
    task.request.headers["quantora_schedule"] = "daily-crossover-strategies"
    celery_app.record_scheduled_outcome(
        task=task, state="SUCCESS", retval={"checked": 3, "failed": 1}
    )
    key, entry, value = cache.hset.call_args.args
    assert (key, entry) == ("quantora:schedule-outcomes", "daily-crossover-strategies")
    assert json.loads(value)["status"] == "partial"
