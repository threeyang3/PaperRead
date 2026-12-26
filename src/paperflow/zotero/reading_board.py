"""Bounded, read-only summaries of papers already linked by the Zotero plugin."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from paperflow.security.paths import resolve_under
from paperflow.zotero.mapping_index import INDEX_SCHEMA_VERSION, index_path, mapping_root
from paperflow.zotero.reading_status import _object, reading_status
from paperflow.zotero.store import checked_paper_path, standalone

if TYPE_CHECKING:
    from paperflow.zotero.core_service import PaperFlowCoreService


_PAGE_SIZE = 32
_KEY = re.compile("[A-Z0-9]{8}")
_MATERIAL = {"text_only", "ocr", "unreadable", "visual"}
_MEASUREMENTS = {"number", "attribution", "attribution_unclear"}


def _summarize(
    service: PaperFlowCoreService, key: str, uid: str, active: dict[str, Any]
) -> dict[str, Any] | None:
    root = service.root
    paper = _object(root, checked_paper_path(root, uid))
    version = paper.get("paper_arxiv_version", 1)
    if paper.get("paper_uid") != uid or type(version) is not int or version < 1:
        return None
    # Do not re-scan the full job history, conversation bindings, git outbox,
    # annotations or historical AI files once per linked paper.
    layers = paper.get("layer_paths")
    if standalone(root) or (isinstance(layers, dict) and layers.get("ai")):
        analysis = service._analysis_summary(uid, aggregate=paper)
    else:
        analysis = {"status": paper.get("ai_analysis_status") or "not-analyzed"}
    jobs = [active] if active.get("paper_uid") == uid else []
    status = reading_status(root, uid, paper, analysis, jobs, board=True)
    review = status["review"] or {}
    missing = {
        entry["section"]
        for entry in review.get("coverage", [])
        if entry.get("question") and entry["status"] in ("missing", "unverified")
    }
    issues = {issue["code"] for issue in review.get("issues", [])}
    experiment = "results" in missing or bool(issues & _MEASUREMENTS)
    # Return only identity and presentation flags. No titles, PDF paths,
    # annotations, saved excerpts, prompts or question/answer text.
    return {
        "item_key": key,
        "paper_uid": uid,
        "version": version,
        "analysis_status": status["analysis_status"],
        "pdf_ready": status["pdf_ready"],
        "needs_material": not status["pdf_ready"] or bool(missing or issues & _MATERIAL),
        "needs_experiment_review": experiment,
        "needs_review": experiment
        or review.get("status") == "needs_review"
        or bool(issues - _MATERIAL),
        "discussion_count": status["discussion_count"],
        "discussion_latest": status.get("discussion_latest", ""),
        "discussion_truncated": status.get("discussion_truncated", False),
    }


def reading_board(
    service: PaperFlowCoreService, library_id: str, *, after: str, selected: str
) -> dict[str, Any]:
    """Use an existing index only. Never repair mappings or enumerate Zotero."""
    if not re.fullmatch(r"[1-9][0-9]{0,14}", library_id) or any(
        key and not _KEY.fullmatch(key) for key in (after, selected)
    ):
        raise ValueError("invalid library or item key")
    root = service.root
    index = _object(root, index_path(root))
    by_item = index.get("by_item_key")
    by_paper = index.get("by_paper_uid")
    if (
        index.get("schema_version") != INDEX_SCHEMA_VERSION
        or not isinstance(by_item, dict)
        or not isinstance(by_paper, dict)
    ):
        return {"ok": True, "indexed": False, "items": [], "next": ""}

    keys = sorted(key for key in by_item if _KEY.fullmatch(key) and key > after)
    page = keys[:_PAGE_SIZE]
    cursor = page[-1] if len(keys) > _PAGE_SIZE else ""
    if selected and selected in by_item and selected not in page:
        page.insert(0, selected)

    active: dict[str, Any] = {}
    if job_id := service.active_job_id:
        try:
            job = service.job(job_id)
            if job.get("kind") == "analysis" and job.get("status") in (
                "running",
                "cancellation-requested",
            ):
                active = job
        except (ValueError, OSError):
            pass

    rows = []
    for key in page:
        name = by_item[key]
        if not isinstance(name, str) or not name.endswith(".json"):
            continue
        try:
            folder = mapping_root(root)
            path = resolve_under(root, *folder.relative_to(root).parts, name)
            if path != folder / name:
                continue
            mapping = _object(root, path)
            ref = mapping.get("zotero")
            uid = mapping.get("paper_uid")
            if (
                not isinstance(ref, dict)
                or ref.get("item_key") != key
                or str(ref.get("library_id")) != library_id
                or not isinstance(uid, str)
                or by_paper.get(uid) != name
            ):
                continue
            if row := _summarize(service, key, uid, active):
                rows.append(row)
        except (OSError, ValueError, TypeError, RuntimeError):
            continue
    return {"ok": True, "indexed": True, "items": rows, "next": cursor}
