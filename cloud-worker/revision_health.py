"""Read-only release checks for the public catalog and MCP snapshot on the host."""

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re


def revision(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{40}", value):
        raise ValueError("Expected a full public commit ID")
    return value


def check(plan, snapshot, *, public=None, desktop=None, now=None):
    now = now or datetime.now(timezone.utc)
    result = {}
    issues = []
    for name, commit in (("github", public), ("desktop", desktop)):
        if commit is not None:
            result[name] = {"revision": revision(commit)}
    for name, path, field, minutes in (
        ("planner", plan, "checked_at", 15),
        ("mcp", snapshot, "fetched_at", 420),
    ):
        try:
            with path.open("rb") as f:
                limit = 22 * 1024 * 1024
                raw = f.read(limit + 1)
                if len(raw) > limit:
                    raise ValueError("Snapshot too large")
                value = json.loads(raw)
            when = datetime.fromisoformat(value[field].replace("Z", "+00:00"))
            if when.tzinfo is None:
                raise ValueError("Missing offset")
            age = now - when
            result[name] = {"revision": revision(value["revision"]), "checked_at": when.isoformat()}
            if age > timedelta(minutes=minutes) or age < -timedelta(minutes=5):
                issues.append(name + "-clock-or-freshness")
        except (OSError, KeyError, TypeError, ValueError, AttributeError, RecursionError):
            issues.append(name + "-unavailable")
    # Without a fresh upstream observation, don't assume which mirror is newer.
    if public is not None:
        issues.extend(
            name + "-differs-from-github"
            for name, row in result.items()
            if row["revision"] != public
        )
    elif len({row["revision"] for row in result.values()}) > 1:
        issues.append("revision-mismatch")
    return {"sources": result, "issues": issues, "ok": not issues}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", type=revision)
    parser.add_argument("--desktop", type=revision)
    args = parser.parse_args()
    status = check(
        Path("/var/lib/pf-cloud/public/plan.json"),
        Path("/var/lib/paperflow-mcp/snapshot.json"),
        public=args.public,
        desktop=args.desktop,
    )
    print(json.dumps(status, sort_keys=True))
    raise SystemExit(0 if status["ok"] else 1)
