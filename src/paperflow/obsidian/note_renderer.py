from __future__ import annotations
import re
from pathlib import Path
from typing import Any
from jinja2 import FileSystemLoader, StrictUndefined
from jinja2.sandbox import SandboxedEnvironment
from paperflow.ai.evidence_review import review_markdown
from paperflow.revisions import comparison_markdown
from paperflow.utils import atomic_write, iso_beijing, now_beijing
from paperflow.reading import load_reading, reading_links
from paperflow.mcp_analysis import current_mcp_section, mcp_overview
from paperflow.i18n import tr
from .frontmatter import preserve_user_fields, read_note, write_note
from paperflow.data.user_store import merge_user_data, save_user_record, user_sidecar_path
from paperflow.relationships import derive_relationships
from paperflow.sync_safety import ExpectedFile
from paperflow.text_quality import display_title, title_aliases, user_display_title, short_title
from paperflow.obsidian.artifacts import (
    ambiguous_user_notes,
    ensure_ai_analysis_note,
    has_external_user_note,
    hub_links,
    MIGRATION_MARKER,
    USER_RE,
)
from paperflow.obsidian.view_model import build_paper_view_model, PAPER_VIEW_MODEL_CONTEXT_VERSION
from paperflow.template_sets import TemplateSetManager

NARRATIVE_FRONTMATTER_FIELDS = {
    "ai_relevance_reason",
    "ai_novelty_reason",
    "ai_completeness_reason",
    "ai_reproducibility_reason",
    "ai_recommendation",
}


def extract_user_notes(body: str) -> str | None:
    match = USER_RE.search(body)
    return match.group(1) if match else None


def _compact_generated_markdown(body: str) -> str:
    """Keep generated notes readable without touching preserved user prose."""
    return re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", body).strip() + "\n"


