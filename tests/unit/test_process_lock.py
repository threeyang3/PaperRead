import os
from pathlib import Path
import subprocess
import sys

import pytest

from paperflow.locking import FileLock, pipeline_lock


def test_pipeline_recovers_after_owner_terminates(tmp_path: Path) -> None:
    path = tmp_path / ".paperflow/runtime/pipeline.lock"
    code = (
        "from pathlib import Path\n"
        "from paperflow.locking import pipeline_lock\n"
        "import os, sys\n"
        "with pipeline_lock(Path(sys.argv[1])):\n"
        "    print('ready', flush=True)\n"
        "    sys.stdin.readline()\n"
        "    os._exit(73)\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", code, str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as owner:
        try:
            assert owner.stdout is not None and owner.stdout.readline().strip() == "ready"
            assert FileLock(path).is_held()
            with pytest.raises(RuntimeError, match="already running"), pipeline_lock(tmp_path):
                pass
        finally:
            assert owner.stdin is not None
            owner.stdin.close()
            assert owner.wait(timeout=10) == 73

    assert not FileLock(path).is_held()
    with pipeline_lock(tmp_path) as lock:
        assert lock.is_held()
        with pipeline_lock(tmp_path, lock) as reused:
            assert reused is lock
        with pytest.raises((FileExistsError, PermissionError)):
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    assert not FileLock(path).is_held()
    assert not path.exists()


def test_live_and_dead_legacy_pid_files(tmp_path: Path) -> None:
    path = tmp_path / "workspace.lock"
    lock = FileLock(path)
    assert not lock.is_held()
    assert not any(tmp_path.iterdir())
    path.write_text(str(os.getpid()), encoding="ascii")
    assert lock.is_held()
    with pytest.raises(RuntimeError, match="already running"), lock:
        pass
    assert path.read_text(encoding="ascii") == str(os.getpid())

    dead = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        check=True,
        capture_output=True,
        text=True,
    )
    path.write_text(dead.stdout.strip(), encoding="ascii")
    assert not lock.is_held()
    with lock:
        assert lock.is_held()
    assert not path.exists()
