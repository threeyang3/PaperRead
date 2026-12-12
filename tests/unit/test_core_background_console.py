from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

import paperflow.cli as cli


def test_windows_core_reports_unexpected_http_exit(monkeypatch) -> None:
    events = []
    service = SimpleNamespace(
        start=lambda: events.append("core-start"),
        thread=SimpleNamespace(is_alive=lambda: False),
        stop=lambda **_: events.append("core-stop"),
    )
    tray = SimpleNamespace(stop=lambda: events.append("tray-stop"))
    monkeypatch.setattr("paperflow.scheduler.tray.start_tray", lambda *_, **__: tray)

    with pytest.raises(RuntimeError, match="HTTP server stopped unexpectedly"):
        cli._serve_windows_core(service)

    assert events == ["core-start", "core-stop", "tray-stop"]


def test_background_core_and_venv_child_have_no_console(tmp_path: Path, monkeypatch) -> None:
    """Check session readiness everywhere and probe a real Python child on Windows.

    The venv launcher redirects to the base interpreter. DETACHED_PROCESS can
    make that child open its own console, even when NO_WINDOW is also set.
    """
    popen = subprocess.Popen
    consoles: list[int] = []
    (tmp_path / "data").mkdir()

    def capture_launch(command, **kwargs):
        assert kwargs["close_fds"] is True
        if os.name != "nt":
            assert kwargs["start_new_session"] is True
            return SimpleNamespace(poll=lambda: None)
        assert kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW
        assert not kwargs["creationflags"] & subprocess.DETACHED_PROCESS
        probe = popen(
            [sys.executable, "-c", "import ctypes,json; print(json.dumps(ctypes.windll.kernel32.GetConsoleWindow()))"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=kwargs["creationflags"],
        )
        stdout, stderr = probe.communicate(timeout=15)
        assert probe.returncode == 0, stderr.decode(errors="replace")
        consoles.append(json.loads(stdout))
        return SimpleNamespace(poll=lambda: None)

    session = {"pid": 12345, "base_url": "http://127.0.0.1:23140"}
    elapsed = 0.0
    checked = []

    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds

    def check_core(root):
        checked.append(root)
        if len(checked) == 1:
            raise ValueError("session present but not yet ready")
        return session

    monkeypatch.setattr(cli, "read_session", lambda _root: session if elapsed >= 6 else None)
    monkeypatch.setattr(cli.subprocess, "Popen", capture_launch)
    monkeypatch.setattr(cli, "time", SimpleNamespace(monotonic=lambda: elapsed, sleep=sleep))
    monkeypatch.setattr("paperflow.obsidian.onboarding.check_core", check_core)
    result = CliRunner().invoke(cli.app, ["zotero", "service", "start", "--data-root", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["status"] == "started"
    assert checked == [tmp_path.resolve()] * 2
    if os.name == "nt":
        assert consoles == [0]


def test_background_core_reports_child_exit_without_waiting(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *a, **kw: SimpleNamespace(poll=lambda: 3))
    with pytest.raises(cli.typer.BadParameter, match="exited with status 3"):
        cli._start_core_process(tmp_path, tmp_path, None, auto_port=True)


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")
def test_core_outlives_launcher_process_group(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    args = [sys.executable, "-I", "-m", "paperflow.cli", "zotero", "service"]
    scope = ["--data-root", str(tmp_path)]
    with subprocess.Popen([*args, "start", *scope, "--auto-port"], start_new_session=True,
                          stdout=subprocess.PIPE, text=True) as launcher:
        out, _ = launcher.communicate(timeout=30)
        assert launcher.returncode == 0
    try:
        pid = json.loads(out)["pid"]
        assert os.getpgid(pid) == pid
        assert os.getpgid(pid) != launcher.pid
    finally:
        subprocess.run([*args, "stop", *scope], check=True, capture_output=True)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS login-session service")
def test_managed_core_adopts_live_session_and_recovers_after_exit(tmp_path, monkeypatch):
    import signal
    import time
    from paperflow.obsidian.onboarding import check_core, initialize, setup_plan
    from paperflow.zotero import macos_service
    from paperflow.zotero.core_service import read_session

    root = tmp_path / "Papers 'test'"
    root.mkdir()
    initialize(root, setup_plan(root)["digest"])
    settings = tmp_path / "services" / "managed.json"
    monkeypatch.setattr(macos_service, "_settings", lambda _: settings)
    args = [sys.executable, "-I", "-m", "paperflow.cli", "zotero", "service"]
    scope = ["--vault", str(root), "--auto-port"]
    old = json.loads(subprocess.check_output([*args, "start", *scope]))
    try:
        ready = macos_service.start(root, [*args, "serve", *scope], configure=True, standalone=False)
        assert ready["pid"] == old["pid"]
        os.kill(old["pid"], signal.SIGTERM)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            new = read_session(root) or {}
            if new.get("pid") and new["pid"] != old["pid"]:
                break
            time.sleep(0.1)
        else:
            pytest.fail("the supervisor did not replace the stopped Core")
        assert check_core(root)["authenticated"]
        stopped = CliRunner().invoke(cli.app, ["zotero", "service", "stop", "--vault", str(root)])
        assert stopped.exit_code == 0
        assert not macos_service._watching(settings)
    finally:
        macos_service.unload(root)
        subprocess.run([*args, "stop", "--vault", str(root)], capture_output=True, check=True)
