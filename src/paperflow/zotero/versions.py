"""Explicitly promote a verified staged Zotero PDF. Caller holds staging and Vault locks."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from paperflow.config import load_config
from paperflow.models import PaperMetadata
from paperflow.obsidian.artifacts import artifact_path
from paperflow.paths.service import preview_record_paths
from paperflow.pdf_resolver import resolve_current_pdf, resolve_indexed_versions, validate_pdf_file
from paperflow.pipeline.import_paper import import_paper
from paperflow.revisions import save_comparison
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_write, sha256_bytes
from paperflow.zotero.mapping_index import mapping_for_item
from paperflow.zotero.paper_import import MAX_PDF_BYTES
from paperflow.zotero.store import (
    checked_paper_path,
    paper_component,
    read_paper_record,
    runtime_root,
)


def _managed(root: Path, path: Path) -> Path:
    if resolve_under(root, *path.relative_to(root).parts) != path:
        raise ValueError("版本升级不能使用重定向路径。")
    return path


def confirm_version(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    if body.get("confirmed") is not True or not (root / ".paperflow/workspace.yaml").is_file():
        raise ValueError("请明确确认升级当前论文库中的版本。")
    uid, key = str(body.get("paper_uid") or ""), str(body.get("item_key") or "")
    if not re.fullmatch(r"arxiv:(?:[0-9]{4}\.[0-9]{4,5}|[a-z.-]+/[0-9]{7})", uid, re.I):
        raise ValueError("需要可验证的 arXiv 论文标识。")
    if not re.fullmatch(r"[A-Za-z0-9-]{1,80}", key):
        raise ValueError("无效的条目标识。")
    mapping = mapping_for_item(root, key, read_only=True) or {}
    ref = mapping.get("zotero") or {}
    if (
        mapping.get("paper_uid") != uid
        or ref.get("item_key") != key
        or not body.get("library_id")
        or str(ref.get("library_id")) != str(body["library_id"])
    ):
        raise ValueError("论文与已关联的个人文库条目不符。")
    record = read_paper_record(_managed(root, checked_paper_path(root, uid)), uid)
    before, version = body.get("previous_version"), body.get("source_version")
    digest = str(body.get("pdf_sha256") or "")
    if (
        type(before) is not int
        or type(version) is not int
        or not 1 <= before < version <= 9999
        or before != record.get("paper_arxiv_version")
        or not re.fullmatch("[a-f0-9]{64}", digest)
    ):
        raise ValueError("请确认当前版本和待升级的更高版本。")
    previous = resolve_current_pdf(root, uid, record)
    if (
        previous.version != before
        or previous.sha256 != record.get("system_content_hash")
        or previous.sha256 != body.get("previous_sha256")
        or previous.relative_path != record.get("paper_pdf_path")
        or previous.sha256 == digest
    ):
        raise ValueError("PDF 内容与之前的确认不符，或两版 PDF 完全相同。")
    component = paper_component(uid)
    pending = _managed(
        root, runtime_root(root) / "manual-review" / f"{component}-zotero-import.json"
    )
    request = json.loads(pending.read_bytes())
    incoming = request.get("incoming") if isinstance(request, dict) else None
    if (
        not isinstance(incoming, dict)
        or request.get("paper_uid") != uid
        or incoming.get("paper_uid") != uid
        or incoming.get("paper_arxiv_id") != uid[6:]
        or incoming.get("paper_arxiv_version") != version
    ):
        raise ValueError("暂存的书目信息已变更，请重新选择新版 PDF。")
    # Keep stable identity fields and missing metadata. Only public, validated
    # bibliographic values may advance with this explicitly selected revision.
    updates = {
        k: v
        for k, v in incoming.items()
        if k in PaperMetadata.model_fields
        and v not in (None, [], "")
        and k not in ("paper_source", "paper_year", "paper_submitted_date")
    }
    metadata = PaperMetadata.model_validate({**record, **updates})
    staged = _managed(
        root,
        runtime_root(root)
        / "staging"
        / "zotero"
        / component
        / f"{component}-conflict-{digest[:12]}.pdf",
    )
    if not staged.is_file() or staged.stat().st_size > MAX_PDF_BYTES:
        raise ValueError("新版 PDF 暂存文件缺失或超限，请重新准备。")
    candidate = validate_pdf_file(root, uid, version, staged, expected_sha256=digest)
    cfg = load_config(root)
    assert cfg.workspace is not None
    fresh = metadata.model_dump(mode="json")
    if artifact_path(root, cfg.workspace, fresh, "user_note") != artifact_path(
        root, cfg.workspace, record, "user_note"
    ):
        raise ValueError("升级会改变用户笔记位置，请先核对路径规则。")
    indexed = resolve_indexed_versions(root, uid)
    if any(v > before for v in indexed):
        raise ValueError("已有较新版本的 PDF 索引，请先核对。")
    relative = preview_record_paths(root, cfg.workspace, fresh)["pdf"]["new_path"]
    target = _managed(root, root / relative)
    if (
        target.suffix.lower() != ".pdf"
        or target == previous.path
        or target.exists()
        or target.is_symlink()
    ):
        raise ValueError("新版 PDF 目标路径已占用或未按版本区分。")
    folder = artifact_path(root, cfg.workspace, record, "ai_analysis_note").parent
    save_comparison(root, record, previous, candidate, folder)
    # Copy from the verified staging area, never move or overwrite the old PDF.
    content = staged.read_bytes()
    if sha256_bytes(content) != digest:
        raise ValueError("暂存的 PDF 已改变。")
    atomic_write(target, content, overwrite=False)
    try:
        current = validate_pdf_file(root, uid, version, target, expected_sha256=digest)
        import_paper(
            cfg,
            uid,
            metadata_override=metadata,
            run_ai=False,
            force=True,
            import_method="zotero",
            reuse_local_assets=True,
            verified_revision=current,
        )
    except Exception:
        # Remove only an uncommitted file created by this attempt, never an
        # external edit or a PDF already referenced by the current record.
        active = read_paper_record(checked_paper_path(root, uid), uid)
        if (
            active.get("paper_arxiv_version") == before
            and target.is_file()
            and not target.is_symlink()
            and target.read_bytes() == content
        ):
            target.unlink()
        raise
    staged.unlink(missing_ok=True)
    return {
        "ok": True,
        "paper_uid": uid,
        "status": "upgraded",
        "source_version": version,
        "pdf_sha256": digest,
    }
