"""Windows tray controls for the Core subscription scheduler."""
from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING

from paperflow.scheduler.core import timestamp

if TYPE_CHECKING:
    from paperflow.scheduler.tray_windows import WindowsTray

_LOG = logging.getLogger(__name__)
_INTERVALS = (15, 30, 60, 120)
_TOGGLE = 1
_SYNC = 2
_EXIT = 3
_INTERVAL_COMMAND = 10


@dataclass(frozen=True)
class _MenuEntry:
    label: str = ""
    command: int = 0
    enabled: bool = True
    checked: bool = False


def _time_label(value: object) -> str:
    date = timestamp(value)
    return date.strftime("%Y-%m-%d %H:%M") if date else "—"


def _short_text(value: object, limit: int = 120) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _schedule_status(schedule: dict) -> str:
    if not schedule.get("ok"):
        return "调度状态不可用"
    if schedule.get("running"):
        return "正在同步"
    if schedule.get("owner") == "obsidian":
        return "自动同步由 Obsidian 管理"
    if schedule.get("owner") != "core":
        return "自动同步未启用"
    if not schedule.get("enabled"):
        return "自动同步已暂停"
    if schedule.get("automation_enabled") is False:
        return "自动化总开关已关闭"
    if not schedule.get("has_sources"):
        return "未配置订阅源"
    if schedule.get("active"):
        return "自动同步已启用"
    return "自动同步不可用"


class _TrayModel:
    def __init__(self, service, logger: logging.Logger, *, request_exit: Callable[[], None]):
        self.service = service
        self.logger = logger
        self.request_exit = request_exit
        self.exiting = False
        self.notice = ""
        self.notice_is_error = False
        self.notice_until = 0.0

    def schedule(self) -> dict:
        if self.exiting:
            return {}
        try:
            return self.service.subscription_schedule()
        except Exception as exc:
            self.logger.exception("Failed to read the subscription schedule: %s", exc)
            return {"ok": False, "error": str(exc)}

    def tooltip(self, schedule: dict) -> str:
        if self.exiting:
            return "PaperFlow Core · 正在退出"
        status = _schedule_status(schedule)
        if self.notice and monotonic() < self.notice_until:
            status = "托盘操作失败" if self.notice_is_error else self.notice
        elif schedule.get("error") or schedule.get("last_status") == "failed":
            status += " · 有错误"
        return f"PaperFlow Core · {status}"

    def menu(self, schedule: dict) -> list[_MenuEntry]:
        title = _MenuEntry(f"PaperFlow Core · {_short_text(self.service.root.name, 48)}")
        if self.exiting:
            return [title, _MenuEntry("正在退出")]

        can_manage = bool(schedule.get("ok") and schedule.get("owner") == "core")
        can_sync = bool(schedule.get("ok") and schedule.get("has_sources"))
        enabled = bool(schedule.get("enabled"))
        interval = schedule.get("interval_minutes")
        entries = [
            title,
            _MenuEntry(_schedule_status(schedule)),
            _MenuEntry(f"上次同步 · {_time_label(schedule.get('last_sync_at'))}"),
            _MenuEntry(f"下次同步 · {_time_label(schedule.get('next_sync_at'))}"),
            _MenuEntry("时间为北京时间"),
        ]
        error = _short_text(schedule.get("error"))
        if error:
            entries.append(_MenuEntry(f"错误 · {error}"))
        elif schedule.get("last_status") == "failed":
            entries.append(_MenuEntry("上次同步失败"))
        if self.notice and monotonic() < self.notice_until:
            entries.append(_MenuEntry(self.notice))
        entries.extend([
            _MenuEntry(),
            _MenuEntry("暂停自动同步" if enabled else "恢复自动同步", _TOGGLE, can_manage),
            _MenuEntry("立即同步", _SYNC, can_sync and not schedule.get("running")),
            _MenuEntry(),
            _MenuEntry("自动同步间隔"),
        ])
        if isinstance(interval, int) and interval not in _INTERVALS:
            entries.append(_MenuEntry(f"{interval} 分钟（当前）"))
        entries.extend(
            _MenuEntry(
                f"{minutes} 分钟",
                _INTERVAL_COMMAND + minutes,
                can_manage,
                minutes == interval,
            )
            for minutes in _INTERVALS
        )
        entries.extend([_MenuEntry(), _MenuEntry("退出 PaperFlow", _EXIT)])
        return entries

    def perform(self, command: int, schedule: dict) -> None:
        if self.exiting or not command or not any(
            entry.command == command and entry.enabled for entry in self.menu(schedule)
        ):
            return
        try:
            if command == _EXIT:
                self.exiting = True
                self.request_exit()
                return
            if command == _SYNC:
                result = self.service.sync_subscriptions_now()
                success = "已提交同步请求"
            elif command == _TOGGLE:
                enabled = not schedule.get("enabled")
                result = self.service.update_subscription_schedule({"enabled": enabled})
                success = "已恢复自动同步" if enabled else "已暂停自动同步"
            else:
                minutes = command - _INTERVAL_COMMAND
                result = self.service.update_subscription_schedule({"interval_minutes": minutes})
                success = f"自动同步间隔已设为 {minutes} 分钟"
            self.notice_is_error = not result.get("ok", True)
            error = _short_text(result.get("error") or result.get("message")) or "未知错误"
        except Exception as exc:
            if command == _EXIT:
                self.exiting = False
            self.logger.exception("PaperFlow tray command failed: %s", exc)
            self.notice_is_error = True
            error = _short_text(exc) or "未知错误"
        self.notice = f"操作失败 · {error}" if self.notice_is_error else success
        self.notice_until = monotonic() + 20


def start_tray(service, *, request_exit: Callable[[], None]) -> WindowsTray | None:
    """Start the optional desktop UI once Core owns the root, without waiting on it."""
    if sys.platform != "win32":
        return None
    try:
        from paperflow.scheduler.tray_windows import WindowsTray

        tray = WindowsTray(service, request_exit=request_exit)
        tray.start()
        return tray
    except Exception:
        _LOG.exception("Failed to start the Windows notification icon")
        return None
