from __future__ import annotations

import logging

from paperflow.scheduler.tray import _TrayModel, _schedule_status


class _Service:
    def __init__(self, root):
        self.root = root
        self.updates = []
        self.sync_calls = 0
        self.exit_calls = 0
        self.sync_result = {"ok": True, "status": "queued"}

    def update_subscription_schedule(self, update):
        self.updates.append(update)
        return {"ok": True}

    def request_exit(self):
        self.exit_calls += 1

    def sync_subscriptions_now(self):
        self.sync_calls += 1
        return self.sync_result


def _schedule(**updates):
    return {
        "ok": True,
        "owner": "core",
        "enabled": True,
        "active": True,
        "automation_enabled": True,
        "has_sources": True,
        "running": False,
        "interval_minutes": 60,
        **updates,
    }


def _entries(model, schedule):
    return {entry.label: entry for entry in model.menu(schedule) if entry.label}


def test_tray_displays_beijing_schedule_and_error(tmp_path):
    service = _Service(tmp_path)
    model = _TrayModel(service, logging.getLogger(__name__), request_exit=service.request_exit)
    state = _schedule(
        interval_minutes=75,
        last_sync_at="2026-11-23T16:05:00Z",
        next_sync_at="2026-11-24T01:20:00+08:00",
        error="无法读取订阅源",
    )

    entries = _entries(model, state)
    assert "上次同步 · 2026-11-24 00:05" in entries
    assert "下次同步 · 2026-11-24 01:20" in entries
    assert "时间为北京时间" in entries
    assert "错误 · 无法读取订阅源" in entries
    assert "75 分钟（当前）" in entries
    assert "有错误" in model.tooltip(state)


def test_tray_actions_preserve_manual_sync_when_paused(tmp_path):
    service = _Service(tmp_path)
    model = _TrayModel(service, logging.getLogger(__name__), request_exit=service.request_exit)

    active = _schedule()
    entries = _entries(model, active)
    assert entries["60 分钟"].checked
    model.perform(entries["暂停自动同步"].command, active)
    model.perform(entries["30 分钟"].command, active)

    paused = _schedule(enabled=False, active=False)
    entries = _entries(model, paused)
    assert entries["立即同步"].enabled
    model.perform(entries["立即同步"].command, paused)
    assert "已提交同步请求" in model.tooltip(paused)
    model.perform(entries["恢复自动同步"].command, paused)

    assert service.updates == [
        {"enabled": False}, {"interval_minutes": 30}, {"enabled": True}
    ]
    assert service.sync_calls == 1


def test_tray_honors_owner_sources_and_running_state(tmp_path):
    service = _Service(tmp_path)
    model = _TrayModel(service, logging.getLogger(__name__), request_exit=service.request_exit)
    other_owner = _schedule(owner="obsidian", active=False)
    entries = _entries(model, other_owner)
    assert "自动同步由 Obsidian 管理" in entries
    assert not entries["暂停自动同步"].enabled
    assert not entries["30 分钟"].enabled
    assert entries["立即同步"].enabled
    model.perform(entries["暂停自动同步"].command, other_owner)
    model.perform(entries["30 分钟"].command, other_owner)

    for status in (_schedule(running=True), _schedule(active=False, has_sources=False)):
        sync = _entries(model, status)["立即同步"]
        assert not sync.enabled
        model.perform(sync.command, status)
    model.perform(0, other_owner)

    assert service.updates == []
    assert service.sync_calls == 0
    assert _schedule_status(_schedule(active=False, enabled=False)) == "自动同步已暂停"
    assert _schedule_status(_schedule(active=False, automation_enabled=False)) == "自动化总开关已关闭"
    assert _schedule_status(_schedule(running=True)) == "正在同步"


def test_tray_surfaces_failed_action_without_hiding_schedule(tmp_path):
    service = _Service(tmp_path)
    service.sync_result = {"ok": False, "error": "Core 正在退出"}
    model = _TrayModel(service, logging.getLogger(__name__), request_exit=service.request_exit)
    state = _schedule()

    model.perform(_entries(model, state)["立即同步"].command, state)

    assert "托盘操作失败" in model.tooltip(state)
    entries = _entries(model, state)
    assert "操作失败 · Core 正在退出" in entries
    assert "自动同步已启用" in entries


def test_tray_exit_available_without_core_schedule_and_requests_once(tmp_path):
    service = _Service(tmp_path)
    model = _TrayModel(service, logging.getLogger(__name__), request_exit=service.request_exit)
    active = _schedule()
    commands = [
        entry.command for entry in model.menu(active)
        if entry.enabled and entry.command
    ]
    unavailable = {"ok": False, "error": "调度状态不可用"}
    for state in (unavailable, _schedule(owner="obsidian", active=False)):
        entry = model.menu(state)[-1]
        assert entry.label == "退出 PaperFlow"
        assert entry.enabled

    model.perform(entry.command, unavailable)
    assert "正在退出" in model.tooltip(active)
    assert model.schedule() == {}
    assert "正在退出" in _entries(model, active)
    assert all(not entry.command for entry in model.menu(active))

    for command in commands:
        model.perform(command, active)
    assert service.exit_calls == 1
    assert service.sync_calls == 0
    assert service.updates == []


def test_tray_exit_request_error_can_be_retried(tmp_path):
    service = _Service(tmp_path)

    def request_exit() -> None:
        service.request_exit()
        if service.exit_calls == 1:
            raise RuntimeError("无法提交退出请求")

    model = _TrayModel(service, logging.getLogger(__name__), request_exit=request_exit)
    state = _schedule()
    command = _entries(model, state)["退出 PaperFlow"].command

    model.perform(command, state)
    assert "操作失败 · 无法提交退出请求" in _entries(model, state)
    assert _entries(model, state)["退出 PaperFlow"].enabled

    model.perform(command, state)
    assert service.exit_calls == 2
    assert "正在退出" in model.tooltip(state)
