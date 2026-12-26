"""Durable, per-Vault publication of opted-in GPT Pro follow-ups to ReadPaper main."""

from __future__ import annotations

import re
import subprocess
import tempfile
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from urllib.parse import urlsplit

from paperflow import cloud_bridge, cloud_turn
from paperflow.clock import parse_aware_datetime
from paperflow.discussion import _validated_turn
from paperflow.locking import FileLock
from paperflow.paths.service import vault_paper_record_path
from paperflow.pdf_resolver import resolve_pdf_version
from paperflow.reading import nested_discussion_answer, reading_folder
from paperflow.readpaper import _catalog, _object
from paperflow.readpaper_discussion import export_discussion
from paperflow.readpaper_history import missing_history
from paperflow.readpaper_sync import _git
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json, iso_utc, sha256_bytes


QUEUE = "readpaper-publication-v2"


def _settings(vault: Path) -> Path:
    return resolve_under(vault, ".paperflow", "runtime", QUEUE + ".json")


def migrate_publication(vault: Path) -> None:
    """Disable the v1 writer before moving its queue. Resume after interruption."""
    # Even links that stay inside the vault could rename an unrelated private folder.
    base = vault / ".paperflow"
    for folder, names in (
        (base, ["runtime", "state"]),
        (
            base / "runtime",
            [
                "readpaper-publication.json",
                QUEUE + ".json",
                QUEUE + ".migrating",
                "readpaper-publication.lock",
                QUEUE + ".lock",
            ],
        ),
        (base / "state", ["readpaper-publication", QUEUE]),
    ):
        if folder.is_symlink() or any((folder / name).is_symlink() for name in names):
            raise ValueError("Expected local publication folders and files without links")
    target = _settings(vault)
    runtime = target.parent
    old = resolve_under(runtime, "readpaper-publication.json")
    intent = resolve_under(runtime, QUEUE + ".migrating")
    if not old.exists() and not intent.exists():
        return
    if target.is_file() and not intent.exists() and not _object(old).get("enabled"):
        return
    # Old Core holds this lock while publishing. Never allow two active generations.
    with FileLock(old.with_suffix(".lock")), FileLock(target.with_suffix(".lock")):
        prior = _object(old) if old.exists() else {}
        if target.is_file():
            if prior.get("enabled"):
                raise ValueError("Legacy publication was re-enabled. Pause it before continuing.")
            if intent.exists():
                if _object(intent) != _object(target):
                    raise ValueError("Conflicting publication migration. Review locally.")
                intent.unlink()
            return
        if not intent.exists():
            if prior.get("replaced_by"):
                raise ValueError("Missing v2 settings. Restore the publication backup.")
            config = {**prior, "queue_schema": 2}
            if cloud_bridge.active(vault):
                config["cloud_only"] = True
            atomic_json(intent, config)
        config = _object(intent)
        if config.get("queue_schema") != 2:
            raise ValueError("Unexpected queue schema")
        atomic_json(old, {"enabled": False, "replaced_by": QUEUE})
        source = resolve_under(vault, ".paperflow", "state", "readpaper-publication")
        dest = resolve_under(vault, ".paperflow", "state", QUEUE)
        if source.exists():
            if not source.is_dir() or dest.exists():
                raise ValueError("Conflicting publication queues. Restore from backup.")
            source.rename(dest)
        intent.replace(target)


def _outbox(vault: Path, config: dict) -> Path:
    folder = resolve_under(
        vault,
        ".paperflow",
        "state",
        QUEUE,
        sha256_bytes(config["remote"].encode()),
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
    if action != "status":
        migrate_publication(vault)
    path = _settings(vault)
    if action == "status" and not path.exists():
        legacy = resolve_under(vault, ".paperflow", "runtime", "readpaper-publication.json")
        if legacy.is_file():
            return {**_object(legacy), "migration_required": True}
    # Settings and receipts are atomically replaced. A status read need not wait for Git.
    with nullcontext() if action == "status" else FileLock(path.with_suffix(".lock")):
        config = _object(path) if path.is_file() else {"enabled": False}
        if action in {"enable", "resume"}:
            if cloud_bridge.active(vault):
                config["cloud_only"] = True
            elif config.get("cloud_only"):
                if action == "resume":
                    raise ValueError("Restore the cloud binding before resuming queued replies")
                # Explicitly enabling a destination after removing a binding is
                # the only way to switch *new* work back to a local publisher.
                config.pop("cloud_only")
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
                queue_schema=2,
                enabled=True,
                repository=str(repo),
                remote=remote,
                history={"state": "pending"},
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
                **_queue_summary(folder),
                "last_result": _object(state) if state.is_file() else None,
            }
        return config


