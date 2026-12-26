"""Match a running Core to its installed sources without a Git dependency."""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from paperflow._version import __version__


@lru_cache(maxsize=1)
def _fingerprint() -> str:
    root = Path(__file__).parent
    digest = sha256()
    # Hatch bundles separate client installers under resources/ only in wheels.
    # The installer verifies those files too. They are not importable Core modules.
    sources = [
        (path.relative_to(root).as_posix(), path)
        for path in root.rglob("*.py")
        if path.relative_to(root).parts[0] != "resources"
    ]
    for relative, path in sorted(sources):
        digest.update(relative.encode("utf-8") + b"\0")
        digest.update(sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
    return digest.hexdigest()


def runtime_identity() -> dict:
    return {
        "build_id": _fingerprint(),
        "queue_schema": 2,
        "capabilities": ["publication-v2", "archive-revision", "archive-audit", "research-archive"],
    }


def compatible(health: dict) -> bool:
    local = runtime_identity()
    features = health.get("capabilities")
    return (
        health.get("version") == __version__
        and health.get("build_id") == local["build_id"]
        and health.get("queue_schema") == local["queue_schema"]
        and isinstance(features, list)
        and all(f in features for f in local["capabilities"])
    )
