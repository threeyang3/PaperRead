"""On-demand local health checks. No SSH, publication, repair or Zotero database access."""

from pathlib import Path
from typing import Any

from paperflow.build_info import compatible, runtime_identity
from paperflow.obsidian.artifacts import artifact_path
from paperflow.obsidian.onboarding import check_core
from paperflow.paths.service import vault_paper_record_path
from paperflow.readpaper import _object
from paperflow.readpaper_publication import configure_publication
from paperflow.readpaper_sync import status
from paperflow.reading import load_reading
from paperflow.security.paths import resolve_under
from paperflow.utils import sha256_file
from paperflow.workspace import load_workspace_settings
from paperflow.zotero.mapping_index import mapping_for_paper


def inspect_archive(root: Path, uid: str | None = None, *, summary: bool = False) -> dict[str, Any]:
    state = status(root)
    _, settings = load_workspace_settings(root)
    expected = state.get("papers", {})
    ids = set(expected) | set(state.get("pending_pdfs", [])) | set(state.get("cloud_paused", {}))
    if uid is not None:
        if uid not in ids:
            raise ValueError("Select a paper in the active sync or repair queue")
        ids = {uid}
    build = runtime_identity()
    try:
        core = check_core(root)
        service = "ready" if compatible(core) else "upgrade-required"
    except (OSError, ValueError, RuntimeError):
        core, service = {}, "offline"
    try:
        public = configure_publication(root, "status")
        queue = {
            k: public.get(k)
            for k in ("enabled", "cloud_only", "pending", "invalid", "migration_required")
        }
        queue.update({k: len(public.get(k, [])) for k in ("review", "retryable")})
    except (ValueError, OSError, RuntimeError, KeyError, TypeError):
        queue = {"invalid": 1}
    rows = []
    for key in sorted(ids):
        issues = []
        row = dict(paper_uid=key, issues=issues)
        if key in state.get("cloud_paused", {}):
            issues.append("paused")
        if key in state.get("pending_pdfs", []):
            issues.append("waiting")
        if key in state.get("errors", {}):
            issues.append("sync-error")
        if key in expected:
            try:
                rec = _object(vault_paper_record_path(root, key))
                digest = expected[key]["pdf_sha256"]
                path = resolve_under(root, *Path(rec["paper_pdf_path"]).parts)
                if (
                    rec["paper_uid"] != key
                    or not path.is_file()
                    or not (sha256_file(path) == digest == rec["system_content_hash"])
                ):
                    issues.append("pdf")
                hub = resolve_under(root, *Path(rec["note_path"]).parts)
                body = hub.read_text(encoding="utf-8") if hub.is_file() else ""
                if not body:
                    issues.append("hub")
                analysis = artifact_path(root, settings, rec, "ai_analysis_note")
                view = analysis.read_text(encoding="utf-8") if analysis.is_file() else ""
                notes, turns = load_reading(root, rec)
                if (notes or turns) and not view:
                    issues.append("reading-page")
                if any(not p.is_file() for p in notes):
                    issues.append("reading-source")
                assets = (rec.get("extraction") or {}).get("visual_assets", [])
                if any(not resolve_under(root, *Path(a["path"]).parts).is_file() for a in assets):
                    issues.append("figure-file")
                if assets and not any(a["path"] in body + view for a in assets):
                    issues.append("figure-link")
                if not mapping_for_paper(root, key):
                    issues.append("zotero-mapping")
                row.update(analysis_page=bool(view), reading_notes=len(notes), turns=len(turns))
            except (OSError, ValueError, RuntimeError, KeyError, AttributeError, TypeError):
                issues.append("invalid-local-state")
        rows.append(row)
    problems = [r for r in rows if r["issues"]]
    result = dict(
        enabled=state.get("enabled"),
        checked=len(rows),
        archived=len(expected),
        processed=len(state.get("cloud_done", {})),
        issues=len(problems),
        first_issue=problems[0] if problems else None,
        paused=len(state.get("cloud_paused", {})),
        waiting=len(state.get("pending_pdfs", [])),
        sync_errors=len(state.get("errors", {})),
        revision=state.get("revision"),
        checked_at=state.get("checked_at"),
        cloud_checked_at=state.get("cloud_checked_at"),
        discovery=state.get("discovery"),
        publication=queue,
        core=service,
        expected_build=build["build_id"],
        running_build=core.get("build_id"),
        workers=core.get("readpaper_workers", {}),
    )
    if not summary:
        result["papers"] = rows
    return result