def enqueue_turn(vault: Path, turn: dict, *, include_existing: bool = False) -> None:
    migrate_publication(vault)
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


def _cloud_checkout(config: dict) -> Path:
    """Only trust a clean client mirror of the configured public archive."""
    repo = Path(config["repository"])
    trusted = {
        "https://github.com/threeyang3/ReadPaper",
        "https://github.com/threeyang3/ReadPaper.git",
    }
    if (
        config["remote"] not in trusted
        or _remote(repo) != config["remote"]
        or _git(repo, "remote", "get-url", "origin") not in trusted
        or _git(repo, "symbolic-ref", "--short", "HEAD") != "main"
        or _git(repo, "status", "--porcelain")
        or _git(repo, "rev-parse", "HEAD") != _git(repo, "rev-parse", "refs/remotes/origin/main")
    ):
        raise ValueError("Wait for a clean public ReadPaper checkout before publishing")
    return repo


class _ReviewRequired(ValueError):
    """The archived turn is retained locally and needs a separate decision."""


def _eligible(config: dict, vault: Path, turn: dict, catalog: dict) -> None:
    # Prior consent for local publication does not authorize replaying the
    # entire local discussion history to a newly bound cloud account.
    since = max(
        parse_aware_datetime(config["since"]),
        parse_aware_datetime(cloud_bridge.bound_at(vault)),
    )
    if parse_aware_datetime(turn["discussed_at"]) < since:
        raise _ReviewRequired("Reply predates cloud or publication consent; kept locally")
    if turn["paper_uid"] not in catalog:
        raise _ReviewRequired("Paper is absent from public ReadPaper; keeping the reply local")


def _public_turn(config: dict, vault: Path, item: dict) -> dict:
    turn, _ = _read_turn(vault, item)
    # Existing public papers only. No private record, title, URL, exact
    # timestamp, file path, credentials, source PDF or annotations on this wire.
    _eligible(config, vault, turn, _catalog(_cloud_checkout(config)))
    projection = {key: turn[key] for key in cloud_turn.FIELDS}
    projection["answer"] = nested_discussion_answer(turn)
    return projection


def _cloud_publish(config: dict, vault: Path, job: Path, item: dict) -> str | None:
    """A queued reply is not a publication. Wait for an exact commit receipt."""
    key = item["id"]

    def send(payload: dict, fingerprint: str) -> dict:
        try:
            response = cloud_bridge.request(vault, payload)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
            raise ValueError("Public reply transport unavailable; kept in queue") from None
        if (
            not isinstance(response, dict)
            or response.get("id") != key
            or response.get("sha256") != fingerprint
        ):
            raise ValueError("Public reply receipt does not match")
        return response

    reply = {"status": "missing"}
    if "cloud_sha256" in item:
        fingerprint = cloud_turn.digest(item["cloud_sha256"])
        reply = send({"op": "receipt", "id": key, "sha256": fingerprint}, fingerprint)
    if reply["status"] == "missing":
        turn = _public_turn(config, vault, item)
        fingerprint = cloud_turn.validate(turn)
        if item.get("cloud_sha256", fingerprint) != fingerprint:
            raise ValueError("Local public reply changed during handoff")
        # Persist intent before transport. A restart or uncertain result polls
        # the existing job and never switches it back to a second Git writer.
        item["cloud_sha256"] = fingerprint
        atomic_json(job, item)
        reply = send({"op": "publish", "turn": turn}, fingerprint)
    if reply.get("status") == "failed":
        raise _FinalFailure(
            "Cloud publication stopped. Check the remote record before explicit retry."
        )
    if reply.get("status") == "queued":
        item.pop("error", None)
        item["retry_after"] = time.time() + 60
        atomic_json(job, item)
        return None
    commit = reply.get("commit")
    if (
        reply.get("status") != "published"
        or not isinstance(commit, str)
        or not re.fullmatch("[a-f0-9]{40}", commit)
    ):
        raise ValueError("Cloud publisher did not confirm a commit; check the server queue")
    return commit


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
        cloud = cloud_bridge.active(vault)
        if config.get("cloud_only") and not cloud:
            raise ValueError("Missing cloud binding; local Git fallback disabled")
        source = nullcontext(_cloud_checkout(config)) if cloud else _remote_main(config)
        with source as stage:
            missing, report = missing_history(vault, stage)
            report["checked_commit"] = _git(stage, "rev-parse", "HEAD")
            if cloud:
                catalog = _catalog(stage)
                report["review_required"] = 0
        for item in missing:
            if cloud:
                try:
                    turn, _ = _read_turn(vault, item)
                    _eligible(config, vault, turn, catalog)
                except _ReviewRequired:
                    report["review_required"] += 1
                    continue
                except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                    report["errors"][item["id"]] = "Local source verification failed"
                    continue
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


