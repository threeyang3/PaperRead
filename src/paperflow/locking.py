from __future__ import annotations
import errno
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import get_ident


def pid_alive(pid: object) -> bool:
    try:
        value = int(str(pid))
    except ValueError:
        return False
    if not 0 < value <= 0x7FFFFFFF:
        return False
    if os.name == "nt":
        # os.kill(pid, 0) can terminate the process on Windows.
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, value)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: PID does not exist.
        try:
            return kernel.WaitForSingleObject(handle, 0) != 0
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(value, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _try_guard(fd: int) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
            return False
        raise
    return True


def _stale_legacy_marker(path: Path) -> bool:
    # Keep the inode open while checking the PID. A legacy owner can release
    # it and another legacy process can acquire the same path during the check.
    if not stat.S_ISREG(path.lstat().st_mode):
        return False
    with path.open("rb") as stream:
        marker = stream.read(16)
        if not marker.isdigit() or not 0 < int(marker) <= 0x7FFFFFFF:
            return False
        return not pid_alive(int(marker)) and os.path.samestat(
            os.fstat(stream.fileno()), path.lstat()
        )


class LockBusyError(RuntimeError):
    """Another operation currently owns this lock."""


class FileLock:
    def __init__(self, path: Path):
        self.path = path
        self.guard = path.with_name(path.name + ".guard")
        self.fd: int | None = None
        self._owner: int | None = None

    def __enter__(self) -> "FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Keep the guard inode in place. Closing this fd, including on process
        # death, releases the OS lock without racing a new owner's open().
        fd = os.open(self.guard, os.O_CREAT | os.O_RDWR, 0o600)
        busy = f"PaperFlow is already running ({self.path.name})"
        try:
            if not _try_guard(fd):
                raise LockBusyError(busy)
            while True:
                try:
                    # An empty directory is an atomic marker for old O_EXCL
                    # clients. A new client holding the guard can reuse one
                    # left behind by a crash, even after PID reuse.
                    self.path.mkdir()
                    break
                except FileExistsError:
                    try:
                        if stat.S_ISDIR(self.path.lstat().st_mode) and not any(self.path.iterdir()):
                            break
                        if not _stale_legacy_marker(self.path):
                            raise LockBusyError(busy) from None
                        self.path.unlink()
                    except FileNotFoundError:
                        pass
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd
        self._owner = get_ident()
        return self

    def __exit__(self, *_: object) -> None:
        if self.fd is not None:
            try:
                self.path.rmdir()
            finally:
                os.close(self.fd)
                self.fd = None
                self._owner = None

    def is_held(self) -> bool:
        """Inspect an existing lock without changing the Vault."""
        try:
            fd = os.open(self.guard, os.O_RDWR)
        except FileNotFoundError:
            fd = None
        try:
            if fd is not None and not _try_guard(fd):
                return True
            if stat.S_ISDIR(self.path.lstat().st_mode):
                return any(self.path.iterdir())
            return not _stale_legacy_marker(self.path)
        except FileNotFoundError:
            return False
        finally:
            if fd is not None:
                os.close(fd)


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
