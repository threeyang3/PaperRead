"""Independent Paper Workspace artifacts.

The main paper note remains the stable Paper Hub path.  AI analysis and user
prose are separate files so a public feed can never be changed by a local
reader edit, and re-rendering generated content cannot overwrite user prose.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from paperflow.paths.service import record_variables
from paperflow.paths.templates import SafePathTemplate, resolve_inside
from paperflow.sync_safety import ExpectedFile
from paperflow.utils import atomic_write, iso_beijing, now_beijing
from paperflow.obsidian.frontmatter import dump_frontmatter, read_note, write_note

USER_RE = re.compile(
    r"<!-- USER_NOTES_START -->(.*?)<!-- USER_NOTES_END -->", re.S
)
H2_SECTION_RE = re.compile(
    r"(?ms)^##[ \t]+(?P<title>[^\n]+)\n(?P<body>.*?)(?=^##[ \t]+|\Z)"
)
PROVENANCE_CALLOUT_RE = re.compile(
    r"(?ms)^>[ \t]*\[!info\]-[ \t]*(?:版本与 AI 来源|version and AI provenance)[^\n]*\n"
    r"(?:^>[ \t][^\n]*(?:\n|$))*"
)
MIGRATION_MARKER = "paperflow-user-note-migrated"
MIGRATED_LINK_RE = re.compile(
    r"(?:已迁移到|migrated\s+to|我的笔记|my\s+notes)\s*[:：-]?\s*\[\[([^\]]+)\]\]",
    re.IGNORECASE,
)


def ambiguous_user_notes(body: str) -> bool:
    """Only a single, ordered pair of legacy markers is safe to replace."""
    starts = body.count("<!-- USER_NOTES_START -->")
    ends = body.count("<!-- USER_NOTES_END -->")
    if not starts and not ends:
        return False
    return starts != 1 or ends != 1 or USER_RE.search(body) is None


def has_external_user_note(root: Path, record: dict[str, Any], body: str) -> bool:
    """Return whether a Hub safely points at its independent User Note.

    Older migrations wrote the link but predated the durable marker.  Accept
    those links only when the target is inside the Vault, has the expected
    artifact type, and belongs to the same paper UID.
    """
    if MIGRATION_MARKER in body:
        return True
    uid = _uid(record)
    if not uid:
        return False
    root_resolved = root.resolve()
    for value in MIGRATED_LINK_RE.findall(body):
        relative = value.strip()
        candidate = root / relative
        if candidate.suffix.casefold() != ".md":
            candidate = Path(str(candidate) + ".md")
        try:
            candidate = candidate.resolve()
            candidate.relative_to(root_resolved)
        except ValueError:
            continue
        if not candidate.is_file():
            continue
        try:
            frontmatter, _ = read_note(candidate)
        except Exception:
            continue
        if (
            frontmatter.get("type") == "paper-user-note"
            and str(frontmatter.get("paper_uid") or "") == uid
        ):
            return True
    return False


def artifact_path(root: Path, settings: Any, record: dict[str, Any], name: str) -> Path:
    rule = getattr(settings.paths, name)
    relative = SafePathTemplate(
        rule.template,
        missing_value=settings.path_templates.missing_value,
        max_path_length=settings.path_templates.max_path_length,
    ).render(record_variables(record, profile=settings.ai.full_analysis_profile))
    return resolve_inside(root / rule.root, relative)


def _uid(record: dict[str, Any]) -> str:
    return str(record.get("paper_uid") or record.get("paper_arxiv_id") or "")


def _compact_generated_markdown(body: str) -> str:
    """Normalize generated snapshots without touching user-authored prose."""
    body = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", body)
    return body.strip() + "\n" if body.strip() else ""


def _without_hub_only_sections(body: str, *, include_quality: bool) -> str:
    """Keep AI snapshots focused on analysis, not the Paper Hub navigation.

    Reading recommendation and provenance are indexed in the artifact
    frontmatter and rendered once by the Paper Hub.  Keeping them in every
    generated snapshot made the same conclusion appear twice to readers.
    """
    body = PROVENANCE_CALLOUT_RE.sub("", body)
    removable = {
        "阅读建议",
        "reading recommendation",
        "版本与 AI 来源",
        "version and AI provenance",
    }
    if not include_quality:
        removable.update({"研究质量判断", "research quality assessment"})
    kept: list[str] = []
    for match in H2_SECTION_RE.finditer(body):
        title = match.group("title").strip().casefold()
        if title in {value.casefold() for value in removable}:
            continue
        kept.append(match.group(0).rstrip())
    if not kept:
        return body
    # Preserve any title/abstract content before the first H2; only H2
    # sections are intentionally projected out.
    prefix = body[: H2_SECTION_RE.search(body).start()] if H2_SECTION_RE.search(body) else body
    return prefix.rstrip() + "\n\n" + "\n\n".join(kept)


def ensure_user_note(
    root: Path,
    settings: Any,
    record: dict[str, Any],
    *,
    content: str = "",
    locale: str = "zh-CN",
) -> dict[str, Any]:
    path = artifact_path(root, settings, record, "user_note")
    if path.exists():
        return {
            "path": path.relative_to(root).as_posix(),
            "created": False,
            "status": "existing",
        }
    title = str(record.get("paper_display_title") or record.get("paper_title_display") or record.get("paper_title") or _uid(record))
    body = content.strip()
    if not body:
        body = (
            "# 我的笔记\n\n"
            "## 观察\n\n"
            "## 疑问\n\n"
            "## 可借鉴思路\n\n"
            "## 后续行动\n"
        ) if locale != "en" else (
            "# My notes\n\n## Observations\n\n## Questions\n\n"
            "## Ideas to reuse\n\n## Next actions\n"
        )
    values = {
        "type": "paper-user-note",
        "schema_version": 1,
        "paper_uid": _uid(record),
        "paper_id": record.get("paper_arxiv_id", ""),
        "title": f"我的笔记 · {title}" if locale != "en" else f"My notes · {title}",
        "aliases": [f"User notes {record.get('paper_arxiv_id', '')}"],
        "paper_hub": record.get("note_path", ""),
        "created_at": iso_beijing(),
        "updated_at": iso_beijing(),
        "system_managed": False,
    }
    write_note(path, values, body)
    return {
        "path": path.relative_to(root).as_posix(),
        "created": True,
        "status": "created",
    }


def ingest_user_note(
    root: Path,
    settings: Any,
    record: dict[str, Any],
    *,
    content: str,
    source_id: str | None = None,
    locale: str = "zh-CN",
) -> dict[str, Any]:
    """Append explicit user input without replacing an existing User Note.

    A stable hash of the Form Flow request identity makes retries idempotent
    without treating repeated user prose as a duplicate. Different requests
    may intentionally append the same text.
    """
    ensured = ensure_user_note(root, settings, record, locale=locale)
    normalized_content = content.strip()
    if not normalized_content:
        return ensured

    path = root / ensured["path"]
    frontmatter, body = read_note(path)
    normalized_source = str(source_id or "").strip()
    marker = ""
    if normalized_source:
        digest = hashlib.sha256(normalized_source.encode("utf-8")).hexdigest()
        marker = f"<!-- paperflow-user-note-source:sha256:{digest} -->"
        if marker in body:
            return {
                "path": ensured["path"],
                "created": ensured["created"],
                "status": "already-ingested",
            }

    heading = "## Form Flow 记录" if locale != "en" else "## Form Flow entry"
    entry = f"{heading}\n\n{normalized_content}"
    if marker:
        entry += f"\n\n{marker}"
    frontmatter["updated_at"] = iso_beijing()
    write_note(path, frontmatter, body.rstrip() + "\n\n" + entry + "\n")
    return {
        "path": ensured["path"],
        "created": ensured["created"],
        "status": "ingested",
    }


def analysis_projection(
    record: dict[str, Any],
    body: str,
    *,
    locale: str = "zh-CN",
) -> tuple[dict[str, Any], str]:
    scored = record.get("ai_analysis_status", "complete") == "complete"
    generated = _compact_generated_markdown(
        _without_hub_only_sections(USER_RE.sub("", body), include_quality=scored)
    )
    title = str(record.get("paper_display_title") or record.get("paper_title_display") or record.get("paper_title") or _uid(record))
    values = {
        "type": "paper-ai-analysis",
        "schema_version": 1,
        "paper_uid": _uid(record),
        "paper_id": record.get("paper_arxiv_id", ""),
        "title": f"AI 分析 · {title}" if locale != "en" else f"AI analysis · {title}",
        "aliases": [f"AI analysis {record.get('paper_arxiv_id', '')}"],
        "paper_hub": record.get("note_path", ""),
        # Queryable AI scalars live in properties; the generated body keeps
        # only the explanations and evidence that a reader needs to inspect.
        "ai_summary_short": record.get("ai_summary_short", ""),
        "ai_recommendation": record.get("ai_recommendation", ""),
        "ai_analysis_provider": record.get("ai_analysis_provider", ""),
        "ai_analysis_model": record.get("ai_analysis_model", ""),
        "ai_analysis_profile": record.get("ai_analysis_profile", ""),
        "analysis_prompt_version": record.get("ai_analysis_prompt_version", ""),
        "analyzed_at": record.get("ai_analyzed_at", ""),
        "analysis_content_hash": hashlib.sha256(generated.encode("utf-8")).hexdigest(),
        "updated_at": iso_beijing(),
        "system_generated": True,
    }
    if scored:
        for key in ("ai_relevance_score", "ai_overall_score", "ai_novelty_score", "ai_completeness_score", "ai_reproducibility_score"):
            values[key] = record.get(key, 0)
    return values, generated


def ensure_ai_analysis_note(
    root: Path,
    settings: Any,
    record: dict[str, Any],
    body: str,
    *,
    locale: str = "zh-CN",
    mcp: str = "",
) -> dict[str, Any]:
    path = artifact_path(root, settings, record, "ai_analysis_note")
    values, generated = analysis_projection(record, body, locale=locale)
    if mcp:
        from paperflow.mcp_analysis import write_mcp_projection

        changed = write_mcp_projection(root, path, record, values, generated, mcp, locale)
        return {"path": path.relative_to(root).as_posix(), "status": "written" if changed else "unchanged"}
    expected = ExpectedFile.capture(path)
    if path.exists():
        old, previous = read_note(path)
        if (old.get("type") != "paper-ai-analysis" or old.get("paper_uid") != record["paper_uid"]
                or old.get("system_generated") is not True
                or old.get("analysis_content_hash") != hashlib.sha256(previous.encode()).hexdigest()):
            raise ValueError("Existing analysis has local edits or belongs to a different paper")
        # Preserve additional properties, tags and all user fields on subsequent renders.
        values = {**old, **values}
        if previous == generated and {**values, "updated_at": old.get("updated_at")} == old:
            return {"path": path.relative_to(root).as_posix(), "status": "unchanged"}
    expected.assert_unchanged()
    write_note(path, values, generated)
    return {"path": path.relative_to(root).as_posix(), "status": "written"}


def hub_links(root: Path, settings: Any, record: dict[str, Any]) -> dict[str, str]:
    from paperflow.annotations.service import AnnotationService

    def rel(path: Path) -> str:
        return path.relative_to(root).as_posix()

    result = {
        "paper_hub": str(record.get("note_path") or ""),
        "ai_analysis": rel(artifact_path(root, settings, record, "ai_analysis_note")),
        "user_note": rel(artifact_path(root, settings, record, "user_note")),
    }
    try:
        result["annotations"] = rel(AnnotationService(root, settings).store.index_path(_uid(record)))
    except ValueError:
        result["annotations"] = ""
    for name, key in (("paper_review", "review"), ("community_note", "community"), ("pdf", "pdf")):
        try:
            result[key] = rel(artifact_path(root, settings, record, name))
        except Exception:
            result[key] = ""
    return result


def _record_for_note(root: Path, note: Path) -> dict[str, Any]:
    frontmatter, _ = read_note(note)
    if frontmatter.get("paper_uid"):
        return frontmatter
    paper_id = note.stem.replace(".md", "")
    for candidate in (root / ".paperflow/data/papers").glob("*.json"):
        value = json.loads(candidate.read_text(encoding="utf-8"))
        if str(value.get("paper_arxiv_id") or value.get("paper_uid", "")).replace(":", "_") == paper_id:
            return value
    return {"paper_uid": f"arxiv:{paper_id}", "paper_arxiv_id": paper_id, "paper_title": paper_id, "note_path": note.relative_to(root).as_posix()}


def _user_note_conflict(target: Path, uid: str, content: str) -> str:
    if not target.exists():
        return ""
    frontmatter, body = read_note(target)
    if frontmatter.get("type") != "paper-user-note" or frontmatter.get("paper_uid") != uid:
        return "target-exists"
    if content and body.strip() != content:
        return "target-content-differs"
    return ""


def plan_user_note_migration(root: Path, settings: Any) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for note in sorted((root / settings.paths.note.root).rglob("*.md")):
        frontmatter, body = read_note(note)
        if ambiguous_user_notes(body):
            conflicts.append({
                "source": note.relative_to(root).as_posix(),
                "reason": "ambiguous-user-notes",
            })
            continue
        match = USER_RE.search(body)
        if not match:
            continue
        content = match.group(1).strip()
        record = _record_for_note(root, note)
        record["note_path"] = note.relative_to(root).as_posix()
        if note.parent.name.isdigit() and len(note.parent.name) == 4:
            record.setdefault("paper_year", note.parent.name)
        target = artifact_path(root, settings, record, "user_note")
        conflict = _user_note_conflict(target, _uid(record), content)
        if conflict:
            conflicts.append({
                "source": note.relative_to(root).as_posix(),
                "target": target.relative_to(root).as_posix(),
                "reason": conflict,
            })
            continue
        items.append({
            "source": note.relative_to(root).as_posix(),
            "target": target.relative_to(root).as_posix(),
            "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "content_empty": not bool(content),
            "target_exists": target.exists(),
            "paper_uid": _uid(record),
        })
    return {"dry_run": True, "items": items, "count": len(items), "conflicts": conflicts}


def apply_user_note_migration(root: Path, settings: Any) -> dict[str, Any]:
    plan = plan_user_note_migration(root, settings)
    backup_root = root / ".paperflow/backups" / f"user-notes-{now_beijing().strftime('%Y%m%d-%H%M%S')}"
    changed = 0
    conflicts = list(plan["conflicts"])
    for item in plan["items"]:
        source = root / item["source"]
        target = root / item["target"]
        expected = ExpectedFile.capture(source)
        frontmatter, body = read_note(source)
        match = USER_RE.search(body)
        if (
            not match
            or ambiguous_user_notes(body)
            or hashlib.sha256(match.group(1).strip().encode("utf-8")).hexdigest() != item["content_sha256"]
        ):
            conflicts.append({"source": item["source"], "target": item["target"], "reason": "source-changed"})
            continue
        record = _record_for_note(root, source)
        record["note_path"] = item["source"]
        source_year = source.parent.name
        if source_year.isdigit() and len(source_year) == 4:
            record.setdefault("paper_year", source_year)
        if _uid(record) != item["paper_uid"] or artifact_path(root, settings, record, "user_note") != target:
            conflicts.append({"source": item["source"], "target": item["target"], "reason": "source-changed"})
            continue
        backup = backup_root / source.relative_to(root)
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(source.read_bytes())
        if not target.exists():
            ensure_user_note(root, settings, record, content=match.group(1), locale="en" if "my notes" in match.group(1).lower() else "zh-CN")
        conflict = _user_note_conflict(target, _uid(record), match.group(1).strip())
        if conflict or not target.is_file():
            conflicts.append({"source": item["source"], "target": item["target"], "reason": conflict or "target-missing"})
            continue
        link = f"\n## 用户笔记\n\n> 已迁移到 [[{target.relative_to(root).with_suffix('').as_posix()}]]。\n\n<!-- {MIGRATION_MARKER} source={item['source']} sha256={item['content_sha256']} -->\n"
        new_body = USER_RE.sub(lambda _match, new=link: new, body, count=1)
        expected.assert_unchanged()
        atomic_write(source, dump_frontmatter(frontmatter) + "\n" + new_body.lstrip())
        changed += 1
    return {"dry_run": False, "items": plan["items"], "changed": changed, "conflicts": conflicts, "backup": backup_root.relative_to(root).as_posix() if changed else ""}
