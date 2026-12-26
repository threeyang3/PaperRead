"""Count MCP journal delivery gaps, without reading content or enqueueing any jobs."""

from collections import Counter
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time

BASE = Path("/var/lib/paperflow-write")
RECEIPTS = Path("/var/lib/paperflow-publish/receipts")


def _status(note, revision, outbox, receipts):
    if not (
        isinstance(note, str)
        and re.fullmatch("[a-f0-9]{32}", note)
        and type(revision) is int
        and 1 <= revision <= 2000
    ):
        return "invalid"
    name = f"{note}-{revision}.json"
    try:
        fd = os.open(receipts / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        receipt = {}
    else:
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 8192:
                return "invalid"
            receipt = json.loads(stream.read(8193))
        if (
            not isinstance(receipt, dict)
            or receipt.get("note_id") != note
            or type(receipt.get("revision")) is not int
            or receipt["revision"] != revision
        ):
            return "invalid"
        if receipt.get("status") == "published":
            commit = receipt.get("commit")
            if isinstance(commit, str) and re.fullmatch("[0-9a-f]{40}", commit):
                return "published"
            return "invalid"
        if receipt.get("status") != "failed" or not isinstance(receipt.get("_job"), str):
            return "invalid"
    try:
        st = (outbox / name).lstat()
    except FileNotFoundError:
        return "failed" if receipt else "unqueued"
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        return "invalid"
    if receipt.get("_job") == f"{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}":
        return "failed"
    return "stalled" if time.time() - st.st_mtime > 3600 else "pending"


def check(base=BASE, receipts=RECEIPTS):
    # Defer an overlapping submission instead of reporting its brief database-to-spool gap.
    lock_path = base / ".submission.lock"
    source = (base / "notes.sqlite3").as_uri() + "?mode=ro"
    counts = Counter()
    with closing(sqlite3.connect(source, uri=True, timeout=3)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("SELECT note_id, revision FROM journal").fetchall()
    for note, revision in rows:
        try:
            state = _status(note, revision, base / "outbox", receipts)
            if state == "unqueued" and lock_path.is_file():
                fd = os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                try:
                    fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    state = _status(note, revision, base / "outbox", receipts)
                except BlockingIOError:
                    state = "in-flight"
                finally:
                    os.close(fd)
        except (OSError, TypeError, ValueError, RecursionError):
            state = "invalid"
        counts[state] += 1
    return dict(counts)


def main():
    try:
        counts = check()
    except (OSError, sqlite3.Error, ValueError):
        raise SystemExit("PaperFlow journal reconciliation unavailable") from None
    print(json.dumps(counts, sort_keys=True))
    if set(counts) & {"unqueued", "invalid", "failed", "stalled"}:
        raise SystemExit("Check publication_status before any explicit retry")


if __name__ == "__main__":
    main()
