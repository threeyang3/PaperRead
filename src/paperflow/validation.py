from __future__ import annotations
import hashlib
import json
from pathlib import Path
from jsonschema import Draft202012Validator
from paperflow.config import PATH_KEY_TO_RULE, load_config
from paperflow.obsidian.bases import validate_bases
from paperflow.obsidian.artifacts import ambiguous_user_notes, has_external_user_note
from paperflow.obsidian.frontmatter import read_note
from paperflow.clock import parse_aware_datetime
from paperflow.workspace import ObsidianSettings, WorkspacePaths

READING = {"inbox", "queued", "skimming", "reading", "read", "archived", "rejected"}
LEARNING = {"none", "understanding", "reviewing", "reproducing", "mastered"}
REPRODUCTION = {"none", "candidate", "planned", "in_progress", "blocked", "completed", "abandoned"}
LIST_FIELDS = {
    "paper_authors", "paper_categories", "ai_topics", "ai_method_family",
    "ai_task_types", "ai_robot_platforms", "ai_datasets", "ai_baselines",
    "ai_topic_links", "ai_method_links", "ai_dataset_links",
    "paper_cites", "paper_citation_ids", "ai_related_papers",
    "user_added_tags",
}
BOOL_FIELDS = {"paper_has_code", "paper_has_project_page", "paper_has_dataset", "user_favorite", "system_requires_manual_review"}
NUMBER_FIELDS = {"paper_arxiv_version", "ai_relevance_score", "ai_novelty_score", "ai_completeness_score", "ai_reproducibility_score", "ai_overall_score", "user_priority", "user_rating"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_visual_assets(root: Path, *, pdf_root: str = "80 Attachments/Papers") -> list[str]:
    errors: list[str] = []
    schema_path = root / ".paperflow/schemas/visual-assets.schema.json"
    if not schema_path.exists():
        schema_path = Path(__file__).resolve().parents[2] / "schemas/visual-assets.schema.json"
    try:
        validator = Draft202012Validator(
            json.loads(schema_path.read_text(encoding="utf-8"))
        )
    except Exception as exc:
        return [f"visual asset schema: {exc}"]
    for manifest_path in (root / pdf_root).rglob(
        "*.assets/manifest.json"
    ):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            for error in validator.iter_errors(manifest):
                location = ".".join(str(part) for part in error.absolute_path)
                errors.append(
                    f"{manifest_path}: {location or '<root>'}: {error.message}"
                )
            asset_dir = manifest_path.parent
            pdf_name = asset_dir.name.removesuffix(".assets") + ".pdf"
            pdf_path = asset_dir.with_name(pdf_name)
            if not pdf_path.is_file():
                errors.append(f"{manifest_path}: source PDF missing: {pdf_path}")
            elif _sha256(pdf_path) != manifest.get("pdf_sha256"):
                errors.append(f"{manifest_path}: source PDF SHA256 mismatch")
            for asset in manifest.get("assets", []):
                relative = str(asset.get("path") or "")
                candidate = (root / relative).resolve()
                try:
                    candidate.relative_to(root.resolve())
                except ValueError:
                    errors.append(f"{manifest_path}: asset escapes Vault: {relative}")
                    continue
                if not candidate.is_file():
                    errors.append(f"{manifest_path}: asset missing: {relative}")
                elif _sha256(candidate) != asset.get("sha256"):
                    errors.append(f"{manifest_path}: asset SHA256 mismatch: {relative}")
        except Exception as exc:
            errors.append(f"{manifest_path}: {exc}")
    return errors


def validate_all(root: Path) -> list[str]:
    errors: list[str] = []
    try:
        config = load_config(root)
        root = config.root
        obsidian = config.workspace.obsidian if config.workspace else ObsidianSettings()
        defaults = WorkspacePaths()
        vault = config.section("vault")
        folders = {
            name: str(vault.get(key) or getattr(defaults, name).root)
            for key, name in PATH_KEY_TO_RULE.items()
        }
        for directory in (*folders.values(), obsidian.bases.root):
            if not (root / directory).resolve().is_relative_to(root):
                raise ValueError(f"configured directory escapes Vault: {directory}")
    except Exception as exc:
        return [f"Workspace configuration: {exc}"]
    try: json.loads((root / ".paperflow/schemas/paper-analysis.schema.json").read_text(encoding="utf-8"))
    except Exception as exc: errors.append(f"analysis schema: {exc}")
    errors.extend(validate_visual_assets(root, pdf_root=folders["pdf"]))
    if obsidian.create_bases and obsidian.bases.enabled:
        errors.extend(validate_bases(
            root,
            base_root=obsidian.bases.root,
            paper_root=obsidian.bases.paper_source_folder,
        ))
    relationship_schema_path = (
        root / ".paperflow/schemas/paper-relationships.schema.json"
    )
    if relationship_schema_path.exists():
        try:
            relationship_validator = Draft202012Validator(
                json.loads(relationship_schema_path.read_text(encoding="utf-8"))
            )
        except Exception as exc:
            errors.append(f"relationship schema: {exc}")
            relationship_validator = None
    else:
        relationship_validator = None
    if relationship_validator is not None:
        for path in (root / ".paperflow/data/relationships").glob("*.json"):
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                for error in relationship_validator.iter_errors(value):
                    errors.append(f"{path}: {error.message}")
            except Exception as exc:
                errors.append(f"{path}: {exc}")
    for path in (root / folders["note"]).rglob("*.md"):
        try:
            frontmatter, body = read_note(path)
            # Path migrations leave a small redirect note at the old stable
            # ID-only path so existing inbound links continue to resolve. It
            # is intentionally not a Paper Hub and must not be checked against
            # the paper frontmatter schema.
            if frontmatter.get("type") == "paper-redirect" and frontmatter.get(
                "paperflow_redirect"
            ):
                continue
            # A generated navigation README may live under the Paper Hub root
            # for discoverability, but it is not a paper record and must not
            # be checked against the paper frontmatter contract.
            if (
                frontmatter.get("type") == "system-guide"
                and frontmatter.get("paperflow_generated")
            ):
                continue
            if frontmatter.get("type") != "paper": errors.append(f"{path}: type is not paper")
            # Migrated Hubs intentionally replace the inline user section with
            # a link to 60 User Notes.  The migration marker is the durable
            # proof that the old prose was extracted and should be accepted by
            # validation in place of the legacy inline markers.
            has_inline_user_notes = (
                "<!-- USER_NOTES_START -->" in body
                and "<!-- USER_NOTES_END -->" in body
            )
            if ambiguous_user_notes(body):
                errors.append(f"{path}: ambiguous user note markers")
            elif not has_inline_user_notes and not has_external_user_note(root, frontmatter, body):
                errors.append(f"{path}: user note markers missing")
            if frontmatter.get("user_reading_status") not in READING: errors.append(f"{path}: invalid user_reading_status")
            if frontmatter.get("user_learning_status") not in LEARNING: errors.append(f"{path}: invalid user_learning_status")
            if frontmatter.get("user_reproduction_status") not in REPRODUCTION: errors.append(f"{path}: invalid user_reproduction_status")
            for field in LIST_FIELDS:
                if not isinstance(frontmatter.get(field), list): errors.append(f"{path}: {field} must be a list")
            for field in BOOL_FIELDS:
                if not isinstance(frontmatter.get(field), bool): errors.append(f"{path}: {field} must be boolean")
            for field in NUMBER_FIELDS:
                if not isinstance(frontmatter.get(field), (int, float)) or isinstance(frontmatter.get(field), bool): errors.append(f"{path}: {field} must be numeric")
            for field in ["ai_analyzed_at", "system_imported_at", "system_last_synced_at"]:
                value = frontmatter.get(field)
                if value is not None and value != "":
                    try:
                        parse_aware_datetime(value, field=field)
                    except ValueError as exc:
                        errors.append(f"{path}: {exc}")
        except Exception as exc: errors.append(f"{path}: {exc}")
    request_folders = [root / folders[key] for key in ("inbox", "processed_inbox", "failed_inbox")]
    for folder in request_folders:
        for path in folder.glob("*.md"):
            try:
                frontmatter, _ = read_note(path)
                if frontmatter.get("type") != "paper-import-request": errors.append(f"{path}: invalid request type")
                if frontmatter.get("status") not in {"pending", "processing", "completed", "failed"}: errors.append(f"{path}: invalid request status")
            except Exception as exc: errors.append(f"{path}: {exc}")
    return errors
