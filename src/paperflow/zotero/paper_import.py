"""Shared import operations for Zotero and verified local ReadPaper archives.

Callers serialize changes under the vault pipeline lock or standalone staging lock.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from paperflow.security.artifacts import PermissionGuard
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json, sha256_file
from paperflow.zotero.store import checked_paper_path, paper_component, runtime_root

MAX_PDF_BYTES = 100 * 1024 * 1024


def _canonical_paper_from_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Normalize public Zotero object data into the standalone paper record.

    The plugin is the only component allowed to inspect Zotero objects.  Core
    receives a deliberately small, JSON-only snapshot and stores only the
    canonical PaperMetadata-compatible fields needed by the AI pipeline.
    """
    if not isinstance(snapshot, dict):
        raise ValueError("paper snapshot must be an object")
    paper_uid = str(snapshot.get("paper_uid") or "").strip()
    title = str(snapshot.get("paper_title") or "").strip()
    if not paper_uid or not title:
        raise ValueError("paper_uid and paper_title are required")
    authors = snapshot.get("paper_authors") or []
    if isinstance(authors, str):
        authors = [authors]
    if not isinstance(authors, list) or any(len(str(value)) > 500 for value in authors):
        raise ValueError("paper_authors must be a list of short strings")
    allowed = (
        "paper_uid",
        "paper_source",
        "paper_arxiv_id",
        "paper_arxiv_version",
        "paper_doi",
        "paper_title",
        "paper_title_display",
        "paper_authors",
        "paper_first_author",
        "paper_year",
        "paper_submitted_date",
        "paper_updated_date",
        "paper_published_venue",
        "paper_primary_category",
        "paper_categories",
        "paper_abstract",
        "paper_pdf_url",
        "paper_abs_url",
        "paper_project_url",
        "paper_code_url",
        "paper_dataset_url",
    )
    unknown = sorted(set(snapshot) - set(allowed))
    if unknown:
        raise ValueError(f"unsupported paper snapshot fields: {', '.join(unknown)}")
    value = {key: snapshot[key] for key in allowed if key in snapshot}
    value["paper_uid"] = paper_uid
    value["paper_title"] = title
    value["paper_authors"] = [str(item).strip() for item in authors if str(item).strip()]
    if value.get("paper_categories") is None:
        value["paper_categories"] = []
    elif not isinstance(value["paper_categories"], list):
        raise ValueError("paper_categories must be a list")
    value.setdefault("paper_source", "zotero")
    value.setdefault("paper_arxiv_version", 1)
    value.setdefault("paper_abstract", "")
    value["artifact_permission"] = "RAW_VERSIONED"
    return value


def merge_paper_snapshot(
    root: Path,
    snapshot: dict[str, Any],
    *,
    project_hub: bool,
    check_pdf: bool = False,
) -> dict[str, Any]:
    value = _canonical_paper_from_snapshot(snapshot)
    paper_uid = str(value["paper_uid"])
    target = checked_paper_path(root, paper_uid)
    target.parent.mkdir(parents=True, exist_ok=True)
    conflicts: dict[str, dict[str, Any]] = {}
    existing: dict[str, Any] = {}
    if target.is_file():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"existing paper record is invalid: {target}") from exc
        if not isinstance(existing, dict):
            raise ValueError("existing paper record must be an object")
        if existing.get("paper_uid") != paper_uid:
            raise ValueError("existing paper record belongs to a different paper")
        conflicts = {
            key: {"existing": existing[key], "incoming": value[key]}
            for key in value
            if key in existing
            and existing[key] not in ("", [], None)
            and value[key] not in ("", [], None)
            and existing[key] != value[key]
            and key not in {"artifact_permission"}
        }
        merged = dict(existing)
        for key, incoming in value.items():
            if key not in merged or merged[key] in ("", [], None):
                merged[key] = incoming
        if conflicts:
            review = (
                runtime_root(root)
                / "manual-review"
                / f"{paper_component(paper_uid)}-zotero-import.json"
            )
            review.parent.mkdir(parents=True, exist_ok=True)
            atomic_json(review, {"paper_uid": paper_uid, "conflicts": conflicts, "incoming": value})
        # A different revision is only a candidate. Its metadata (even fields
        # that used to be blank) must not leak into the current paper.
        value = existing if "paper_arxiv_version" in conflicts else merged
        status = "reused" if not conflicts else "manual-review"
    else:
        status = "imported"
    if project_hub:
        _ensure_paper_hub(root, value, changed=value != existing)
    if value != existing:
        PermissionGuard(root).authorize(target, "RAW_VERSIONED")
        atomic_json(target, value)
    digest = ""
    if (
        check_pdf
        and value.get("paper_pdf_path")
        and (not project_hub or value.get("system_content_hash"))
    ):
        pdf = resolve_under(root, *Path(value["paper_pdf_path"]).parts)
        if pdf.is_file():
            actual = sha256_file(pdf)
            if not project_hub or value["system_content_hash"] == actual:
                digest = actual
    return {
        "ok": True,
        "pdf_sha256": digest,
        "source_version": value.get("paper_arxiv_version", 1),
        "paper_uid": paper_uid,
        "status": status,
        "path": target.relative_to(root).as_posix(),
        "conflicts": sorted(conflicts),
    }


