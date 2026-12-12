"""Stable template context for Paper Workspace artifacts."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from paperflow.ai.evidence_review import load_review
from paperflow.revisions import load_comparison
from paperflow.obsidian.artifacts import hub_links
from paperflow.reading import reading_links
from paperflow.security.paths import resolve_under
from paperflow.text_quality import display_title, short_title, user_display_title

PAPER_VIEW_MODEL_CONTEXT_VERSION = 1
READING_SECTIONS = ("problem", "contributions", "method", "experiments", "results", "limitations")


def _local_file(root: Path | None, relative: str) -> bool:
    if (
        root is None
        or not isinstance(relative, str)
        or not relative
        or Path(relative).is_absolute()
    ):
        return False
    try:
        return resolve_under(root, *Path(relative).parts).is_file()
    except (OSError, RuntimeError, ValueError):
        return False


def _section_body(value: Any) -> str:
    if isinstance(value, list):
        return "\n".join(
            f"- {item.strip()}" for item in value if isinstance(item, str) and item.strip()
        )
    return value.strip() if isinstance(value, str) else ""


def section_bodies(record: dict[str, Any]) -> dict[str, str]:
    sections = record.get("sections")
    sections = sections if isinstance(sections, dict) else {}
    return {key: _section_body(sections.get(key)) for key in READING_SECTIONS}


def reading_view(
    root: Path | None, record: dict[str, Any], discussions: dict[str, list[str]]
) -> dict[str, Any]:
    """Prepare a projection without editing analysis sections or archived turns."""
    bodies = section_bodies(record)
    status = record.get("ai_analysis_status")
    if not status and all(bodies.values()):
        status = "complete"
    state = status or "pending"
    if discussions and state not in ("complete", "failed"):
        state = "discussion"
    figures: dict[str, list[dict[str, Any]]] = {"method": [], "results": []}
    seen: set[str] = set()
    for asset in (record.get("extraction") or {}).get("visual_assets") or []:
        if not isinstance(asset, dict):
            continue
        path = asset.get("path")
        if (
            not isinstance(path, str)
            or path in seen
            or Path(path).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}
            or not _local_file(root, path)
            or not asset.get("figure_number")
            or not re.fullmatch(r"[1-9][0-9]*", str(asset.get("page")))
            or not str(asset.get("caption") or "").strip()
        ):
            continue
        seen.add(path)
        chapter = "results" if asset.get("kind") == "result" else "method"
        figures[chapter].append(asset)

    # Keep the main argument readable even when extraction finds a large gallery.
    figures["method"].sort(key=lambda v: v.get("kind") != "architecture")
    chapters = []
    for key, text in bodies.items():
        body = text if status == "complete" or not status else ""
        # Promote only the v5+ opening heading. Embedded subtopics, tables,
        # Mermaid blocks and Markdown in follow-ups keep their original depth.
        heading = ""
        opening = {"problem": "全文速览与核心定位", "method": "方法核心分析"}.get(key)
        if opening and re.match(rf"^###[ \t]+{opening}[ \t]*(?:\r?\n|$)", body):
            heading = opening
            body = body.partition("\n")[2].lstrip("\n")
        replies = discussions.get(key, [])
        images = figures.get(key, [])
        if body or replies or images:
            chapters.append(
                {
                    "key": key,
                    "heading": heading,
                    "body": body,
                    "figures": images[:1],
                    "replies": replies,
                }
            )
    pdf = record.get("paper_pdf_path") or ""
    visuals = figures["method"] + figures["results"]
    return {
        "state": state,
        "review": load_review(root, record) if state == "complete" else None,
        "version_comparison": load_comparison(root, record),
        "has_replies": bool(discussions),
        "summary": str(record.get("ai_summary_short") or "").strip()
        if status == "complete" or not status
        else "",
        "chapters": chapters,
        "cover": visuals[0] if visuals else None,
        "more_figures": figures["method"][1:] + figures["results"][1:],
        "pdf": pdf if _local_file(root, pdf) else "",
    }


def build_paper_view_model(
    root, settings, record: dict[str, Any], *, discussions: dict[str, list[str]] | None = None
) -> dict[str, Any]:
    source_title = str(record.get("paper_title") or record.get("paper_arxiv_id") or "Untitled")
    readable = display_title(source_title)
    override = user_display_title(record)
    paper = {
        "uid": record.get("paper_uid", ""),
        "id": record.get("paper_arxiv_id", ""),
        "source": record.get("paper_source", "arxiv"),
        "title": source_title,
        "display_title": override or readable,
        "short_title": record.get("paper_short_title") or short_title(source_title),
        "authors": record.get("paper_authors", []),
        "year": record.get("paper_year", ""),
        "abstract": record.get("paper_abstract", ""),
        "pdf_path": record.get("paper_pdf_path", ""),
    }
    analysis = {
        key.removeprefix("ai_"): value for key, value in record.items() if key.startswith("ai_")
    }
    user = {
        key.removeprefix("user_"): value for key, value in record.items() if key.startswith("user_")
    }
    links = hub_links(root, settings, record)
    model = {
        "context_version": PAPER_VIEW_MODEL_CONTEXT_VERSION,
        "paper": paper,
        "analysis": analysis,
        "user": user,
        "links": links,
        "visuals": (record.get("extraction") or {}).get("visual_assets", []),
        "relations": {
            "citations": record.get("paper_cites", []),
            "citation_ids": record.get("paper_citation_ids", []),
            "related": record.get("ai_related_papers", []),
            "topics": record.get("ai_topic_links", []),
            "methods": record.get("ai_method_links", []),
            "datasets": record.get("ai_dataset_links", []),
        },
        "provenance": {
            "provider": record.get("ai_analysis_provider", ""),
            "model": record.get("ai_analysis_model", ""),
            "prompt": record.get("ai_analysis_prompt_version", ""),
            "analyzed_at": record.get("ai_analyzed_at", ""),
        },
    }
    # Keep legacy flat keys for v6 templates and third-party custom templates.
    model.update(record)
    if discussions is None:
        discussions = reading_links(root, record)[2]
    model["reading"] = reading_view(root, record, discussions)
    if (
        model["reading"]["state"] != "complete"
        and not discussions
        and not _local_file(root, links["ai_analysis"])
    ):
        links["ai_analysis"] = ""
    model["links"] = links
    model["paper_title_display"] = paper["display_title"]
    model["paper_short_title"] = paper["short_title"]
    model["paper_display_title"] = paper["display_title"]
    model["system_template_context_version"] = PAPER_VIEW_MODEL_CONTEXT_VERSION
    return model