class _FinalFailure(_ReviewRequired):
    """No polling of a terminal receipt until an operator requests retry."""


def _queue_summary(folder: Path) -> dict:
    result = {"pending": 0, "retryable": [], "review": [], "invalid": 0}
    for job in (folder / "pending").glob("*.json"):
        result["pending"] += 1
        try:
            if job.is_symlink() or not re.fullmatch(r"[a-f0-9]{64}", job.stem):
                raise ValueError()
            item = _object(job)
            if item.get("id") != job.stem:
                raise ValueError()
            if item.get("review_required"):
                result["retryable" if item.get("terminal") else "review"].append(job.stem)
        except (OSError, ValueError):
            result["invalid"] += 1
    return result


def retry_turn(vault: Path, key: str) -> dict:
    """Explicit recovery only. Recheck public eligibility before any retransmission."""
    if not re.fullmatch(r"[a-f0-9]{64}", key):
        raise ValueError("Invalid publication ID")
    migrate_publication(vault)
    path = _settings(vault)
    with FileLock(path.with_suffix(".lock")):
        config = _object(path)
        if not (config.get("enabled") and config.get("cloud_only") and cloud_bridge.active(vault)):
            raise ValueError("An enabled cloud publisher is required")
        folder = _outbox(vault, config)
        job = resolve_under(folder, "pending", key + ".json")
        item = _object(job)
        if item.get("id") != key or not (item.get("review_required") and item.get("terminal")):
            raise ValueError("Only terminal failed jobs may be retried")
        turn = _public_turn(config, vault, item)
        fingerprint = cloud_turn.validate(turn)
        if fingerprint != item.get("cloud_sha256"):
            raise ValueError("Local public reply changed")
        response = cloud_bridge.request(vault, {"op": "retry", "turn": turn})
        if response.get("id") != key or response.get("sha256") != fingerprint:
            raise ValueError("Publication receipt mismatch")
        state = response.get("status")
        result = dict(id=key, paper_uid=item["paper_uid"], status=state, at=iso_utc())
        if state == "published" and re.fullmatch("[a-f0-9]{40}", str(response.get("commit"))):
            result["commit"] = response["commit"]
            atomic_json(folder / "last-result.json", result)
            job.unlink()
        elif state == "queued":
            for field in ("terminal", "review_required", "error"):
                item.pop(field, None)
            item["retry_after"] = time.time() + 60
            atomic_json(job, item)
            atomic_json(folder / "last-result.json", result)
        else:
            raise ValueError("Cloud did not confirm retry. Check remote status.")
        return result


def publish_pending(vault: Path, *, startup: bool = False) -> None:
    migrate_publication(vault)
    path = _settings(vault)
    if not path.exists():
        return
    with FileLock(path.with_suffix(".lock")):
        config = _object(path)
        if not config.get("enabled"):
            return
        if cloud_bridge.active(vault) and not config.get("cloud_only"):
            config["cloud_only"] = True
            atomic_json(path, config)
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
                if item.get("review_required") or time.time() < item.get("retry_after", 0):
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
                if cloud_bridge.active(vault):
                    commit = _cloud_publish(config, vault, job, item)
                    if commit is None:
                        result["status"] = "queued"
                    else:
                        result["commit"] = commit
                elif config.get("cloud_only") or "cloud_sha256" in item:
                    raise ValueError("Missing cloud binding; local Git fallback disabled")
                else:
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
                    if isinstance(exc, _ReviewRequired):
                        item["review_required"] = True
                        result["status"] = "review-required"
                        if isinstance(exc, _FinalFailure):
                            item["terminal"] = True
                            result["status"] = "failed"
                    atomic_json(job, item)
                result["error"] = str(exc)
            atomic_json(folder / "last-result.json", result)
            if "commit" in result:
                job.unlink()
