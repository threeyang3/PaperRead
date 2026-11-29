from __future__ import annotations
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import get_ident


class FileLock:
    def __init__(self, path: Path):
        self.path = path
        self.fd: int | None = None
        self._owner: int | None = None

    def __enter__(self) -> "FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(self.fd, str(os.getpid()).encode())
        except FileExistsError as exc:
            raise RuntimeError(f"PaperFlow is already running ({self.path.name})") from exc
        self._owner = get_ident()
        return self

    def __exit__(self, *_: object) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        self._owner = None
        self.path.unlink(missing_ok=True)


@contextmanager
def pipeline_lock(root: Path, held: FileLock | None = None) -> Iterator[FileLock]:
    path = root / ".paperflow/runtime/pipeline.lock"
    if held is None:
        with FileLock(path) as lock:
            yield lock
        return
    if held.path != path or held.fd is None or held._owner != get_ident():
        raise ValueError("Expected an active pipeline lock held by this Workspace operation")
    yield held