def render_paper(root: Path, record: dict[str, Any], note_path: Path, import_method: str = "daily", ui_locale: str = "zh-CN") -> Path:
    env = SandboxedEnvironment(loader=FileSystemLoader(root / "90 System/Templates"), undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True)
    template = "Paper Note Template.en.md" if ui_locale == "en" else "Paper Note Template.md"
    record["paper_title_display"] = display_title(
        str(record.get("paper_title") or note_path.stem)
    )
    record.update(derive_relationships(root, record))
    # Resolve user title and reading fields before rendering the view model;
    # the frontmatter projection is user-owned and must win over Raw/AI.
    expected = ExpectedFile.capture(note_path)
    expected_user = ExpectedFile.capture(user_sidecar_path(root, record))
    seeded_frontmatter: dict[str, Any] = {}
    if note_path.exists():
        seeded_frontmatter, _ = read_note(note_path)
        record = {**record, **merge_user_data(root, record, seeded_frontmatter)}
    override_title = user_display_title(record)
    if override_title:
        record["paper_title_display"] = override_title
        record["paper_display_title"] = override_title
    record.setdefault("paper_short_title", short_title(str(record.get("paper_title") or note_path.stem)))
    navigation, archive, discussions = reading_links(root, record, english=ui_locale == "en")
    try:
        from paperflow.workspace import load_workspace_settings
        _, settings = load_workspace_settings(root)
        context_record = {**record, "note_path": note_path.relative_to(root).as_posix()}
        template_values = build_paper_view_model(root, settings, context_record, discussions=discussions)
    except Exception:
        settings = None
        template_values = {
            "extraction": record.get("extraction") or {},
            "links": {"ai_analysis": "", "user_note": "", "annotations": "", "review": "", "community": ""},
            **record,
        }
    template_values.setdefault("extraction", record.get("extraction") or {})
    template_values.setdefault(
        "links",
        {"ai_analysis": "", "user_note": "", "annotations": "", "review": "", "community": ""},
    )
    complete = settings is not None and template_values["reading"]["state"] == "complete"
    write_analysis = settings is not None and (complete or bool(discussions))
    links = template_values["links"]
    mcp = current_mcp_section(root, settings, context_record, ui_locale) if settings else ""
    material = load_reading(root, record)[0] if settings and navigation and not mcp and not write_analysis else []
    if mcp or material:
        links["ai_analysis"] = hub_links(root, settings, context_record)["ai_analysis"]
    if discussions:
        sections = dict(template_values.get("sections") or {})
        for key, entries in discussions.items():
            value = sections.get(key)
            supplement = "\n\n".join(entries)
            sections[key] = [*(value or []), supplement] if key == "contributions" else "\n\n".join(filter(None, [value, supplement]))
        template_values["sections"] = sections
    body = ""
    analysis_template = None
    try:
        manager = TemplateSetManager(root)
        hub_path, manifest, builtin = manager._find(manager.active_id())
        if (hub_path / "Paper Hub.md").exists():
            hub_env = SandboxedEnvironment(
                loader=FileSystemLoader(hub_path),
                undefined=StrictUndefined,
                autoescape=False,
                keep_trailing_newline=True,
            )
            body = _compact_generated_markdown(
                hub_env.get_template("Paper Hub.md").render(**template_values)
            )
            # The stock Chinese set uses its preview template for the actual
            # snapshot. An edited or older Vault locale template still wins.
            if builtin and manifest["id"] == "academic-zh" and ui_locale != "en":
                local_template = root / "90 System/Templates" / template
                stock = manager.builtin_root.parent / template
                if (
                    local_template.is_file()
                    and local_template.read_text(encoding="utf-8") != stock.read_text(encoding="utf-8")
                ):
                    # A pre-Hub single-file Vault may rely on its own template
                    # to rebase PDF page links, even with no analysis or captions.
                    if not write_analysis and "ai_summary_short" not in record and seeded_frontmatter:
                        body = _compact_generated_markdown(env.get_template(template).render(**template_values))
                elif write_analysis:
                    analysis_template = hub_env.get_template("AI Analysis.md")
    except Exception:
        pass
    analysis_body = ""
    if write_analysis or not body:
        analysis_template = analysis_template or env.get_template(template)
        analysis_body = _compact_generated_markdown(analysis_template.render(**template_values))
    body = body or analysis_body
    reading = template_values.get("reading") or {}
    if reading.get("review"):
        evidence = review_markdown(reading["review"], reading["pdf"], wiki=True)
        # Also cover existing Vault templates installed before evidence review.
        def include_review(text: str) -> str:
            text = text.replace("> [!abstract] 完整精读", "> [!abstract] 整篇分析已归档", 1)
            title, _, rest = text.partition("\n")
            return f"{title}\n\n{evidence}\n\n{rest.lstrip()}" if title.startswith("# ") else f"{evidence}\n\n{text}"

        body = include_review(body)
        analysis_body = include_review(analysis_body)
    if reading.get("version_comparison"):
        comparison = comparison_markdown(root, reading["version_comparison"], wiki=True)
        body = body.rstrip() + "\n\n" + comparison + "\n"
        analysis_body = analysis_body.rstrip() + "\n\n" + comparison + "\n"
    if not links.get("ai_analysis"):
        # Existing Vault templates predate the conditional AI link. Strip only
        # their generated empty navigation line, before restoring user prose.
        body = re.sub(r"(?m)^- AI (?:分析：|analysis: )\[\[\]\][ \t]*\n", "", body, count=1)
    if mcp:
        body = mcp_overview(body)
        analysis_body = mcp_overview(analysis_body)
    if navigation:
        heading = "Further reading and discussion" if ui_locale == "en" else "精读与讨论"
        body = body.rstrip() + f"\n\n## {heading}\n\n{navigation}\n"
        analysis_body = analysis_body.rstrip() + f"\n\n## {heading}\n\n{archive or navigation}\n"
    if material:
        from paperflow.research_archive import archive_hub, material_body

        english = ui_locale == "en"
        body = archive_hub(root, context_record, material, body, root / links["ai_analysis"], english=english)
        analysis_body = material_body(root, context_record, material, english=english)
        write_analysis = True
    if not note_path.exists() and not USER_RE.search(body):
        # Keep the legacy marker for newly created notes so older extensions
        # and the formal user-note migration can still recognize ownership.
        body = body.rstrip() + "\n\n<!-- USER_NOTES_START -->\n\n<!-- USER_NOTES_END -->\n"
    old_frontmatter: dict[str, Any] = {}
    if note_path.exists():
        old_frontmatter, old_body = read_note(note_path)
        notes = extract_user_notes(old_body)
        if ambiguous_user_notes(old_body) or (
            notes is None and not has_external_user_note(root, record, old_body)
        ):
            review = root / "50 Inbox/Manual Review" / f"{note_path.stem}-merge-{now_beijing().strftime('%Y%m%d-%H%M%S')}.md"
            atomic_write(review, f"# {tr(ui_locale, 'manual_review.title')}\n\n{tr(ui_locale, 'manual_review.message')}\n\n" + body)
            raise RuntimeError(f"Unsafe merge refused; review {review.relative_to(root).as_posix()}")
        if notes is not None:
            preserved = f"<!-- USER_NOTES_START -->{notes}<!-- USER_NOTES_END -->"
            body = (
                USER_RE.sub(lambda _match: preserved, body)
                if USER_RE.search(body)
                else body.rstrip() + "\n\n" + preserved + "\n"
            )
        else:
            target = ""
            if settings is not None:
                target = hub_links(
                    root, settings, {**record, "note_path": note_path.relative_to(root).as_posix()}
                ).get("user_note", "")
            body = USER_RE.sub(
                f"## 用户笔记\n\n> 已迁移到 [[{target.removesuffix('.md')}]]。\n",
                body,
            )
            migration_line = next(
                (line.strip() for line in old_body.splitlines() if MIGRATION_MARKER in line),
                f"<!-- {MIGRATION_MARKER} -->",
            )
            if MIGRATION_MARKER not in body:
                body = body.rstrip() + "\n\n" + migration_line + "\n"
    merged_user = merge_user_data(root, record, old_frontmatter)
    record = {**record, **merged_user}
    values = {
        "type": "paper", "schema_version": 2, "system_template_version": 6,
        "system_template_context_version": PAPER_VIEW_MODEL_CONTEXT_VERSION,
        "title": record["paper_title_display"],
        "aliases": title_aliases(record), "tags": ["paper"],
        **{
            k: v
            for k, v in record.items()
            if k.startswith(("paper_", "ai_", "user_", "system_"))
            and k not in NARRATIVE_FRONTMATTER_FIELDS
        },
    }
    values.setdefault("user_reading_status", "inbox")
    values.setdefault("user_learning_status", "none")
    values.setdefault("user_priority", 3)
    values.setdefault("user_favorite", False)
    values.setdefault("user_rating", 0)
    values.setdefault("user_reproduction_status", "none")
    values.setdefault("user_added_tags", [])
    values.setdefault("user_last_read_at", None)
    values.setdefault("user_next_review_at", None)
    # Older Zotero snapshots can be rendered again on PDF upload or discussion.
    if import_method == "zotero":
        values.setdefault("paper_categories", [])
    values.setdefault("paper_has_code", bool(record.get("paper_code_url")))
    values.setdefault(
        "paper_has_project_page",
        bool(record.get("paper_project_url")),
    )
    values.setdefault("paper_has_dataset", bool(record.get("paper_dataset_url")))
    values.setdefault("system_import_method", import_method)
    values.setdefault("system_imported_at", iso_beijing())
    if old_frontmatter.get("system_imported_at"):
        values["system_imported_at"] = old_frontmatter["system_imported_at"]
    values["system_last_synced_at"] = iso_beijing()
    values.setdefault("system_pipeline_version", "0.1.0")
    # Rendering is a projection step.  It must not clear business review
    # state established by import/analysis (for example unmatched topics or a
    # missing PDF).  A caller that resolves the underlying condition updates
    # the record first; this renderer then projects that explicit state.
    values.setdefault("system_requires_manual_review", False)
    values.setdefault("system_error", "")
    render_error = str(values.get("system_error") or "").casefold()
    if values["system_requires_manual_review"] and any(
        marker in render_error
        for marker in (
            "merge review",
            "unsafe merge",
            "sync conflict",
            "render failure",
            "user-note migration conflict",
        )
    ):
        values["system_requires_manual_review"] = False
        values["system_error"] = ""
    values = preserve_user_fields(values, old_frontmatter)
    try:
        expected.assert_unchanged()
        expected_user.assert_unchanged()
    except RuntimeError:
        review = (
            root
            / "50 Inbox/Manual Review"
            / f"{note_path.stem}-sync-conflict-"
            f"{now_beijing().strftime('%Y%m%d-%H%M%S')}.md"
        )
        atomic_write(
            review,
            "# 同步并发冲突\n\n"
            "PaperFlow 在写入前检测到笔记已被外部同步修改，因此拒绝覆盖。"
            "下面保留本次拟生成版本，请人工合并。\n\n"
            + body,
        )
        raise
    write_note(note_path, values, body)
    save_user_record(root, record, values)
    if write_analysis or mcp:
        snapshot = {**record, "note_path": note_path.relative_to(root).as_posix()}
        if material:
            snapshot.update(ai_summary_short="", ai_recommendation="")
        if not snapshot.get("ai_analysis_status"):
            snapshot["ai_analysis_status"] = "complete" if complete else "pending"
        ensure_ai_analysis_note(
            root,
            settings,
            snapshot,
            analysis_body if write_analysis else "",
            locale=ui_locale,
            mcp=mcp,
        )
    return note_path
