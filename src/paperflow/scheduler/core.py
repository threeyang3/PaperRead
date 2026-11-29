"""Core-owned scheduling with durable jobs and a Beijing wall clock."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from paperflow.security.artifacts import PermissionGuard
from paperflow.utils import atomic_json
from paperflow.zotero.store import state_root, standalone

if TYPE_CHECKING:
    from paperflow.workspace import Subscription, SubscriptionSettings

BEIJING = ZoneInfo("Asia/Shanghai")
PENDING_STATES = {"queued", "running", "cancellation-requested"}


def timestamp(value: object) -> datetime | None:
    try:
        date = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return date.replace(tzinfo=BEIJING) if date.tzinfo is None else date.astimezone(BEIJING)
    except (ValueError, TypeError):
        return None


def read_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path.name}")
    return value


def subscription_interval(value: object) -> int:
    if type(value) is not int or not 1 <= value <= 1440:
        raise ValueError("subscription interval must be an integer from 1 to 1440 minutes")
    return value


def read_standalone_config(root: Path) -> dict[str, Any]:
    from ruamel.yaml import YAML

    path = root / "config.yaml"
    config = YAML(typ="safe").load(path.read_text(encoding="utf-8")) if path.is_file() else None
    if config is None:
        return {}
    if not isinstance(config, dict):
        raise ValueError("expected a YAML mapping: config.yaml")
    return config


def standalone_subscription_sources(config: dict[str, Any]) -> list[dict[str, Any]]:
    sources = (config.get("subscriptions") or {}).get("sources") or []
    return [
        source for source in sources
        if isinstance(source, dict) and source.get("url") and source.get("enabled", True)
        and source.get("trust") != "disabled"
    ]


def vault_subscription_sources(settings: SubscriptionSettings) -> list[Subscription]:
    return [source for source in settings.sources if source.enabled and source.trust != "disabled"]


def last_scheduled_at(jobs: list[dict[str, Any]], kind: str, runtime_marker: object) -> datetime | None:
    dates = [timestamp(runtime_marker)]
    dates.extend(timestamp(job.get("created_at")) for job in jobs if job.get("kind") == kind)
    return max((date for date in dates if date is not None), default=None)


class CoreScheduler:
    def __init__(self, service: Any):
        self.service = service
        self.root = service.root
        self.status: dict[str, Any] = {"owner": "obsidian", "last_tick_at": None, "error": None}
        self._policy_failed = False

    @property
    def subscription_settings_path(self) -> Path:
        return state_root(self.root) / "subscription-schedule.json"

    def policy(self, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        if standalone(self.root):
            config = read_standalone_config(self.root)
            options = config.get("scheduler") or {}
            owner = "core" if options.get("enabled", False) else "obsidian"
            has_sources = bool(standalone_subscription_sources(config))
            automation_enabled = True
            source_enabled = True
            source_interval = options.get("subscription_interval_minutes", 60)
            policy = {"daily": False, "daily_time": "08:00", "inbox_minutes": 5,
                      "inbox_path": self.root / "inbox"}
        else:
            from paperflow.workspace import load_workspace_settings

            _, settings = load_workspace_settings(self.root)
            ui = read_object(self.root / ".obsidian/plugins/paperflow-automation/data.json")
            owner = settings.obsidian.scheduler_owner
            has_sources = bool(vault_subscription_sources(settings.subscriptions))
            automation_enabled = bool(ui.get("enabled", True))
            source_enabled = bool(ui.get("sourceSyncEnabled", True))
            source_interval = ui.get("sourceSyncIntervalMinutes", 60)
            inbox_minutes = int(ui.get("inboxIntervalMinutes", settings.obsidian.inbox_interval_minutes))
            if not 1 <= inbox_minutes <= 1440:
                raise ValueError("Inbox interval must be 1..1440 minutes")
            policy = {
                "daily": settings.obsidian.enable_daily_automation and automation_enabled,
                "daily_time": ui.get("dailyLocalTime", settings.obsidian.daily_local_time),
                "inbox_minutes": inbox_minutes,
                "inbox_path": self.root / settings.paths.inbox.root,
                "inbox_enabled": automation_enabled,
            }
        if owner == "core":
            if overrides is None:
                overrides = read_object(self.subscription_settings_path)
            source_enabled = overrides.get("enabled", source_enabled)
            source_minutes = (
                subscription_interval(overrides["interval_minutes"])
                if "interval_minutes" in overrides else subscription_interval(int(source_interval))
            )
            if type(source_enabled) is not bool:
                raise ValueError("enabled must be a boolean")
        else:
            source_minutes = subscription_interval(int(source_interval))
        policy.update(
            owner=owner,
            has_sources=has_sources,
            automation_enabled=automation_enabled,
            source_enabled=source_enabled,
            source_minutes=source_minutes,
            sources=automation_enabled and source_enabled and has_sources,
        )
        return policy

    def has_subscription_sources(self) -> bool:
        if standalone(self.root):
            return bool(standalone_subscription_sources(read_standalone_config(self.root)))
        from paperflow.workspace import load_workspace_settings

        _, settings = load_workspace_settings(self.root)
        return bool(vault_subscription_sources(settings.subscriptions))

    def update_subscription_policy(self, changes: dict[str, Any]) -> dict[str, Any]:
        if not changes or set(changes) - {"enabled", "interval_minutes"}:
            raise ValueError("provide enabled or interval_minutes")
        if "enabled" in changes and type(changes["enabled"]) is not bool:
            raise ValueError("enabled must be a boolean")
        if "interval_minutes" in changes:
            subscription_interval(changes["interval_minutes"])
        path = self.subscription_settings_path
        config = {**read_object(path), **changes}
        policy = self.policy(config)
        if policy["owner"] != "core":
            raise ValueError("Core does not own this schedule")
        PermissionGuard(self.root).authorize(path, "SYSTEM_MANAGED")
        atomic_json(path, config)
        if self._policy_failed:
            self.status["error"] = None
            self._policy_failed = False
        return policy

    def runtime(self) -> dict[str, Any]:
        if standalone(self.root):
            return {}
        return read_object(self.root / ".paperflow/runtime/plugin-state.json")

    def subscription_schedule(self, policy: dict[str, Any] | None = None) -> dict[str, Any]:
        policy = self.policy() if policy is None else policy
        history = self.history()
        jobs = [job for job in history if job.get("kind") == "subscription-sync"]
        running = any(job.get("status") in PENDING_STATES for job in jobs)
        runtime_error = None
        try:
            runtime = self.runtime()
        except (OSError, ValueError) as exc:
            runtime = {}
            runtime_error = str(exc)
        last_sync_at = timestamp(runtime.get("lastSourceSyncAt"))
        marker_code = runtime.get("lastSourceSyncExitCode")
        last_status = ("completed" if marker_code == 0 else "failed") if last_sync_at and marker_code is not None else None
        last_error = None
        latest_finish = None
        for job in jobs:
            if job.get("status") in PENDING_STATES:
                continue
            finished = timestamp(
                job.get("finished_at") or job.get("updated_at") or job.get("created_at")
            )
            if finished is None:
                continue
            finish_key = (finished, str(job.get("created_at") or ""), str(job.get("job_id") or ""))
            if latest_finish is not None and finish_key <= latest_finish:
                continue
            latest_finish = finish_key
            # The vault marker is written just before the durable job is
            # finalized; the journal uses second precision for that finish.
            if last_sync_at is None or finished >= last_sync_at.replace(microsecond=0):
                last_sync_at = finished
                last_status = job.get("status")
                last_error = job.get("error")
        active = (policy["owner"] == "core" and policy["sources"]
                  and self.service.accepting_jobs and runtime_error is None)
        next_sync_at = None
        if active and not any(job.get("status") in PENDING_STATES for job in history):
            now = datetime.now(BEIJING)
            scheduled_at = last_scheduled_at(jobs, "subscription-sync", runtime.get("lastSourceSyncAt"))
            next_sync_at = max(now, scheduled_at + timedelta(minutes=policy["source_minutes"])) if scheduled_at else now
        return {
            "ok": True,
            "owner": "none" if policy["owner"] != "core" and standalone(self.root) else policy["owner"],
            "enabled": policy["source_enabled"],
            "active": active,
            "automation_enabled": policy["automation_enabled"],
            "interval_minutes": policy["source_minutes"],
            "has_sources": policy["has_sources"],
            "running": running,
            "last_sync_at": last_sync_at.isoformat() if last_sync_at is not None else None,
            "next_sync_at": next_sync_at.isoformat() if next_sync_at is not None else None,
            "last_status": last_status,
            "error": runtime_error or (None if self._policy_failed else self.status.get("error")) or last_error,
        }

    def history(self, kind: str | None = None) -> list[dict[str, Any]]:
        jobs = []
        pattern = f"zotero-{kind}-*.json" if kind else "*.json"
        for path in (state_root(self.root) / "jobs").glob(pattern):
            try:
                job = read_object(path)
            except (OSError, ValueError):
                continue
            if kind is None or job.get("kind") == kind:
                jobs.append(job)
        return jobs

    def tick(self, now: datetime | None = None) -> dict[str, Any]:
        now = (now or datetime.now(BEIJING)).astimezone(BEIJING)
        with self.service.job_state_lock:
            try:
                self._policy_failed = True
                policy = self.policy()
                self._policy_failed = False
                self.status.update(owner=policy["owner"], last_tick_at=now.isoformat(), error=None)
                if policy["owner"] != "core" or not self.service.accepting_jobs:
                    return self.status
                jobs = self.history()
                runtime = self.runtime()
                if any(j.get("status") in PENDING_STATES for j in jobs):
                    return self.status
                last_daily = [timestamp(runtime.get("lastDailyAt"))]
                last_daily += [timestamp(j.get("created_at")) for j in jobs if j.get("kind") == "daily"]
                today_done = any(d and d.date() == now.date() for d in last_daily)
                hour, minute = map(int, policy["daily_time"].split(":"))
                if not 0 <= hour <= 23 or not 0 <= minute <= 59:
                    raise ValueError("daily time must be HH:MM")
                kind = ""
                if policy["daily"] and now.hour * 60 + now.minute >= hour * 60 + minute and not today_done:
                    kind = "daily"
                else:
                    for candidate, interval, enabled, runtime_key in [
                        ("subscription-sync", policy["source_minutes"], policy["sources"], "lastSourceSyncAt"),
                        ("inbox", policy["inbox_minutes"], policy.get("inbox_enabled", True) and not standalone(self.root) and any(policy["inbox_path"].glob("*.md")), "lastInboxAt"),
                    ]:
                        last = last_scheduled_at(jobs, candidate, runtime.get(runtime_key))
                        if enabled and (last is None or now - last >= timedelta(minutes=interval)):
                            kind = candidate
                            break
                if kind:
                    result = self.service.enqueue_scheduled(kind, trigger=f"core-scheduler:{kind}:{now.date().isoformat()}")
                    self.status["last_job_id"] = result["job_id"]
            except Exception as exc:
                self.status["error"] = str(exc)
            return self.status
