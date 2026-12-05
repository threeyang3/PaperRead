"""Recover a guided-install Core in the same macOS file-access context as its clients."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from paperflow.locking import FileLock, LockBusyError, pid_alive
from paperflow.utils import atomic_json
from paperflow.zotero.store import runtime_root, state_root


def _settings(root: Path) -> Path:
    key = hashlib.sha256(os.fsencode(root.resolve())).hexdigest()
    return Path.home() / "Library/Application Support/PaperFlow/services" / (key + ".json")


def configured(root: Path) -> bool:
    return _settings(root).is_file()


def _watching(path: Path) -> bool:
    lock = path.with_suffix(".lock")
    # Avoid taking the startup lock while the child is about to acquire it.
    if not lock.is_dir():
        return False
    try:
        with FileLock(lock):
            return False
    except LockBusyError:
        return True


def start(root: Path, command: list[str], *, configure: bool, standalone: bool) -> dict:
    from paperflow.obsidian.onboarding import check_core
    from paperflow.zotero.core_service import read_session

    path = _settings(root)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    previous = json.loads(path.read_bytes()) if path.is_file() else {}
    # Only an installer changes the interpreter to use on the next recovery.
    settings = {"enabled": True, "command": command if configure or not previous else previous["command"]}
    if previous != settings:
        atomic_json(path, settings)
    try:
        check_core(root)
        was_running = True
    except ValueError:
        was_running = False
    runtime = runtime_root(root)
    runtime.mkdir(parents=True, exist_ok=True)
    watcher = None
    if not _watching(path):
        with (runtime / "zotero-core-service.out.log").open("ab") as out, (runtime / "zotero-core-service.err.log").open("ab") as err:
            watcher = subprocess.Popen([sys.executable, "-I", "-m", __name__, str(root), str(path)],
                                       cwd=root, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                       start_new_session=True)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if watcher and watcher.poll() is not None:
            break
        if _watching(path):
            try:
                verified = check_core(root)
            except ValueError:
                pass
            else:
                return {"status": "already-running" if was_running else "started", "managed": True,
                        "base_url": verified["base_url"], "authenticated": True,
                        "pid": (read_session(root) or {}).get("pid"),
                        "root_mode": "standalone" if standalone else "vault",
                        "session_state": str((state_root(root) / "zotero-core-session.json").relative_to(root))}
        time.sleep(0.1)
    raise RuntimeError(f"Core recovery did not become ready; inspect {runtime / 'zotero-core-service.err.log'}")


def unload(root: Path) -> None:
    path = _settings(root)
    settings = json.loads(path.read_bytes())
    atomic_json(path, {**settings, "enabled": False})
    deadline = time.monotonic() + 12
    while _watching(path):
        if time.monotonic() > deadline:
            raise RuntimeError("Core recovery did not stop")
        time.sleep(0.1)


def supervise(root: Path, path: Path) -> None:
    import select
    from paperflow.obsidian.onboarding import check_core
    from paperflow.zotero.core_service import read_session

    child = None
    with FileLock(path.with_suffix(".lock")):
        while (settings := json.loads(path.read_bytes()))["enabled"]:
            started = time.monotonic()
            if child:
                child.poll()  # reap our previous child before checking its PID
            pid = (read_session(root) or {}).get("pid")
            if pid_alive(pid):
                # An upgrade can adopt a healthy older Core, even mid-publication.
                # Do not send credentials or signals to an unverified process.
                try:
                    check_core(root)
                except ValueError:
                    time.sleep(1)
                    continue
            else:
                child = subprocess.Popen(settings["command"], cwd=root, stdin=subprocess.DEVNULL,
                                         start_new_session=True)
                pid = child.pid
            with closing(select.kqueue()) as queue:
                event = select.kevent(pid, filter=select.KQ_FILTER_PROC,
                                      flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT, fflags=select.KQ_NOTE_EXIT)
                try:
                    queue.control([event], 0, 0)
                except ProcessLookupError:
                    pass
                else:
                    while json.loads(path.read_bytes())["enabled"]:
                        if queue.control(None, 1, 2):
                            break
            # Limit repeated launch failures. An established service recovers immediately.
            if time.monotonic() - started < 2:
                time.sleep(2)


if __name__ == "__main__":
    supervise(Path(sys.argv[1]), Path(sys.argv[2]))
