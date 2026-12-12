from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from paperflow.scheduler.core import BEIJING, CoreScheduler
from paperflow.zotero.core_service import PaperFlowCoreService
from paperflow.zotero.store import state_root


def configured(tmp_path: Path, monkeypatch):
    service = PaperFlowCoreService(tmp_path, port=0)
    scheduler = service.scheduler
    policy = dict(owner="core", daily=True, daily_time="08:00", inbox_minutes=5,
                  source_minutes=60, sources=False, inbox_path=tmp_path / "inbox")
    monkeypatch.setattr(scheduler, "policy", lambda: policy)
    return service, scheduler, policy


def test_daily_catchup_survives_scheduler_restart(tmp_path, monkeypatch):
    service, scheduler, policy = configured(tmp_path, monkeypatch)
    scheduler.tick(datetime(2026, 10, 12, 7, 59, tzinfo=BEIJING))
    assert not service.list_jobs()["jobs"]
    scheduler.tick(datetime(2026, 10, 12, 8, 30, tzinfo=BEIJING))
    job = service.list_jobs()["jobs"][0]
    assert job["kind"] == "daily"
    # A failed attempt is visible and explicitly retryable; never loop each tick.
    path = state_root(tmp_path) / "jobs" / f'{job["job_id"]}.json'
    job.update(status="failed", created_at="2026-10-12T00:30:00+00:00")
    path.write_text(json.dumps(job), encoding="utf-8")
    restarted = CoreScheduler(service)
    monkeypatch.setattr(restarted, "policy", lambda: policy)
    restarted.tick(datetime(2026, 10, 12, 23, 0, tzinfo=BEIJING))
    assert len(service.list_jobs()["jobs"]) == 1
    restarted.tick(datetime(2026, 10, 13, 8, 0, tzinfo=BEIJING))
    assert len(service.list_jobs()["jobs"]) == 2


def test_active_job_and_obsidian_ownership_prevent_duplicate(tmp_path, monkeypatch):
    service, scheduler, policy = configured(tmp_path, monkeypatch)
    policy["owner"] = "obsidian"
    now = datetime(2026, 10, 12, 9, 0, tzinfo=BEIJING)
    scheduler.tick(now)
    assert not service.list_jobs()["jobs"]
    policy["owner"] = "core"
    service.enqueue_scheduled("inbox", trigger="test")
    scheduler.tick(now)
    assert len(service.list_jobs()["jobs"]) == 1


def test_invalid_time_does_not_enqueue(tmp_path, monkeypatch):
    service, scheduler, policy = configured(tmp_path, monkeypatch)
    policy["daily_time"] = "25:10"
    assert "HH:MM" in scheduler.tick()["error"]
    assert not service.list_jobs()["jobs"]


def test_unrecoverable_job_copies_do_not_block_daily_schedule(tmp_path, monkeypatch):
    service, scheduler, _ = configured(tmp_path, monkeypatch)
    jobs = state_root(tmp_path) / "jobs"
    jobs.mkdir(parents=True)
    stale = {"kind": "daily", "status": "queued"}
    (jobs / "missing-id.json").write_text(json.dumps(stale), encoding="utf-8")
    (jobs / "conflict.json").write_text(
        json.dumps({**stale, "job_id": "zotero-daily-old"}), encoding="utf-8"
    )
    scheduler.tick(datetime(2026, 10, 12, 9, 0, tzinfo=BEIJING))
    assert len(scheduler.history()) == 1
    assert scheduler.history()[0]["job_id"] == scheduler.status["last_job_id"]


def test_subscription_interval_and_empty_inbox(tmp_path, monkeypatch):
    service, scheduler, policy = configured(tmp_path, monkeypatch)
    policy.update(daily=False, sources=False)
    now = datetime(2026, 10, 12, 9, 0, tzinfo=BEIJING)
    scheduler.tick(now)
    assert not service.list_jobs()["jobs"]
    policy["sources"] = True
    calls = []
    monkeypatch.setattr(service, "enqueue_scheduled", lambda kind, **kw: calls.append(kind) or {"job_id": "test"})
    job_root = state_root(tmp_path) / "jobs"
    job_root.mkdir(parents=True, exist_ok=True)
    (job_root / "recent.json").write_text(json.dumps({"kind": "subscription-sync", "status": "completed",
                                                     "created_at": "2026-10-12T00:30:00Z"}), encoding="utf-8")
    scheduler.tick(now)
    assert calls == []
    scheduler.tick(datetime(2026, 10, 12, 9, 31, tzinfo=BEIJING))
    assert calls == ["subscription-sync"]