def _ensure_paper_hub(root: Path, record: dict[str, Any], *, changed: bool) -> None:
    from paperflow.config import load_config
    from paperflow.obsidian.artifacts import ensure_user_note
    from paperflow.obsidian.frontmatter import read_note
    from paperflow.paths.service import preview_record_paths
    from paperflow.pipeline.render import render_record

    cfg = load_config(root)
    assert cfg.workspace is not None
    relative = (
        record.get("note_path")
        or preview_record_paths(root, cfg.workspace, record)["note"]["new_path"]
    )
    note = resolve_under(root, *Path(relative).parts)
    if note.suffix.lower() != ".md":
        raise ValueError("configured paper homepage must be Markdown")
    if note.is_file():
        if read_note(note)[0].get("paper_uid") != record["paper_uid"]:
            raise ValueError("destination homepage belongs to a different paper")
        if record.get("note_path") and not changed:
            return
    record["note_path"] = relative
    record.setdefault("system_import_method", "zotero")
    ensure_user_note(root, cfg.workspace, record, locale=cfg.ui_locale.locale)
    render_record(cfg, record)


def store_verified_pdf(
    root: Path,
    paper_uid: str,
    part: Path,
    digest: str,
    *,
    item_key: str = "",
    project_hub: bool = False,
) -> dict[str, Any]:
    component = paper_component(paper_uid)
    paper_path = checked_paper_path(root, paper_uid)
    record: dict[str, Any] = {}
    if paper_path.is_file():
        stored = json.loads(paper_path.read_text(encoding="utf-8"))
        if not isinstance(stored, dict) or stored.get("paper_uid") != paper_uid:
            raise ValueError("stored paper identity does not match the PDF upload")
        record = stored
    target = root / "documents/zotero" / f"{component}.pdf"
    vault_backed = (root / ".paperflow/workspace.yaml").is_file()
    if vault_backed and record:
        from paperflow.paths.service import preview_record_paths
        from paperflow.workspace import load_workspace_settings

        relative = str(record.get("paper_pdf_path") or "")
        if not relative:
            _, settings = load_workspace_settings(root)
            relative = preview_record_paths(root, settings, record)["pdf"]["new_path"]
        target = resolve_under(root, *Path(relative).parts)
        if target.suffix.casefold() != ".pdf":
            raise ValueError("configured paper path is not a PDF")
    result = {"ok": True, "paper_uid": paper_uid, "sha256": digest, "item_key": item_key}
    exists = target.is_file()
    pinned_hash = record.get("system_content_hash") if vault_backed else None
    if (pinned_hash and pinned_hash != digest) or (exists and sha256_file(target) != digest):
        conflict_dir = part.parent if vault_backed else target.parent
        conflict = conflict_dir / f"{component}-conflict-{digest[:12]}.pdf"
        part.replace(conflict)
        return {**result, "status": "manual-review", "path": conflict.relative_to(root).as_posix()}
    if exists:
        status = "reused"
    else:
        PermissionGuard(root).authorize(target, "RAW_VERSIONED")
        target.parent.mkdir(parents=True, exist_ok=True)
        part.replace(target)
        status = "stored"
    relative_path = target.relative_to(root).as_posix()
    updated = bool(record) and (
        not record.get("paper_pdf_path") or (vault_backed and not pinned_hash)
    )
    if updated:
        record["paper_pdf_path"] = relative_path
        if vault_backed:
            record["system_content_hash"] = digest
    if record and project_hub:
        had_note_path = bool(record.get("note_path"))
        _ensure_paper_hub(root, record, changed=updated)
        updated = updated or not had_note_path
    if updated:
        atomic_json(paper_path, record)
    return {**result, "status": status, "path": relative_path}
