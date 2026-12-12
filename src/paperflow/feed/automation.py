from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from paperflow.feed.git_ops import (
    _git,
    feed_git_status,
    normalize_github_repository_url,
)
from paperflow.feed.publisher import MANAGED_FEED_PATHS, build_feed, scan_feed, validate_feed
from paperflow.workspace import WorkspaceSettings


BEIJING = ZoneInfo("Asia/Shanghai")


def _pending_feed_paths(feed_root: Path) -> list[str]:
    """Never include a publisher's index or unrelated files in an unattended commit."""
    status = _git(
        feed_root, "status", "--porcelain=v1", "-z", "--no-renames",
        "--ignored", "--untracked-files=all",
    )
    changed = set()
    for entry in status.stdout.split("\0"):
        if not entry:
            continue
        top = entry[3:].split("/", 1)[0]
        # Even ignored files enter the checksum inventory, so their paths could leak.
        if entry.startswith("!!") or top not in MANAGED_FEED_PATHS:
            raise ValueError("Automatic publishing paused for unmanaged or ignored files")
        if entry[0] not in {" ", "?"}:
            raise ValueError("Automatic publishing paused for existing staged changes")
        changed.add(top)
    return sorted(changed)


def _verified_push_base(feed_root: Path, ref: str) -> str:
    """A clean tree can still contain private commits in its local history."""
    local = _git(feed_root, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    if local.returncode not in (0, 1):
        raise ValueError("Automatic publishing paused for an unreadable Feed HEAD")
    base = local.stdout.strip()
    remote = _git(feed_root, "ls-remote", "--refs", "origin", ref)
    # An unborn branch can only initialize a branch absent on the remote.
    if remote.stdout.splitlines() != ([f"{base}\t{ref}"] if base else []):
        raise ValueError("Automatic publishing paused until local and remote Feed history match")
    return base


def auto_publish_feed(
    root: Path,
    settings: WorkspaceSettings,
    *,
    push: bool,
    confirmed_automation: bool,
) -> dict[str, Any]:
    if not confirmed_automation:
        raise ValueError(
            "Automatic publishing requires an explicit persisted authorization"
        )
    publishing = settings.publishing
    if not publishing.enabled:
        return {"status": "disabled", "published": False}
    if not publishing.repository_url:
        raise ValueError("publishing.repository_url is required")
    feed_root = root / ".paperflow/publish/feed"
    status = feed_git_status(feed_root)
    if not status.get("repository"):
        raise ValueError("The public Feed Git repository has not been initialized")
    expected = normalize_github_repository_url(publishing.repository_url)
    if status.get("origin") != expected:
        raise ValueError(
            "Feed origin does not match the configured publishing repository"
        )

    ref = f"refs/heads/{publishing.branch}"
    branch = _git(feed_root, "symbolic-ref", "--quiet", "HEAD", check=False)
    if branch.returncode or branch.stdout.strip() != ref:
        raise ValueError("Automatic publishing paused for a different or detached branch")
    destinations = _git(feed_root, "remote", "get-url", "--push", "--all", "origin")
    if destinations.stdout.splitlines() != [expected]:
        raise ValueError("Automatic publishing paused for an unexpected push destination")
    if _pending_feed_paths(feed_root):
        raise ValueError("Automatic publishing paused until local Feed edits are reviewed")
    base = _verified_push_base(feed_root, ref) if push else ""
    build = build_feed(root, settings, feed_root)
    validation = validate_feed(feed_root)
    findings = scan_feed(feed_root)
    if findings:
        raise RuntimeError(f"Public Feed privacy scan failed: {findings}")
    changes = _pending_feed_paths(feed_root)
    if not changes:
        return {
            "status": "unchanged",
            "published": False,
            "pushed": False,
            "build": build,
            "validation": validation,
        }

    if _git(feed_root, "config", "--get", "user.name", check=False).returncode:
        _git(
            feed_root,
            "config",
            "--local",
            "user.name",
            publishing.publisher_name or "PaperFlow Automation",
        )
    if _git(feed_root, "config", "--get", "user.email", check=False).returncode:
        _git(
            feed_root,
            "config",
            "--local",
            "user.email",
            "paperflow-automation@users.noreply.github.com",
        )
    _git(feed_root, "add", "--all", "--", *changes)
    message = (
        "PaperFlow auto publish "
        + datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M %Z")
    )
    commit = _git(feed_root, "commit", "-m", message, "--only", "--", *changes)
    pushed = False
    if push:
        # Never follow HEAD across an intervening local commit or branch change.
        history = _git(feed_root, "--no-replace-objects", "rev-list", "--parents", "-1", "HEAD")
        revision, *parents = history.stdout.split()
        if parents != ([base] if base else []):
            raise ValueError("Automatic publishing paused because Feed history changed during build")
        _git(feed_root, "push", "--no-follow-tags", "origin", f"{revision}:{ref}")
        pushed = True
    return {
        "status": "published" if pushed else "committed",
        "published": True,
        "pushed": pushed,
        "commit": commit.stdout.strip(),
        "build": build,
        "validation": validation,
        "privacy_scan": "passed",
        "origin": expected,
        "branch": publishing.branch,
    }