def test_existing_obsidian_daily_marker_prevents_same_day_catchup(tmp_path, monkeypatch):
    service, scheduler, policy = configured(tmp_path, monkeypatch)
    monkeypatch.setattr("paperflow.scheduler.core.standalone", lambda root: False)
    runtime = tmp_path / ".paperflow/runtime/plugin-state.json"
    runtime.parent.mkdir(parents=True)
    runtime.write_text(json.dumps({"lastDailyAt": "2026-10-12T00:05:00Z"}), encoding="utf-8")
    scheduler.tick(datetime(2026, 10, 12, 9, 0, tzinfo=BEIJING))
    assert not service.list_jobs()["jobs"]


def test_daily_worker_persists_partial_failure_and_runtime_marker(tmp_path, monkeypatch):
    service, _, _ = configured(tmp_path, monkeypatch)
    workspace = tmp_path / ".paperflow/workspace.yaml"
    workspace.parent.mkdir(parents=True, exist_ok=True)
    workspace.write_text("workspace_name: test", encoding="utf-8")
    monkeypatch.setattr("paperflow.config.load_config", lambda root: object())
    monkeypatch.setattr("paperflow.pipeline.daily.run_daily", lambda cfg: {"stats": {"failed": 1}, "errors": ["network unavailable"]})
    queued = service.enqueue_scheduled("daily", trigger="test")
    service._run_job(service.job(queued["job_id"]))
    assert service.job(queued["job_id"])["status"] == "failed"
    runtime = json.loads((tmp_path / ".paperflow/runtime/plugin-state.json").read_text(encoding="utf-8"))
    assert runtime["lastDailyExitCode"] == 1
    assert runtime["lastDailyDate"]


def test_core_respects_existing_ui_automation_times(tmp_path, monkeypatch):
    from types import SimpleNamespace
    service = PaperFlowCoreService(tmp_path, port=0)
    options = SimpleNamespace(scheduler_owner="core", enable_daily_automation=True,
                              daily_local_time="08:00", inbox_interval_minutes=5)
    settings = SimpleNamespace(obsidian=options, subscriptions=SimpleNamespace(sources=[]),
                               paths=SimpleNamespace(inbox=SimpleNamespace(root="50 Inbox/Requests")))
    monkeypatch.setattr("paperflow.workspace.load_workspace_settings", lambda root: (root, settings))
    path = tmp_path / ".obsidian/plugins/paperflow-automation/data.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"dailyLocalTime": "10:30", "inboxIntervalMinutes": 15,
                                "enabled": False}), encoding="utf-8")
    policy = service.scheduler.policy()
    assert policy["daily_time"] == "10:30" and policy["inbox_minutes"] == 15
    assert not policy["daily"] and not policy["sources"] and not policy["inbox_enabled"]


def vault_subscription(tmp_path: Path) -> Path:
    workspace = tmp_path / ".paperflow/workspace.yaml"
    workspace.parent.mkdir()
    workspace.write_text(
        "obsidian:\n"
        "  scheduler_owner: core\n"
        "  enable_daily_automation: false\n"
        "subscriptions:\n"
        "  sources:\n"
        "    - name: test-feed\n"
        "      url: https://github.com/example/feed.git\n",
        encoding="utf-8",
    )
    plugin = tmp_path / ".obsidian/plugins/paperflow-automation/data.json"
    plugin.parent.mkdir(parents=True)
    plugin.write_text(
        '{"sourceSyncEnabled": true, "sourceSyncIntervalMinutes": 45}',
        encoding="utf-8",
    )
    return plugin


def test_subscription_controls_persist_without_modifying_obsidian(tmp_path):
    plugin = vault_subscription(tmp_path)
    original = plugin.read_bytes()
    service = PaperFlowCoreService(tmp_path, port=0)
    assert service.subscription_schedule()["interval_minutes"] == 45
    assert service.subscription_schedule()["active"]

    service.update_subscription_schedule({"enabled": False})
    status = service.update_subscription_schedule({"interval_minutes": 20})
    assert status["interval_minutes"] == 20
    assert not status["active"] and not status["enabled"]
    assert status["next_sync_at"] is None
    with pytest.raises(ValueError, match="integer"):
        service.update_subscription_schedule({"interval_minutes": True})
    with pytest.raises(ValueError, match="boolean"):
        service.update_subscription_schedule({"enabled": 1})
    with pytest.raises(ValueError, match="provide"):
        service.update_subscription_schedule({"unknown": False})

    restarted = PaperFlowCoreService(tmp_path, port=0)
    restarted.scheduler.tick(datetime.now(BEIJING))
    assert not restarted.list_jobs()["jobs"]
    assert restarted.subscription_schedule()["interval_minutes"] == 20
    assert not restarted.subscription_schedule()["enabled"]

    queued = restarted.sync_subscriptions_now()
    assert restarted.sync_subscriptions_now()["job_id"] == queued["job_id"]
    assert len(restarted.list_jobs()["jobs"]) == 1
    assert restarted.subscription_schedule()["running"]
    assert plugin.read_bytes() == original


