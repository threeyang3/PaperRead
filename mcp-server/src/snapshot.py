"""Fetch only ReadPaper's published indexes. No local vault, checkout or credentials."""

import argparse
import http.client
import json
import os
import re
import sys
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

REPO = "threeyang3/ReadPaper"
REPO_ID = 1453666364
API = "api.github.com"
RAW = "raw.githubusercontent.com"
MIB = 1024 * 1024
MAX_SNAPSHOT = 22 * MIB
COMMIT = re.compile(r"[a-f0-9]{40}")


def _document(data: bytes) -> dict:
    value = json.loads(data.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def _get(host: str, path: str, limit: int) -> dict:
    # Fixed HTTPS destinations. No redirects, .netrc, token or proxy discovery.
    connection = http.client.HTTPSConnection(host, timeout=12)
    try:
        connection.request("GET", path, headers={"User-Agent": "paperflow-public-index/1.0"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"{host} returned HTTP {response.status}")
        length = response.length
        if length is not None and length > limit:
            raise ValueError("index exceeds download limit")
        data = response.read(limit + 1)
        if len(data) > limit or (length is not None and length != len(data)):
            raise ValueError("oversized or truncated index")
        return _document(data)
    finally:
        connection.close()


def _public_git_main() -> str:
    # The REST ref endpoint can be stale just after a verified Git push. Use a
    # credential-free HTTPS advertisement, never a private checkout or deploy key.
    env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_ALLOW_PROTOCOL": "https",
           "GIT_TERMINAL_PROMPT": "0"}
    try:
        result = subprocess.run(
            ["/usr/bin/git", "-c", "http.followRedirects=false", "-c", "credential.helper=",
             "ls-remote", "--refs", "--exit-code", f"https://github.com/{REPO}.git", "refs/heads/main"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd="/",
            timeout=16, env=env, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise ValueError("cannot verify public main via Git") from None
    fields = result.stdout.decode("ascii").split()
    if len(fields) != 2 or fields[1] != "refs/heads/main" or not COMMIT.fullmatch(fields[0]):
        raise ValueError("invalid public Git reference")
    return fields[0]


def _revision(*, live_main=False) -> str:
    repo = _get(API, f"/repos/{REPO}", MIB)
    if (repo.get("id") != REPO_ID or repo.get("full_name") != REPO
            or repo.get("private") is not False or repo.get("visibility") != "public"
            or repo.get("default_branch") != "main"):
        raise ValueError("unrecognized or non-public ReadPaper repository")
    if live_main:
        return _public_git_main()
    ref = _get(API, f"/repos/{REPO}/git/ref/heads/main", MIB)
    obj = ref.get("object")
    if (ref.get("ref") != "refs/heads/main" or not isinstance(obj, dict)
            or obj.get("type") != "commit" or not isinstance(obj.get("sha"), str)
            or not COMMIT.fullmatch(obj["sha"])):
        raise ValueError("invalid main reference")
    return obj["sha"]


def read_snapshot(path: Path) -> dict:
    """Read one generation. The consumer constructs Library for content validation."""
    with path.open("rb") as source:
        data = source.read(MAX_SNAPSHOT + 1)
    if len(data) > MAX_SNAPSHOT:
        raise ValueError("snapshot exceeds size limit")
    snap = _document(data)
    if (not isinstance(snap.get("revision"), str) or not COMMIT.fullmatch(snap["revision"])
            or not isinstance(snap.get("catalog"), dict) or not isinstance(snap.get("analysis"), dict)
            or not isinstance(snap.get("fetched_at"), str)
            or datetime.fromisoformat(snap["fetched_at"]).tzinfo != UTC):
        raise ValueError("invalid snapshot")
    return snap


def update(path: Path, *, live_main=False) -> dict:
    from library import Library

    revision = _revision(live_main=live_main)
    base = f"/{REPO}/{revision}"
    catalog = _get(RAW, f"{base}/catalog.json", 4 * MIB)
    analysis = _get(RAW, f"{base}/analysis-index.json", 16 * MIB)
    library = Library(catalog, analysis, revision)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    snap = dict(catalog=catalog, analysis=analysis, revision=revision, fetched_at=timestamp)
    payload = json.dumps(snap, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(payload) > MAX_SNAPSHOT:
        raise ValueError("snapshot exceeds size limit")
    # The staging file shares a filesystem with the target. Readers never see a partial pair.
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".readpaper-", delete=False) as tmp:
        staging = Path(tmp.name)
        try:
            tmp.write(payload)
            tmp.flush()
            os.fchmod(tmp.fileno(), 0o640)
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)
    return dict(revision=revision, fetched_at=timestamp,
                papers=library.paper_count, entries=library.entry_count)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--live-main", action="store_true",
                        help="Resolve the fresh public Git ref via anonymous HTTPS after publishing")
    args = parser.parse_args()
    try:
        print(json.dumps(update(args.snapshot, live_main=args.live_main)))
    except (OSError, ValueError, http.client.HTTPException, RecursionError) as exc:
        print(f"ReadPaper refresh failed ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
