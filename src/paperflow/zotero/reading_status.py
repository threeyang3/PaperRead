"""Read-only state for the Zotero reader. No Git, PDF hashing or publication locks."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

from paperflow.ai.evidence_review import load_review
from paperflow.revisions import load_comparison
from paperflow.security.paths import resolve_under
from paperflow.utils import sha256_bytes
from paperflow.zotero.paper_import import MAX_PDF_BYTES
from paperflow.zotero.store import standalone

_ID = re.compile(r"[0-9a-f]{64}")


def _object(root: Path, path: Path) -> dict[str, Any]:
    """A damaged or absent optional receipt must not break the reader."""
    try:
        if path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file():
            return {}
        if path.stat().st_size > 4 * 1024 * 1024:
            return {}
        value = json.loads(path.read_bytes())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, RuntimeError):
        return {}


@lru_cache(maxsize=2048)
def _entry(root: Path, path: Path, stamp: tuple[int, ...]) -> tuple[str, int, str, bool] | None:
    # Cache only routing metadata. Never retain private prose or raw error details.
    item = _object(root, path)
    version = item.get("source_version")
    if (
        item.get("id") != path.stem
        or type(version) is not int
        or version < 1
        or not isinstance(item.get("paper_uid"), str)
    ):
        return None
    return item["paper_uid"], version, str(item.get("pdf_sha256") or ""), bool(item.get("error"))


def _entries(root: Path, folder: Path, uid: str) -> Iterator[tuple[int, str, bool]]:
    try:
        if folder.is_symlink() or not folder.resolve().is_relative_to(root):
            return
        for path in folder.glob("*.json"):
            if not _ID.fullmatch(path.stem):
                continue
            try:
                info = path.lstat()
            except OSError:
                continue
            stamp = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            entry = _entry(root, path, stamp)
            if entry and entry[0] == uid:
                yield entry[1:]
    except (OSError, RuntimeError):
        return


def _analysis_status(
    paper: dict[str, Any], analysis: dict[str, Any], jobs: list[dict[str, Any]]
) -> str:
    # A usable analysis survives later questions and failed attempts to refresh it.
    saved = analysis.get("status")
    if saved == "complete" or (
        saved == "not-analyzed" and paper.get("ai_analysis_status") == "complete"
    ):
        return "complete"
    digest = paper.get("system_content_hash")
    attempts = [
        job["status"]
        for job in jobs
        if job["kind"] == "analysis"
        and (
            not digest or not job.get("source_content_hash") or job["source_content_hash"] == digest
        )
    ]
    if any(state in {"running", "cancellation-requested"} for state in attempts):
        return "running"
    if "queued" in attempts:
        return "pending"
    if attempts and attempts[0] in {"failed", "interrupted"}:
        return "failed"
    return "failed" if saved in {"failed", "analysis-unavailable"} else "pending"


def _pdf_ready(pdf: Path) -> bool:
    # Presence and a valid header are sufficient for the UI. Transfer and import
    # still independently verify the full PDF digest before using its contents.
    if not pdf.is_file() or not 5 < pdf.stat().st_size <= MAX_PDF_BYTES:
        return False
    with pdf.open("rb") as stream:
        return stream.read(5) == b"%PDF-"


def reading_status(
    root: Path,
    uid: str,
    paper: dict[str, Any],
    analysis: dict[str, Any],
    jobs: list[dict[str, Any]],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "analysis_status": _analysis_status(paper, analysis, jobs),
        "discussion_count": 0,
        "pdf_ready": False,
        "handoff_prepared": False,
        "publication_enabled": False,
        "publication_pending": 0,
        "publication_failed": False,
        "publication_last_success": False,
        "review": None,
    }
    digest = str(paper.get("system_content_hash") or "")
    if uid and paper.get("paper_pdf_path"):
        try:
            pdf = resolve_under(root, *Path(paper["paper_pdf_path"]).parts)
            version = int(paper.get("paper_arxiv_version") or 1)
            filename = re.fullmatch(r"v([1-9][0-9]*)\.pdf", pdf.name, re.IGNORECASE)
            if pdf.suffix.lower() == ".pdf" and (not filename or int(filename[1]) == version):
                result["pdf_ready"] = _pdf_ready(pdf)
                if digest:
                    turns = pdf.with_suffix(".reading") / "turns"
                    result["discussion_count"] = sum(
                        v == version and sha == digest for v, sha, _ in _entries(root, turns, uid)
                    )
        except (OSError, ValueError, TypeError, RuntimeError):
            pass
    if standalone(root):
        return result
    if comparison := load_comparison(root, paper):
        result["version_comparison"] = comparison
    if uid and result["analysis_status"] == "complete":
        result["review"] = load_review(root, paper)

    # Read the persisted settings directly. Importing the publication worker here
    # would load the entire analysis and PDF pipeline on the first pane refresh.
    runtime = root / ".paperflow/runtime"
    settings = runtime / "readpaper-publication.json"
    config = _object(root, settings)
    # Do not promise privacy when the on-disk setting could not be read.
    try:
        if settings.exists() or settings.is_symlink():
            enabled = config.get("enabled")
            result["publication_enabled"] = enabled if isinstance(enabled, bool) else None
    except OSError:
        result["publication_enabled"] = None
    if not uid:
        return result
    handoff = _object(root, runtime / "gpt-pro-handoff.json")
    result["handoff_prepared"] = (
        handoff.get("paper_uid") == uid
        and handoff.get("provider") in ("chatgpt-web", "gemini-web", "deepseek-web")
        and (not handoff.get("pdf_sha256") or handoff["pdf_sha256"] == digest)
        and (
            not handoff.get("source_version")
            or handoff["source_version"] == (paper.get("paper_arxiv_version") or 1)
        )
    )
    if not isinstance(config.get("remote"), str) or not config["remote"]:
        return result
    try:
        # Same destination namespace as readpaper_publication._outbox.
        folder = resolve_under(
            root,
            ".paperflow",
            "state",
            "readpaper-publication",
            sha256_bytes(config["remote"].encode()),
        )
    except (OSError, ValueError, RuntimeError):
        return result
    for _, _, failed in _entries(root, folder / "pending", uid):
        result["publication_pending"] += 1
        result["publication_failed"] |= failed
    # This receipt belongs to the destination, not necessarily to this paper.
    last = _object(root, folder / "last-result.json")
    if last.get("paper_uid") == uid and _ID.fullmatch(str(last.get("id") or "")):
        result["publication_failed"] |= bool(last.get("error"))
        result["publication_last_success"] = not last.get("error") and bool(
            re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", str(last.get("commit") or ""))
        )
    return result
