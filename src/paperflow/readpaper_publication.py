"""Durable, per-Vault publication of opted-in GPT Pro follow-ups to ReadPaper main."""

from __future__ import annotations

import re
import subprocess
import tempfile
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from urllib.parse import urlsplit

from paperflow.clock import parse_aware_datetime
from paperflow.discussion import _validated_turn
from paperflow.locking import FileLock
from paperflow.paths.service import vault_paper_record_path
from paperflow.pdf_resolver import resolve_pdf_version
from paperflow.reading import reading_folder
from paperflow.readpaper import _catalog, _object
from paperflow.readpaper_discussion import export_discussion
from paperflow.readpaper_history import missing_history
from paperflow.readpaper_sync import _git
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json, iso_utc, sha256_bytes


def _settings(vault: Path) -> Path:
    return vault / ".paperflow/runtime/readpaper-publication.json"


def _outbox(vault: Path, config: dict) -> Path:
    folder = resolve_under(
        vault, ".paperflow", "state", "readpaper-publication", sha256_bytes(config["remote"].encode())
    )
    if (folder / "pending").is_symlink():
        raise ValueError("Expected a regular publication queue directory")
    return folder


def _remote(repo: Path) -> str:
    url = _git(repo, "remote", "get-url", "--push", "origin")
    if Path(url).is_absolute():
        return str(Path(url).resolve())
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise ValueError(
            "Use an HTTPS ReadPaper origin with credentials kept in Git's credential store"
        )
    return url


def configure_publication(vault: Path, action: str, repo: Path | None = None) -> dict:
    path = _settings(vault)
    # Settings and receipts are atomically replaced. A status read need not wait for Git.
    with nullcontext() if action == "status" else FileLock(path.with_suffix(".lock")):
        config = _object(path) if path.is_file() else {"enabled": False}
        if action in {"enable", "resume"}:
            if repo is None and config.get("repository"):
                repo = Path(config["repository"])
            if not (vault / ".paperflow/workspace.yaml").is_file() or repo is None:
                raise ValueError("Select an initialized Vault and a ReadPaper checkout")
            repo = repo.resolve()
            if repo.is_relative_to(vault.resolve()) or vault.resolve().is_relative_to(repo):
                raise ValueError("Select a checkout separate from the Vault")
            _catalog(repo)
            remote = _remote(repo)
            if action == "resume" and config.get("remote") != remote:
                raise ValueError("Select the new publication destination using enable")
            if _git(repo, "symbolic-ref", "--short", "HEAD") != "main":
                raise ValueError("Select the ReadPaper main checkout")
            if not config.get("enabled") or config.get("remote") != remote:
                config["since"] = iso_utc()
            config.update(
                enabled=True, repository=str(repo), remote=remote, history={"state": "pending"}
            )
            atomic_json(path, config)
        elif action == "pause":
            config["enabled"] = False
            atomic_json(path, config)
        elif action != "status":
            raise ValueError("Use enable, resume, pause or status")
        if "remote" in config:
            folder = _outbox(vault, config)
            state = folder / "last-result.json"
            return {
                **config,
                "pending": len(list((folder / "pending").glob("*.json"))),
                "last_result": _object(state) if state.is_file() else None,
            }
        return config


def enqueue_turn(vault: Path, turn: dict, *, include_existing: bool = False) -> None:
    path = _settings(vault)
    if turn["producer"] != "gpt-pro" or not path.is_file():
        return
    config = _object(path)
    if not config.get("enabled") or (
        "history" not in config
        and not include_existing
        and parse_aware_datetime(turn["discussed_at"]) < parse_aware_datetime(config["since"])
    ):
        return
    _enqueue(_outbox(vault, config), turn)


def _enqueue(folder: Path, turn: dict) -> None:
    if not re.fullmatch(r"[0-9a-f]{64}", turn["id"]):
        raise ValueError("Invalid publication queue identity")
    if (folder / "pending" / f"{turn['id']}.json").is_symlink():
        raise ValueError("Expected a regular publication queue file")
    item = resolve_under(folder, "pending", turn["id"] + ".json")
    fields = {k: turn[k] for k in ("id", "paper_uid", "source_version")}
    if item.is_file():
        try:
            queued = _object(item)
        except ValueError:
            queued = {}
        # Preserve backoff for a valid job. A validated turn can also rebuild
        # its own damaged queue entry during history reconciliation.
        if all(queued.get(k) == v for k, v in fields.items()):
            return
    atomic_json(item, fields)


