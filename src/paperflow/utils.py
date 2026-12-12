from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BEIJING_TZ = ZoneInfo("Asia/Shanghai")


def now_beijing() -> datetime:
    return datetime.now(BEIJING_TZ)


def iso_beijing() -> str:
    """Deprecated compatibility clock; new persisted records must use UTC."""
    return now_beijing().isoformat(timespec="seconds")


def now_utc() -> datetime:
    """Return an aware UTC instant for internal persistence and logs."""

    return datetime.now(timezone.utc)


def iso_utc() -> str:
    """Return an RFC3339-compatible UTC timestamp with an explicit offset."""

    return now_utc().isoformat(timespec="seconds")


def atomic_write(path: Path, content: str | bytes, *, overwrite: bool = True) -> None:
    """Publish a complete file, optionally refusing even a concurrent creation."""
    path.parent.mkdir(parents=True, exist_ok=True)
    binary = isinstance(content, bytes)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb" if binary else "w", encoding=None if binary else "utf-8", newline=None if binary else "\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        if overwrite:
            os.replace(tmp_name, path)
        else:
            os.link(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def atomic_json(path: Path, value: Any) -> None:
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, block_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(block_size), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_slug(value: str) -> str:
    slug = "".join(c if c.isalnum() or c in "-_." else "_" for c in value)
    if slug in {"", ".", ".."}:
        return "_"
    return slug

