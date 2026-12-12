from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from paperflow.paths.templates import ALLOWED_VARIABLES, SafePathTemplate, resolve_inside, safe_component
from paperflow.text_quality import display_title, short_title
from paperflow.utils import safe_slug
from paperflow.workspace import WorkspaceSettings


def extracted_text_path(root: Path, paper_uid: str, version: int) -> Path:
    """Keep v1 paths stable and isolate later extracts even if an upgrade fails."""
    cache = root / ".paperflow/cache"
    if version > 1:
        cache = cache / f"v{version}"
    return cache / f"{safe_slug(paper_uid)}.txt"


def vault_paper_record_path(root: Path, paper_uid: str) -> Path:
    """Find the Vault aggregate, including snapshots from older Zotero Core builds."""
    directory = root / ".paperflow/data/papers"
    component = safe_slug(paper_uid)
    if ":" not in paper_uid:
        component = safe_component(component, max_length=200)
    path = directory / f"{component}.json"
    if not path.is_file():
        for legacy in (safe_component(paper_uid), safe_component(paper_uid.replace(":", "_"))):
            candidate = directory / f"{legacy}.json"
            if candidate.is_file():
                return candidate
    return path


def record_variables(record: dict[str, Any], *, profile: str = "full_analysis") -> dict[str, Any]:
    submitted = str(record.get("paper_submitted_date") or "")
    return {
        "source": str(record.get("paper_source") or "arxiv"),
        "paper_id": str(record.get("paper_arxiv_id") or record.get("paper_uid", "")).replace(":", "_"),
        "uid": str(record.get("paper_uid", "")).replace(":", "_"),
        "arxiv_id": record.get("paper_arxiv_id", ""),
        "version": record.get("paper_arxiv_version", 1),
        "year": record.get("paper_year") or submitted[:4],
        "month": submitted[5:7] if len(submitted) >= 7 else "",
        "day": submitted[8:10] if len(submitted) >= 10 else "",
        "title": record.get("paper_title", ""),
        "display_title": record.get("paper_display_title") or display_title(str(record.get("paper_title") or "")),
        "short_title": record.get("paper_short_title") or short_title(str(record.get("paper_title") or "")),
        "file_name": record.get("file_name") or f"{safe_component(record.get('paper_arxiv_id') or record.get('paper_uid') or 'paper')}.md",
        "first_author": record.get("paper_first_author", ""),
        "primary_category": record.get("paper_primary_category", ""),
        "category": record.get("paper_primary_category", ""),
        "categories": record.get("paper_categories", []),
        "type": record.get("paper_type") or "Paper",
        "primary_topic": record.get("ai_topic_primary", ""),
        "topics": record.get("ai_topics", []),
        "method_family": record.get("ai_method_family", []),
        "analysis_profile": profile,
        "analysis_id": record.get("analysis_id", ""),
        "date": submitted[:10],
        "annotation_id": record.get("annotation_id", ""),
        "contribution_id": record.get("contribution_id", ""),
        "creator": record.get("creator", ""),
    }


def preview_record_paths(
    root: Path,
    settings: WorkspaceSettings,
    record: dict[str, Any],
) -> dict[str, Any]:
    values = record_variables(
        record, profile=settings.ai.full_analysis_profile
    )
    result: dict[str, Any] = {
        "paper_uid": record.get("paper_uid", ""),
        "dependencies": {},
    }
    for name in ["raw_metadata", "ai_analysis", "user_data", "pdf", "note", "paper_hub", "ai_analysis_note", "user_note"]:
        rule = getattr(settings.paths, name)
        template = SafePathTemplate(
            rule.template,
            missing_value=settings.path_templates.missing_value,
            max_path_length=settings.path_templates.max_path_length,
        )
        relative = template.render(values)
        target = resolve_inside(root / rule.root, relative)
        old_key = {
            "pdf": "paper_pdf_path",
            "note": "note_path",
        }.get(name)
        old_path = record.get(old_key, "") if old_key else ""
        result[name] = {
            "old_path": old_path,
            "new_path": target.relative_to(root).as_posix(),
            "conflict": target.exists()
            and target.relative_to(root).as_posix() != old_path,
            "depends_on_ai": sorted(
                template.variables
                & {
                    "type",
                    "primary_topic",
                    "topics",
                    "method_family",
                    "analysis_profile",
                    "analysis_id",
                }
            ),
        }
    return result


def preview_all(root: Path, settings: WorkspaceSettings) -> list[dict[str, Any]]:
    legacy = root / ".paperflow/data/papers"
    return [
        preview_record_paths(
            root,
            settings,
            json.loads(path.read_text(encoding="utf-8")),
        )
        for path in sorted(legacy.glob("*.json"))
    ]


def validate_path_settings(root: Path, settings: WorkspaceSettings) -> list[str]:
    errors: list[str] = []
    for name, rule in settings.paths.model_dump().items():
        try:
            configured_root = resolve_inside(root, rule["root"])
            if rule.get("template"):
                SafePathTemplate(
                    rule["template"],
                    missing_value=settings.path_templates.missing_value,
                    max_path_length=settings.path_templates.max_path_length,
                )
            configured_root.relative_to(root.resolve())
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    return errors


def variables_documentation() -> dict[str, str]:
    return {
        name: (
            "AI-derived; may use the configured missing value before analysis"
            if name
            in {
                "type",
                "primary_topic",
                "topics",
                "method_family",
                "analysis_profile",
                "analysis_id",
            }
            else "source metadata or run context"
        )
        for name in sorted(ALLOWED_VARIABLES)
    }