def _read_turn(vault: Path, item: dict) -> tuple[dict, dict]:
    uid = item["paper_uid"]
    record = _object(vault_paper_record_path(vault, uid))
    pdf = resolve_pdf_version(
        vault,
        uid,
        item["source_version"],
        record,
        allow_legacy_unversioned=item["source_version"]
        == int(record.get("paper_arxiv_version") or 1),
    )
    folder = reading_folder(vault, pdf.relative_path)
    raw = _object(resolve_under(folder, "turns", item["id"] + ".json"))
    turn = _validated_turn({k: v for k, v in raw.items() if k not in {"id", "local_date"}})
    if (
        turn != raw
        or turn["id"] != item["id"]
        or turn["paper_uid"] != uid
        or turn["producer"] != "gpt-pro"
        or turn["source_version"] != pdf.version
        or turn["pdf_sha256"] != pdf.sha256
    ):
        raise ValueError("Archived GPT Pro reply and local paper version disagree")
    return turn, record


@contextmanager
def _remote_main(config: dict):
    repo, remote = Path(config["repository"]), config["remote"]
    if _remote(repo) != remote:
        raise ValueError("Configured ReadPaper origin has changed")
    # Build only on the remote main tree. User edits, staged files and local-only
    # commits from the regular checkout cannot enter this publication.
    with tempfile.TemporaryDirectory(prefix="paperflow-publication-") as temp:
        stage = Path(temp).resolve()
        _git(stage, "init", "--quiet")
        _git(stage, "fetch", "--no-tags", "--depth=1", repo.as_uri(), "HEAD")
        _git(
            stage, "fetch", "--no-tags", "--depth=1", remote, "refs/heads/main", authenticated=True
        )
        _git(stage, "checkout", "--detach", "--quiet", "FETCH_HEAD")
        yield stage


def _publish(config: dict, vault: Path, item: dict) -> str:
    turn, record = _read_turn(vault, item)
    with _remote_main(config) as stage:
        result = export_discussion(stage, vault, turn, public_record=record)
        notes = [Path(path).relative_to(stage.resolve()).as_posix() for path in result.values()]
        metadata = _catalog(stage)[turn["paper_uid"].casefold()]["metadata_path"]
        _git(stage, "add", "--", "catalog.json", "analysis-index.json", metadata, *notes)
        if _git(stage, "diff", "--cached", "--name-only"):
            _git(
                stage,
                "-c",
                "user.name=PaperFlow",
                "-c",
                "user.email=paperflow@users.noreply.github.com",
                "-c",
                "commit.gpgSign=false",
                "commit",
                "-m",
                f"Archive GPT Pro discussion for {turn['paper_uid']}",
            )
            _git(stage, "push", config["remote"], "HEAD:refs/heads/main", authenticated=True)
        return _git(stage, "rev-parse", "HEAD")


def _reconcile(vault: Path, config: dict, folder: Path) -> dict:
    try:
        with _remote_main(config) as stage:
            missing, report = missing_history(vault, stage)
            report["checked_commit"] = _git(stage, "rev-parse", "HEAD")
        for item in missing:
            _enqueue(folder, item)
        if not report["errors"]:
            return {**report, "state": "complete", "at": iso_utc()}
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        subprocess.TimeoutExpired,
    ) as exc:
        report = {"error": str(exc)}
    return {**report, "state": "retry", "retry_after": time.time() + 60}


def publish_pending(vault: Path, *, startup: bool = False) -> None:
    path = _settings(vault)
    if not path.exists():
        return
    with FileLock(path.with_suffix(".lock")):
        config = _object(path)
        if not config.get("enabled"):
            return
        folder = _outbox(vault, config)
        history = config.get("history")
        if (
            history
            and (startup or history["state"] != "complete")
            and time.time() >= history.get("retry_after", 0)
        ):
            config["history"] = _reconcile(vault, config, folder)
            atomic_json(path, config)
        pending = folder / "pending"
        for job in sorted(pending.glob("*.json"), key=lambda p: p.lstat().st_mtime_ns):
            result: dict = {"id": job.stem, "paper_uid": "", "at": iso_utc()}
            item: dict | None = None
            try:
                if job.is_symlink() or not job.is_file():
                    raise ValueError("Expected a regular publication queue file")
                item = _object(job)
                if time.time() < item.get("retry_after", 0):
                    continue
                item_id = item["id"]
                paper_uid = item["paper_uid"]
                if not isinstance(item_id, str) or not isinstance(paper_uid, str):
                    raise ValueError("Invalid publication queue fields")
                if not re.fullmatch(r"[0-9a-f]{64}", job.stem) or job.stem != item_id:
                    raise ValueError("Invalid publication queue identity")
                if type(item.get("source_version")) is not int or item["source_version"] < 1:
                    raise ValueError("Invalid publication source version")
                result["paper_uid"] = paper_uid
                result["commit"] = _publish(config, vault, item)
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                RuntimeError,
                subprocess.TimeoutExpired,
            ) as exc:
                if item is not None:
                    item.update(error=str(exc), retry_after=time.time() + 60)
                    atomic_json(job, item)
                result["error"] = str(exc)
            atomic_json(folder / "last-result.json", result)
            if "commit" in result:
                job.unlink()