def test_subscription_next_run_uses_same_time_as_tick(tmp_path):
    vault_subscription(tmp_path)
    service = PaperFlowCoreService(tmp_path, port=0)
    now = datetime.now(BEIJING).replace(microsecond=0)
    last_sync = now - timedelta(minutes=5)
    runtime = tmp_path / ".paperflow/runtime/plugin-state.json"
    runtime.parent.mkdir()
    runtime.write_text(
        json.dumps({"lastSourceSyncAt": last_sync.isoformat(), "lastSourceSyncExitCode": 0}),
        encoding="utf-8",
    )
    expected = now + timedelta(minutes=15)
    status = service.update_subscription_schedule({"interval_minutes": 20})
    assert status["last_sync_at"] == last_sync.isoformat()
    assert status["last_status"] == "completed"
    assert status["next_sync_at"] == expected.isoformat()
    service.scheduler.tick(expected - timedelta(seconds=1))
    assert not service.list_jobs()["jobs"]
    service.scheduler.tick(expected)
    job = service.list_jobs()["jobs"][0]
    assert service.sync_subscriptions_now()["job_id"] == job["job_id"]
    assert len(service.list_jobs()["jobs"]) == 1


def test_next_subscription_run_waits_for_other_core_work(tmp_path):
    vault_subscription(tmp_path)
    service = PaperFlowCoreService(tmp_path, port=0)
    inbox = service.enqueue_scheduled("inbox", trigger="test")

    status = service.subscription_schedule()
    assert status["active"] and not status["running"]
    assert status["next_sync_at"] is None

    service.cancel_job(inbox["job_id"])
    assert service.subscription_schedule()["next_sync_at"]


def test_manual_sync_does_not_depend_on_automatic_policy(tmp_path):
    plugin = vault_subscription(tmp_path)
    plugin.write_text('{"inboxIntervalMinutes": 0}', encoding="utf-8")
    service = PaperFlowCoreService(tmp_path, port=0)

    assert "Inbox interval" in service.scheduler.tick()["error"]
    queued = service.sync_subscriptions_now()
    job_id = queued["job_id"]
    service._update_job_state(job_id, status="running")
    service.cancel_job(job_id)

    repeated = service.sync_subscriptions_now()
    assert repeated["job_id"] == job_id
    assert repeated["status"] == "cancellation-requested"
    assert len(service.list_jobs()["jobs"]) == 1


def test_replacing_invalid_legacy_interval_clears_scheduler_error(tmp_path):
    plugin = vault_subscription(tmp_path)
    plugin.write_text('{"sourceSyncIntervalMinutes": 2000}', encoding="utf-8")
    service = PaperFlowCoreService(tmp_path, port=0)
    assert "subscription interval" in service.scheduler.tick()["error"]
    status = service.update_subscription_schedule({"interval_minutes": 15})
    assert status["active"] and status["error"] is None
    assert service.scheduler.status["error"] is None


def test_standalone_subscription_controls_preserve_owner_and_require_source(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    config = tmp_path / "config.yaml"
    settings = "scheduler:\n  enabled: true\n  subscription_interval_minutes: 30\n"
    settings += (
        "subscriptions:\n"
        "  sources:\n"
        "    - name: disabled-source\n"
        "      url: https://disabled.invalid/feed\n"
        "      enabled: false\n"
        "    - name: disabled-trust\n"
        "      url: https://untrusted.invalid/feed\n"
        "      trust: disabled\n"
    )
    config.write_text(settings, encoding="utf-8")
    service = PaperFlowCoreService(tmp_path, port=0)
    status = service.subscription_schedule()
    assert status["owner"] == "core"
    assert status["interval_minutes"] == 30
    assert not status["has_sources"] and not status["active"]
    with pytest.raises(ValueError, match="no enabled subscription sources"):
        service.sync_subscriptions_now()

    config.write_text(
        settings + "    - name: enabled\n      url: https://enabled.invalid/feed\n"
        "    - name: empty\n      url: https://empty.invalid/feed\n      capabilities: []\n",
        encoding="utf-8",
    )
    calls = []
    monkeypatch.setattr(
        "paperflow.zotero.standalone_sync.sync_core_feed",
        lambda root, *, name, capabilities, **kwargs: calls.append((name, capabilities)) or {"name": name},
    )
    queued = service.sync_subscriptions_now()
    service._run_job(service.job(queued["job_id"]))
    assert calls == [("enabled", ["raw", "ai"]), ("empty", [])]
    assert service.job(queued["job_id"])["status"] == "completed"

    config.write_text("scheduler:\n  enabled: false\n", encoding="utf-8")
    assert service.subscription_schedule()["owner"] == "none"
    with pytest.raises(ValueError, match="does not own"):
        service.update_subscription_schedule({"enabled": True})
    assert not service.scheduler.subscription_settings_path.exists()
