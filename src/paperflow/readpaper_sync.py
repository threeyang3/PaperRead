"""Opt-in background consumption of an existing ReadPaper checkout."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from paperflow.git_runtime import git_runtime
from paperflow.ai.web_exchange import MAX_RESULT_BYTES, WEB_PROVIDERS, parse_web_packet
from paperflow.application import PaperApplicationService
from paperflow.locking import FileLock
from paperflow.readpaper import _catalog, _object, repository_result, sync_catalog
from paperflow.readpaper_import import add_archived_paper
from paperflow.utils import atomic_json, iso_utc, sha256_bytes

INTERVAL = 300


def _file(vault: Path, name: str) -> Path:
    return vault / ".paperflow/runtime" / f"readpaper-auto-{name}"


def _read(path: Path) -> dict[str, Any]:
    return _object(path) if path.is_file() else {}


def _git(repo: Path, *args: str, timeout: int = 30, authenticated: bool = False) -> str:
    git, env = git_runtime()
    helpers = [] if authenticated else ["-c", "credential.helper="]
    if authenticated and any(a.startswith("https://github.com/") for a in args):
        gh = shutil.which("gh", path=env.get("PATH"))
        installed = Path.home() / ".local/bin/gh"
        if not gh and installed.is_file():
            gh = str(installed)
        if gh:
            helpers.extend([
                "-c", "credential.https://github.com.helper=", "-c",
                "credential.https://github.com.helper=!" + shlex.quote(gh) + " auth git-credential",
            ])
    cmd = [
        git or "git",
        "-c",
        f"core.hooksPath={os.devnull}",
        *helpers,
        "-c",
        "credential.interactive=false",
        "-c",
        "core.fsmonitor=false",
        *args,
    ]
    result = subprocess.run(
        cmd,
        cwd=repo,
        capture_output=True,
        text=True,
        errors="replace",
        stdin=subprocess.DEVNULL,
        timeout=timeout,
        env={
            **env,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "false",
            "GCM_INTERACTIVE": "never",
            "GIT_ALLOW_PROTOCOL": "https:file",
            "GIT_MERGE_AUTOEDIT": "no",
        },
    )
    if result.returncode:
        raise ValueError(result.stderr.strip()[-450:] or f"Git {args[0]} failed")
    return result.stdout.strip()


def configure(vault: Path, repo: Path | None, provider: str, *, enabled: bool) -> dict:
    if not (vault / ".paperflow/workspace.yaml").is_file():
        raise ValueError("Select an initialized PaperFlow Vault")
    path = _file(vault, "config.json")
    with FileLock(_file(vault, "sync.lock")):
        config = _read(path)
        if enabled:
            if repo is None or provider not in WEB_PROVIDERS:
                raise ValueError("Select a ReadPaper checkout and web analysis provider")
            repo, vault = repo.resolve(), vault.resolve()
            if repo.is_relative_to(vault) or vault.is_relative_to(repo):
                raise ValueError("Keep the ReadPaper checkout and Vault separate")
            if Path(_git(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
                raise ValueError("Select the root of the ReadPaper Git checkout")
            _catalog(repo)
            branch = _git(repo, "symbolic-ref", "--short", "HEAD")
            upstream = _git(repo, "rev-parse", "--abbrev-ref", "@{upstream}")
            settings = dict(
                repository=str(repo), branch=branch, upstream=upstream, provider=provider
            )
            if any(config.get(k) != v for k, v in settings.items()):
                config = {**settings, "id": uuid4().hex}
        config["enabled"] = enabled
        atomic_json(path, config)
    return status(vault)


def status(vault: Path) -> dict:
    config = _read(_file(vault, "config.json"))
    if not config.get("enabled"):
        return {"enabled": False, "papers": {}}
    state = _read(_file(vault, "state.json"))
    if state.get("id") != config["id"]:
        state = {}
    return {**config, "papers": {}, **state}


def _update_paper(repo: Path, vault: Path, uid: str, provider: str, previous: dict) -> dict:
    added = add_archived_paper(repo, vault, uid)
    digest = ""
    try:
        packet = repository_result(repo, uid, provider)
    except FileNotFoundError:
        pass
    else:
        with packet.open("rb") as stream:
            raw = stream.read(MAX_RESULT_BYTES + 1)
        digest = sha256_bytes(raw)
        if digest != previous.get("analysis_sha256"):
            result = parse_web_packet(raw)
            PaperApplicationService(vault).import_web_result(
                uid, result, expected_provider=provider, preserve_newer=True
            )
    return {"pdf_sha256": added["pdf_sha256"], "analysis_sha256": digest}


def refresh(vault: Path, *, force: bool = False) -> None:
    if not _file(vault, "config.json").is_file():
        return
    current = status(vault)
    if not current["enabled"] or (not force and time.time() < current.get("next_check", 0)):
        return
    with FileLock(_file(vault, "sync.lock")):
        current = status(vault)
        if not current["enabled"] or (not force and time.time() < current.get("next_check", 0)):
            return
        repo = Path(current["repository"])
        previous = current["papers"]
        state = {
            "id": current["id"],
            "papers": previous,
            "errors": {},
            "git": "",
            "checked_at": iso_utc(),
            "revision": "",
        }
        try:
            if (
                _git(repo, "symbolic-ref", "--short", "HEAD") != current["branch"]
                or _git(repo, "rev-parse", "--abbrev-ref", "@{upstream}") != current["upstream"]
            ):
                raise ValueError("ReadPaper checkout branch or upstream changed")
            dirty = _git(repo, "status", "--porcelain")
            if dirty:
                state["git"] = "local-changes"
            else:
                try:
                    _git(
                        repo,
                        "pull",
                        "--ff-only",
                        "--no-rebase",
                        "--no-autostash",
                        "--no-recurse-submodules",
                    )
                    state["git"] = "up-to-date"
                except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                    state["git"] = f"local-cache: {exc}"
            # A dirty checkout has no stable commit identity for its reading material.
            revision = "" if dirty else _git(repo, "rev-parse", "HEAD")
            if not revision or revision != current.get("revision") or current.get("errors"):
                papers = {}
                for entry in _catalog(repo).values():
                    if entry.get("pdf_state") == "archived":
                        uid = entry["paper_uid"]
                        try:
                            papers[uid] = _update_paper(
                                repo, vault, uid, current["provider"], previous.get(uid, {})
                            )
                        except Exception as exc:
                            state["errors"][uid] = str(exc)
                            if uid in previous:
                                papers[uid] = previous[uid]
                state["papers"] = papers
                sync_catalog(repo, vault)
            state["revision"] = revision
        except Exception as exc:
            state["errors"]["checkout"] = str(exc)
        state["next_check"] = time.time() + INTERVAL
        atomic_json(_file(vault, "state.json"), state)
