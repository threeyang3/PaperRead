"""Reader-focused AI Markdown projection for Zotero attachments.

The projection is a system-managed view of AI Raw data.  It deliberately keeps
metadata in frontmatter, omits repeated author/URL paragraphs, and refuses to
overwrite a user-edited projection unless a caller explicitly chooses a new
output path.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from paperflow.ai.evidence_review import review_markdown
from paperflow.revisions import comparison_markdown
from paperflow.obsidian.frontmatter import dump_frontmatter
from paperflow.obsidian.view_model import reading_view
from paperflow.reading import load_reading, discussion_body
from paperflow.mcp_analysis import mcp_markdown
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json, atomic_write, iso_beijing, safe_slug
from paperflow.zotero.store import data_root, paper_record_path, read_paper_record, standalone
from paperflow.security.artifacts import PermissionGuard


def _text(value: object) -> str:
    return " ".join(str(value or "").split()).strip()


def _authors(record: dict[str, Any]) -> list[str]:
    values = record.get("paper_authors") or record.get("authors") or []
    if isinstance(values, str):
        values = [values]
    names = [_text(value.get("name") if isinstance(value, dict) else value) for value in values]
    names = [value for value in names if value]
    return names[:2] + (["et al."] if len(names) > 2 else [])


def _field(record: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _list(record: dict[str, Any], *keys: str) -> list[str]:
    for key in keys:
        value = record.get(key)
        if isinstance(value, list):
            return [_text(item) for item in value if _text(item)]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
    return []


def _paper_record(root: Path, paper_uid: str) -> dict[str, Any]:
    path = paper_record_path(root, paper_uid)
    if not path.is_file():
        raise FileNotFoundError(f"paper record not found: {paper_uid}")
    value = read_paper_record(path, paper_uid)
    if standalone(root):
        from paperflow.zotero.standalone_ai import load_current_analysis

        selected = load_current_analysis(root, paper_uid, version=value.get("paper_arxiv_version"))
        if isinstance(selected, dict) and isinstance(selected.get("analysis"), dict):
            identity = selected.get("identity") or {}
            value = {
                **value,
                **selected["analysis"],
                "ai_analysis_provider": identity.get("provider", ""),
                "ai_analysis_model": identity.get("model", ""),
                "ai_analysis_profile": identity.get("profile", ""),
                "ai_analyzed_at": selected.get("analyzed_at", ""),
            }
        return value
    from paperflow.data.compose import compose_record

    return compose_record(root, {"paper_uid": paper_uid, "metadata": value}, overlay=value)


def _projection_path(root: Path, paper_uid: str, target: str = "zotero") -> Path:
    safe = safe_slug(paper_uid)
    if target == "obsidian":
        return root / "20 AI Analyses" / f"{safe}.analysis.md"
    if standalone(root):
        return root / "documents/zotero" / f"{safe}.analysis.md"
    return root / ".paperflow/data/zotero/markdown" / f"{safe}.analysis.md"


def _render_state_path(root: Path, paper_uid: str) -> Path:
    return data_root(root) / "derived/ai-render-state" / f"{safe_slug(paper_uid)}.json"


def _figure_lines(root: Path, image: dict[str, Any], pdf: str) -> list[str]:
    source = resolve_under(root, *Path(image["path"]).parts).as_uri()
    page = image["page"]
    location = f"PDF 第 {page} 页"
    if pdf:
        original = resolve_under(root, *Path(pdf).parts).as_uri()
        location = f"[{location}]({original}#page={page})"
    caption = str(image["caption"]).strip().replace("\n", "\n> ")
    return ["", f"![Figure {image['figure_number']}]({source})", "", f"> {location} · {caption}"]


def build_ai_markdown(record: dict[str, Any], *, zotero_item_key: str = "", root: Path | None = None) -> str:
    title = _field(record, "paper_title_display", "paper_display_title", "paper_title") or "Untitled"
    notes, turns = load_reading(root, record) if root else ([], [])
    mcp = mcp_markdown(notes)
    discussions: dict[str, list[str]] = {}
    for turn in turns:
        discussions.setdefault(turn["section"], []).append(discussion_body(turn))
    reading = reading_view(root, record, discussions)
    status = _field(record, "ai_analysis_status") or (
        "complete" if reading["state"] == "complete" else "pending"
    )
    summary = reading["summary"]
    fallback: dict[str, list[str]] = {}
    if status == "complete" or not record.get("ai_analysis_status"):
        summary = summary or _field(record, "ai_one_sentence_summary")
        fallback = {
            "contributions": _list(record, "ai_contributions", "ai_key_contributions", "ai_novelty_points"),
            "method": _list(record, "ai_method_family", "ai_methods"),
            "results": _list(record, "ai_experimental_findings", "ai_results", "ai_evidence"),
            "limitations": _list(record, "ai_limitations", "ai_risks", "ai_open_questions"),
        }
    questions = _list(record, "ai_feynman_questions", "feynman_questions")
    frontmatter = {
        "type": "paper-ai-analysis",
        "schema_version": 2,
        "artifact_permission": "USER_EDITABLE_PROJECTION",
        "paper_uid": _field(record, "paper_uid"),
        "title": title,
        "authors": _authors(record),
        "published_at": _field(record, "paper_submitted_date", "paper_published_date", "paper_year"),
        "venue": _field(record, "paper_published_venue") or "arXiv",
        "url": _field(record, "paper_abs_url", "paper_pdf_url"),
        "zotero_item_key": zotero_item_key,
        "analysis_status": status,
        "analysis_provider": _field(record, "ai_analysis_provider"),
        "analysis_model": _field(record, "ai_analysis_model"),
        "reading_status": _field(record, "user_reading_status") or "inbox",
        "review_status": _field(record, "user_review_status") or "pending",
        "reproduction_status": _field(record, "user_reproduction_status") or "not_started",
        # Keep the projection content-stable between renders.  A wall-clock
        # timestamp here would make an unchanged AI Raw look user-modified.
        "updated_at": _field(record, "ai_analyzed_at", "system_last_synced_at"),
    }
    label = {
        "complete": "完整精读", "discussion": "仅有追问", "failed": "分析失败", "running": "分析中",
    }.get(reading["state"], "待精读")
    review = reading["review"]
    if review:
        label = "整篇分析已归档"
    if mcp and label == "待精读":
        label = "已同步 MCP 分析与讨论，尚未完成本地结构化分析"
    if notes:
        from paperflow.research_archive import historical_sections, public_pdf, source_details

        source, provenance = source_details(notes)
        if not mcp and label in {"待精读", "仅有追问"}:
            label = f"已归档 {source}，尚无本地结构化精读"
        if status != "complete" and summary in {"尚未执行 AI 分析。", "待分析"}:
            summary = ""
    sections = [f"# {title}", "", f"> {label} · 本版追问 {len(turns)} 轮"]
    if notes:
        # Keep working offline links, with the original arXiv version available
        # to a reader on another device. Never project an arbitrary source URL.
        origin = [source]
        if provenance:
            origin.append(provenance)
        if source_pdf := public_pdf(record):
            origin.append(f"[arXiv v{record['paper_arxiv_version']}]({source_pdf})")
        sections.extend(["", " · ".join(origin)])
        if status != "complete" and (historical := historical_sections(notes)):
            sections.extend(["", "## 历史分析原文", "", "\n\n".join(historical)])
    if mcp:
        sections += ["", mcp]
    if review:
        pdf = resolve_under(root, *Path(reading["pdf"]).parts).as_uri() if root and reading["pdf"] else ""
        sections += ["", review_markdown(review, pdf, wiki=False)]
    if root and reading["version_comparison"]:
        sections += ["", comparison_markdown(root, reading["version_comparison"], wiki=False)]
    if summary:
        sections += ["", "## 一句话概述", "", summary]
    elif not mcp and not notes and status not in {"complete", "running"}:
        sections += ["", "可在 Zotero 中选择「准备 GPT Pro 精读」，补充整篇分析。"]
    chapters = {c["key"]: c for c in reading["chapters"]}
    for key, label in [
        ("problem", "研究问题"), ("contributions", "核心贡献"), ("method", "核心方法"),
        ("experiments", "实验设计"), ("results", "关键结果"), ("limitations", "局限与风险"),
    ]:
        chapter = chapters.get(key, {})
        content = chapter.get("body") or "\n".join(f"- {item}" for item in fallback.get(key, []))
        if not content and not chapter:
            continue
        sections += ["", f"## {chapter.get('heading') or label}"]
        if content:
            sections += ["", content]
        if root:
            for visual in chapter.get("figures", []):
                sections += _figure_lines(root, visual, reading["pdf"])
        for reply in chapter.get("replies", []):
            sections += ["", reply]
    if status == "complete" or not record.get("ai_analysis_status"):
        for key, label in [("ai_reproducibility_reason", "复现条件"), ("ai_recommendation", "阅读建议")]:
            value = _field(record, key)
            if value:
                sections += ["", f"## {label}", "", value]
    if root and reading["more_figures"]:
        sections += ["", "## 更多论文原图"]
        for visual in reading["more_figures"]:
            sections += _figure_lines(root, visual, reading["pdf"])
    if root:
        if notes or turns:
            sections += ["", "## 精读与讨论"]
            sections += [f"- [{note.stem}]({note.as_uri()})" for note in notes]
            if turns:
                from paperflow.reading import reading_folder
                log = reading_folder(root, record["paper_pdf_path"]) / "dialogue.md"
                sections += [f"- [后续讨论 · {len(turns)}]({log.as_uri()})"]
    if questions:
        sections += ["", "## 费曼问题", "", *[f"- [ ] {value}" for value in questions]]
    sections += ["", "---", "", "> 本页由 PaperFlow 根据现有阅读资料生成。个人答案、复盘和复现记录请写入独立用户文档。", ""]
    return dump_frontmatter(frontmatter) + "\n" + "\n".join(sections)


def render_ai_projection(
    root: Path,
    paper_uid: str,
    *,
    zotero_item_key: str = "",
    output: Path | None = None,
    apply_changes: bool = False,
    target: str = "zotero",
    cancellation_token: Any | None = None,
) -> dict[str, Any]:
    if cancellation_token is not None:
        cancellation_token.raise_if_cancelled()
    if target not in {"zotero", "obsidian", "both"}:
        raise ValueError("target must be zotero, obsidian, or both")
    record = _paper_record(root, paper_uid)
    body = build_ai_markdown(record, zotero_item_key=zotero_item_key, root=root)
    content_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    targets = [output.expanduser().resolve()] if output else [
        _projection_path(root, paper_uid, "zotero" if target == "both" else target)
    ]
    if target == "both" and output is None:
        targets = [_projection_path(root, paper_uid, "zotero"), _projection_path(root, paper_uid, "obsidian")]
    existing_by_path = {
        path: path.read_text(encoding="utf-8") if path.is_file() else ""
        for path in targets
    }
    changed_paths = [path for path, existing in existing_by_path.items() if existing != body]
    result: dict[str, Any] = {
        "paper_uid": paper_uid,
        "paths": [path.as_posix() for path in targets],
        "path": targets[0].as_posix(),
        "target": target,
        "dry_run": not apply_changes,
        "changed": bool(changed_paths),
        "content_sha256": content_hash,
        "permission": "USER_EDITABLE_PROJECTION",
    }
    if apply_changes:
        guard = PermissionGuard(root)
        state_path = _render_state_path(root, paper_uid)
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
        previous = state.get("targets", {}) if state.get("paper_uid") == paper_uid else {}
        def recorded_hash(path: Path) -> str | None:
            if not path.is_relative_to(root):
                return previous.get(path.as_posix())
            key = path.relative_to(root).as_posix()
            if key in previous:
                return previous[key]
            # Earlier versions recorded absolute target paths. A complete relative
            # path and an unambiguous hash identify that projection after a move.
            matches = {value for name, value in previous.items() if name.endswith("/" + key)}
            return matches.pop() if len(matches) == 1 else None

        modified = [
            path for path in changed_paths if path.is_file()
            and recorded_hash(path) != hashlib.sha256(path.read_bytes()).hexdigest()
        ]
        if modified:
            result.update({
                "status": "manual-review-required",
                "reason": "existing projection differs",
                "conflicts": [path.as_posix() for path in modified],
            })
            return result
        if cancellation_token is not None:
            cancellation_token.raise_if_cancelled()
        for path in changed_paths:
            # The Markdown file is a user-editable projection: Core may create
            # it initially, but a later render must stop when a user changed
            # the existing bytes.  The explicit permission keeps this target
            # distinct from immutable Raw/AI records.
            guard.authorize(path, "USER_EDITABLE_PROJECTION")
            atomic_write(path, body)
        guard.authorize(state_path, "SYSTEM_MANAGED")
        atomic_json(state_path, {
            "schema_version": 1,
            "paper_uid": paper_uid,
            "primary_target": target,
            "content_sha256": content_hash,
            "targets": {**previous, **{
                (path.relative_to(root) if path.is_relative_to(root) else path).as_posix(): content_hash
                for path in targets
            }},
            "artifact_permission": "SYSTEM_MANAGED",
            "updated_at": iso_beijing(),
        })
        result["render_state"] = state_path.as_posix()
        result["status"] = "written"
    else:
        result["status"] = "would-write" if changed_paths else "up-to-date"
    return result


__all__ = ["build_ai_markdown", "render_ai_projection"]
