from __future__ import annotations
import json
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from paperflow.ai.web_inputs import CapturedWebAnalysis
from paperflow.ai.factory import make_adapter
from paperflow.ai.providers import ChatGPTWebProvider, make_provider
from paperflow.config import Config, ensure_layout
from paperflow.data.store import load_reusable_analysis, persist_layer_records
from paperflow.data.records import AnalysisIdentity
from paperflow.data.user_store import merge_and_save_user_record, merge_user_data
from paperflow.paths.templates import safe_component
from paperflow.paths.service import extracted_text_path, preview_record_paths, vault_paper_record_path
from paperflow.pdf_resolver import ResolvedPdf, resolve_current_pdf, resolve_indexed_versions, validate_pdf_file
from paperflow.revisions import RevisionCheckpoint
from paperflow.security.paths import resolve_under
from paperflow.database import Database
from paperflow.models import PaperMetadata
from paperflow.logging_config import configure_logging
from paperflow.obsidian.frontmatter import read_note
from paperflow.obsidian.artifacts import ensure_user_note, ingest_user_note
from paperflow.obsidian.note_renderer import render_paper
from paperflow.sources.arxiv import ArxivSource
from paperflow.sources.url_parser import parse_input
from paperflow.sources.web import fetch_generic
from paperflow.clock import WorkspaceClock
from paperflow.utils import atomic_json, atomic_write, iso_utc, safe_slug, sha256_bytes, sha256_file
from paperflow.workspace import AIProfile
from paperflow.taxonomy import canonicalize_topics
from paperflow.text_quality import short_title
from .deduplicate import decide
from .download import download_pdf
from .extract import extract_pdf
from .resources import find_resource_links
from .visuals import refresh_record_visuals


@dataclass(frozen=True)
class ImportUserIntent:
    """User-owned values explicitly submitted by an import surface."""

    priority: int
    favorite: bool
    queued: bool
    user_tags: tuple[str, ...]
    topic_hint: str = ""
    source: str = "form-flow"

    def user_values(self) -> dict[str, Any]:
        return {
            "user_priority": self.priority,
            "user_favorite": self.favorite,
            "user_reading_status": "queued" if self.queued else "inbox",
            "user_added_tags": list(self.user_tags),
        }

    def retry_context(self) -> dict[str, str]:
        return {
            "import_method": self.source,
            "topic_hint": self.topic_hint,
        }


def pending_analysis() -> dict[str, Any]:
    return {
        "ai_analysis_status": "pending", "ai_relevance_score": 0.0, "ai_relevance_reason": "", "ai_topic_primary": "", "ai_topics": [],
        "ai_method_family": [], "ai_task_types": [], "ai_robot_platforms": [], "ai_datasets": [], "ai_baselines": [],
        "ai_novelty_score": 0, "ai_novelty_confidence": 0.0, "ai_novelty_reason": "", "ai_completeness_score": 0,
        "ai_completeness_confidence": 0.0, "ai_completeness_reason": "", "ai_reproducibility_score": 0,
        "ai_reproducibility_confidence": 0.0, "ai_reproducibility_reason": "", "ai_overall_score": 0.0,
        "ai_overall_confidence": 0.0, "ai_recommendation": "待分析", "ai_summary_short": "尚未执行 AI 分析。",
        "ai_difficulty": "medium", "ai_math_level": "medium", "ai_code_level": "medium", "ai_estimated_reading_priority": 0,
        "sections": {},
    }


def _metadata(cfg: Config, value: str) -> PaperMetadata:
    parsed = parse_input(value)
    if parsed.kind == "arxiv":
        section = cfg.section("arxiv")
        cache_dir = cfg.root / ".paperflow/cache/arxiv" if cfg.section("retention").get("keep_raw_api_responses", True) else None
        return ArxivSource(section["timeout_seconds"], section["max_retries"], section["request_interval_seconds"], cache_dir=cache_dir).fetch(value)
    return fetch_generic(parsed, cfg.section("arxiv")["timeout_seconds"])


def _year_paths(cfg: Config, metadata: PaperMetadata) -> tuple[Path, Path, Path, Path]:
    ident = metadata.paper_arxiv_id or safe_slug(metadata.paper_uid.replace(":", "_"))
    year = str(metadata.paper_year or WorkspaceClock(str(cfg.timezone)).now().year)
    if cfg.workspace is not None:
        # Keep the importer on the same path-template contract as the
        # renderer/migration code.  The old importer bypassed the workspace
        # template and always created ``{paper_id}.md`` files, which made
        # papers added from Form Flow/subscriptions regress to ID-only names.
        preview = preview_record_paths(
            cfg.root,
            cfg.workspace,
            metadata.model_dump(mode="json"),
        )
        note_path = cfg.root / preview["note"]["new_path"]
        pdf_path = cfg.root / preview["pdf"]["new_path"]
    else:
        # Legacy paperflow.yaml workspaces do not have a WorkspaceSettings
        # object.  Still use a readable title fragment for newly imported
        # papers while retaining the arXiv ID suffix for uniqueness.
        title_fragment = safe_component(short_title(metadata.paper_title))
        note_path = cfg.path("paper_folder") / year / f"{title_fragment}-{ident}.md"
        pdf_path = cfg.path("pdf_folder") / year / ident / f"v{metadata.paper_arxiv_version}.pdf"
    return (
        note_path,
        pdf_path,
        vault_paper_record_path(cfg.root, metadata.paper_uid),
        extracted_text_path(cfg.root, metadata.paper_uid, metadata.paper_arxiv_version),
    )


def _analysis_targets(
    cfg: Config,
    provider: str | None,
    analysis_profile: str | None,
    analysis_model: str | None,
) -> list[tuple[str, str, AIProfile | None]]:
    """Resolve the selected profile and its specific fallback in execution order."""
    if cfg.workspace is None:
        options = cfg.section("analysis")
        primary = provider or options["provider"]
        targets: list[tuple[str, str, AIProfile | None]] = [(primary, "full_analysis", None)]
        fallback = options.get("fallback_provider")
        if fallback and fallback != primary:
            targets.append((fallback, "full_analysis", None))
        return targets

    settings = cfg.workspace.ai
    name = analysis_profile or settings.full_analysis_profile
    profile = settings.profiles[name]
    if provider and provider != profile.provider:
        matching = None
        if not analysis_profile:
            matching = next(
                (
                    (key, item) for key, item in settings.profiles.items()
                    if item.provider == provider
                ),
                None,
            )
        if matching is not None:
            name, profile = matching
        else:
            profile = profile.model_copy(update={"provider": provider, "model": ""})
    if analysis_model:
        profile = profile.model_copy(update={"model": analysis_model})
    targets = [(profile.provider, name, profile)]
    fallback_name = profile.fallback_profile
    fallback = settings.profiles.get(fallback_name)
    if fallback is not None and fallback_name != name:
        targets.append((fallback.provider, fallback_name, fallback))
    return targets


def import_paper(
    cfg: Config,
    value: str,
    *,
    priority: int = 3,
    topic: str = "",
    run_ai: bool = True,
    force: bool = False,
    favorite: bool = False,
    queued: bool = False,
    user_tags: list[str] | None = None,
    user_note: str = "",
    user_note_source_id: str | None = None,
    import_method: str = "manual",
    provider: str | None = None,
    analysis_profile: str | None = None,
    analysis_model: str | None = None,
    metadata_override: PaperMetadata | None = None,
    reuse_local_assets: bool = False,
    user_intent: ImportUserIntent | None = None,
    captured_web_analysis: CapturedWebAnalysis | None = None,
    verified_revision: ResolvedPdf | None = None,
) -> dict[str, Any]:
    ensure_layout(cfg)
    db = Database(cfg.root / ".paperflow/state/paperflow.db")
    logger = configure_logging(cfg.root)
    job_id = str(uuid.uuid4())
    paper_uid = ""
    failure_checkpoint: tuple[Path, dict[str, Any]] | None = None
    revision_checkpoint: RevisionCheckpoint | None = None
    preserve_existing_record = False
    try:
        db.set_import_job(job_id, paper_uid, "metadata_ready", "metadata")
        metadata = metadata_override or _metadata(cfg, value)
        paper_uid = metadata.paper_uid
        db.set_import_job(job_id, paper_uid, "metadata_ready", "metadata")
        logger.info("Metadata ready", extra={"run_id": job_id, "paper_uid": paper_uid, "stage": "metadata"})
        decision = decide(db, metadata, force)
        note_path, pdf_path, json_path, text_path = _year_paths(cfg, metadata)
        preserve_existing_record = json_path.exists()
        # The Hub stays put across revisions. A PDF is immutable per version,
        # so only same-version reimports may reuse the current PDF path.
        existing_record: dict[str, Any] = {}
        if json_path.exists():
            existing_record = json.loads(json_path.read_text(encoding="utf-8"))
            if existing_record.get("paper_uid") != paper_uid:
                raise ValueError("Existing paper record belongs to a different paper")
            existing_note = str(existing_record.get("note_path") or "").strip()
            existing_pdf = str(existing_record.get("paper_pdf_path") or "").strip()
            if existing_note:
                note_path = resolve_under(cfg.root, *Path(existing_note).parts)
            if existing_pdf:
                previous_pdf = resolve_under(cfg.root, *Path(existing_pdf).parts)
                previous_version = int(existing_record.get("paper_arxiv_version") or decision.existing_version or 1)
                if previous_version == metadata.paper_arxiv_version:
                    pdf_path = previous_pdf
                elif previous_pdf == pdf_path.resolve() and decision.action != "skip":
                    raise ValueError("Distinct paper versions require distinct PDF paths")
        # SQLite may be absent or lag behind a restored Workspace.
        current_version = max(
            decision.existing_version, int(existing_record.get("paper_arxiv_version") or 0)
        )
        if current_version > metadata.paper_arxiv_version and (
            decision.action != "skip" or not preserve_existing_record
        ):
            raise ValueError("Refusing to replace the current paper with an older version")
        intent_record = metadata.model_dump(mode="json") | existing_record
        intent_record["paper_uid"] = metadata.paper_uid
        intent_record["paper_short_title"] = str(
            intent_record.get("paper_short_title")
            or short_title(metadata.paper_title)
        )
        intent_record["note_path"] = note_path.relative_to(cfg.root).as_posix()
        if user_intent is not None:
            merge_and_save_user_record(
                cfg.root,
                intent_record,
                user_intent.user_values(),
            )
        # Explicit user-authored input must be persisted before system-work
        # deduplication or AI execution. A duplicate paper import may skip
        # system processing but must never discard a new Form Flow note.
        if user_note:
            if cfg.workspace is None:
                raise RuntimeError(
                    "Independent User Notes require a PaperFlow Workspace; "
                    "migrate this legacy Vault before importing Form Flow notes."
                )
            ingest_user_note(
                cfg.root,
                cfg.workspace,
                intent_record,
                content=user_note,
                source_id=user_note_source_id,
                locale=cfg.ui_locale.locale,
            )
        if decision.action == "skip" and json_path.exists():
            db.set_import_job(job_id, paper_uid, "completed", "deduplicate")
            logger.info("Existing paper skipped", extra={"run_id": job_id, "paper_uid": paper_uid, "stage": "deduplicate"})
            return {"status": "skipped", "paper_uid": metadata.paper_uid, "note_path": note_path.relative_to(cfg.root).as_posix()}
        indexed = resolve_indexed_versions(cfg.root, paper_uid) if cfg.workspace else {}
        if verified_revision is not None:
            from paperflow.pipeline.deduplicate import DedupResult

            previous = resolve_current_pdf(cfg.root, paper_uid, existing_record)
            if (
                not cfg.workspace
                or not reuse_local_assets
                or run_ai
                or verified_revision.paper_uid != paper_uid
                or previous.version != current_version
                or previous.sha256 != existing_record.get("system_content_hash")
                or verified_revision.version <= previous.version
                or verified_revision.version != metadata.paper_arxiv_version
                or verified_revision.path != pdf_path.resolve()
            ):
                raise ValueError("已验证的 PDF 与待升级的论文版本不匹配。")
            indexed[previous.version] = previous
            indexed[verified_revision.version] = verified_revision
            decision = DedupResult("update", previous.version)
        selected = indexed.get(metadata.paper_arxiv_version)
        if selected is not None:
            pdf_path = selected.path
        if decision.action == "update" and json_path.exists():
            snapshots = cfg.root / ".paperflow/data/papers/versions"
            snapshot = snapshots / f"{safe_slug(metadata.paper_uid)}-v{decision.existing_version}.json"
            if verified_revision is not None:
                if snapshot.resolve() != snapshot:
                    raise ValueError("原有版本快照路径不允许重定向。")
                if not snapshot.exists():
                    atomic_write(snapshot, json_path.read_bytes(), overwrite=False)
                elif snapshot.read_bytes() != json_path.read_bytes():
                    raise ValueError("原有版本快照与当前记录不一致，已停止升级。")
            else:
                snapshots.mkdir(parents=True, exist_ok=True)
                shutil.copy2(json_path, snapshot)
            db.record_version(metadata.paper_uid, decision.existing_version, snapshot.relative_to(cfg.root).as_posix())
        content_hash = ""
        extraction = {"headings": [], "page_count": 0}
        if reuse_local_assets:
            if not json_path.exists():
                raise FileNotFoundError(
                    f"Local paper record is missing: {json_path}"
                )
            existing_record = json.loads(json_path.read_text(encoding="utf-8"))
            if captured_web_analysis is not None:
                pdf_path = captured_web_analysis.pdf.path
            if not pdf_path.exists():
                raise FileNotFoundError(
                    f"Local PDF is missing: {pdf_path}"
                )
            content_hash = sha256_file(pdf_path)
            expected_hash = verified_revision.sha256 if verified_revision is not None else (
                captured_web_analysis.pdf.sha256
                if captured_web_analysis is not None
                else existing_record.get("system_content_hash")
            )
            if expected_hash and content_hash != expected_hash:
                raise ValueError("Local PDF SHA-256 differs from the selected paper")
            if text_path.exists() and verified_revision is None:
                extraction = existing_record.get("extraction") or {
                    "headings": [],
                    "page_count": 0,
                }
            else:
                extraction = extract_pdf(pdf_path, text_path)
            db.set_import_job(job_id, paper_uid, "text_extracted", "local-assets")
        elif metadata.paper_pdf_url:
            db.set_import_job(job_id, paper_uid, "pdf_downloaded", "download")
            content_hash = download_pdf(metadata.paper_pdf_url, pdf_path, cfg.section("arxiv")["max_pdf_size_mb"], cfg.section("arxiv")["timeout_seconds"])
            db.set_import_job(job_id, paper_uid, "text_extracted", "extract")
            extraction = extract_pdf(pdf_path, text_path)
        else:
            text_path.parent.mkdir(parents=True, exist_ok=True)
            text_path.write_text(metadata.paper_abstract, encoding="utf-8")
            content_hash = sha256_bytes(metadata.paper_abstract.encode())
        extracted_text = text_path.read_text(encoding="utf-8", errors="replace")
        resource_links = find_resource_links(metadata.paper_abstract + "\n" + extracted_text)
        for key, value in resource_links.items():
            if value and not getattr(metadata, key):
                setattr(metadata, key, value)
        analysis = pending_analysis()
        targets: list[tuple[str, str, AIProfile | None]]
        if captured_web_analysis is not None and captured_web_analysis.publisher:
            # A producer has already performed the analysis. A consumer needs neither
            # that provider's account nor a matching local executable or profile.
            if provider is None:
                raise RuntimeError("Web analysis exchange requires a provider name")
            targets = [(provider, "web_exchange", None)]
        else:
            targets = (
                _analysis_targets(cfg, provider, analysis_profile, analysis_model) if run_ai else []
            )
            if captured_web_analysis is not None:
                targets = targets[:1]
        used_provider, used_profile, _ = targets[0] if targets else ("", "", None)
        model = ""
        analyzed_at: str | None = None
        if captured_web_analysis is not None and captured_web_analysis.analyzed_at:
            analyzed_at = captured_web_analysis.analyzed_at
        analysis_reused = False
        failure_checkpoint = (
            json_path,
            metadata.model_dump(mode="json")
            | analysis
            | {
                "paper_pdf_path": (
                    pdf_path.relative_to(cfg.root).as_posix()
                    if pdf_path.exists()
                    else ""
                ),
                "note_path": note_path.relative_to(cfg.root).as_posix(),
                "json_path": json_path.relative_to(cfg.root).as_posix(),
                "paper_short_title": short_title(metadata.paper_title),
                "version_change_note": f"当前版本 v{metadata.paper_arxiv_version}。",
                "extraction": extraction,
                "system_content_hash": content_hash,
                "system_import_method": import_method,
                "system_imported_at": iso_utc(),
                "system_last_synced_at": iso_utc(),
                "system_pipeline_version": "0.1.0",
                "system_requires_manual_review": not bool(metadata.paper_pdf_url),
                "system_status": "failed",
                "system_error": "",
                "system_retry_context": (
                    user_intent.retry_context()
                    if user_intent is not None
                    else existing_record.get("system_retry_context")
                ),
                "ai_analysis_provider": used_provider if run_ai else "",
                "ai_analysis_model": "",
                "ai_analysis_profile": used_profile if run_ai else "",
                "ai_analysis_prompt_version": PROMPT_VERSION if run_ai else "",
                "ai_analyzed_at": None,
            },
        )
        if run_ai:
            db.set_import_job(job_id, paper_uid, "analysis_running", "analysis")
            analysis_cfg = cfg.section("analysis")
            retries = int(analysis_cfg.get("retry_invalid_output", 0))
            last_error: Exception | None = None
            completed = False
            for candidate_index, (candidate_provider, profile_name, profile) in enumerate(targets):
                for _attempt in range(retries + 1):
                    analysis_run_id = str(uuid.uuid4())
                    selected_model = ""
                    try:
                        if cfg.workspace is not None and (
                            profile is not None or captured_web_analysis is not None
                        ):
                            used_profile = profile_name
                            if captured_web_analysis is not None:
                                selected_model = captured_web_analysis.model
                            else:
                                assert profile is not None
                                provider_config = cfg.workspace.ai.providers[candidate_provider]
                                selected_model = profile.model or provider_config.model
                            identity = AnalysisIdentity(
                                provider=candidate_provider,
                                model=selected_model,
                                profile=profile_name,
                                prompt_version=PROMPT_VERSION,
                                source_content_hash=content_hash,
                                result_sha256=(
                                    captured_web_analysis.result_sha256 if captured_web_analysis else ""
                                ),
                            )
                            paper_id = safe_component(
                                (
                                    metadata.paper_arxiv_id
                                    or metadata.paper_uid
                                ).replace(":", "_")
                            )
                            # The active web model depends on the account's currently visible menu.
                            stored = None
                            if candidate_provider != "chatgpt-web" or captured_web_analysis is not None:
                                stored = load_reusable_analysis(
                                    cfg.root,
                                    paper_id=paper_id,
                                    source_version=metadata.paper_arxiv_version,
                                    identity=identity,
                                )
                            if stored is None:
                                if captured_web_analysis is None:
                                    adapter = make_provider(
                                        candidate_provider, cfg.root, provider_config
                                    )
                                    if isinstance(adapter, ChatGPTWebProvider):
                                        # During an upgrade the published index still selects
                                        # the old version until the new analysis succeeds.
                                        adapter.selected_pdf = validate_pdf_file(
                                            cfg.root, paper_uid, metadata.paper_arxiv_version,
                                            pdf_path, expected_sha256=content_hash,
                                        )
                                    result = adapter.analyze(metadata, text_path, profile)
                                    actual_model = adapter.actual_model
                                else:
                                    result = captured_web_analysis.analysis
                                    actual_model = captured_web_analysis.model
                                if actual_model:
                                    selected_model = actual_model
                                    identity = identity.model_copy(update={"model": selected_model})
                                    stored = load_reusable_analysis(
                                        cfg.root,
                                        paper_id=paper_id,
                                        source_version=metadata.paper_arxiv_version,
                                        identity=identity,
                                    )
                            if stored is not None:
                                analysis = stored["analysis"]
                                analysis_reused = True
                                analyzed_at = str(
                                    stored.get("analyzed_at")
                                    or analysis.get("ai_analyzed_at")
                                    or ""
                                ) or None
                                model = selected_model
                                used_provider = candidate_provider
                                db.record_analysis(
                                    analysis_run_id,
                                    metadata.paper_uid,
                                    candidate_provider,
                                    model,
                                    PROMPT_VERSION,
                                    "reused",
                                )
                                db.set_import_job(
                                    job_id,
                                    paper_uid,
                                    "analysis_complete",
                                    "analysis-reused",
                                )
                                completed = True
                                break
                        else:
                            legacy_model = analysis_cfg.get("model")
                            if candidate_index == 0 and analysis_model:
                                legacy_model = analysis_model
                            adapter = make_adapter(
                                candidate_provider, cfg.root, analysis_cfg["timeout_seconds"], legacy_model
                            )
                            result = adapter.analyze(metadata, text_path)
                            selected_model = (
                                getattr(adapter, "actual_model", "")
                                or getattr(adapter, "model", "")
                                or ""
                            )
                        analysis = result.model_dump()
                        model = selected_model
                        used_provider = candidate_provider
                        db.record_analysis(
                            analysis_run_id,
                            metadata.paper_uid,
                            candidate_provider,
                            model,
                            PROMPT_VERSION,
                            analysis["ai_analysis_status"],
                        )
                        db.set_import_job(job_id, paper_uid, "analysis_complete", "analysis")
                        completed = True
                        break
                    except Exception as exc:
                        last_error = exc
                        db.record_analysis(
                            analysis_run_id,
                            metadata.paper_uid,
                            candidate_provider,
                            selected_model,
                            PROMPT_VERSION,
                            "failed",
                        )
                if completed:
                    break
            if not completed:
                if last_error is None:
                    raise RuntimeError("AI analysis did not produce a result")
                raise last_error
            if analyzed_at is None:
                analyzed_at = iso_utc()
        record = metadata.model_dump(mode="json") | analysis
        primary, canonical_topics, unmatched_topics = canonicalize_topics(
            cfg.root,
            record.get("ai_topic_primary", ""),
            record.get("ai_topics", []),
            " ".join([metadata.paper_title, metadata.paper_abstract, *record.get("ai_method_family", []), *record.get("ai_task_types", [])]),
        )
        record["ai_topic_primary"] = primary
        record["ai_topics"] = canonical_topics
        record["paper_short_title"] = short_title(metadata.paper_title)
        record["version_change_note"] = (f"由 v{decision.existing_version} 更新到 v{metadata.paper_arxiv_version}；旧分析已保存快照。" if decision.action == "update" else f"当前版本 v{metadata.paper_arxiv_version}。")
        record.update({
            "paper_pdf_path": pdf_path.relative_to(cfg.root).as_posix() if pdf_path.exists() else "",
            "paper_has_code": bool(metadata.paper_code_url), "paper_has_project_page": bool(metadata.paper_project_url), "paper_has_dataset": bool(metadata.paper_dataset_url),
            "ai_analysis_provider": used_provider if run_ai else "", "ai_analysis_model": model, "ai_analysis_profile": used_profile if run_ai else "", "ai_analysis_prompt_version": PROMPT_VERSION if run_ai else "",
        "ai_analyzed_at": analyzed_at if run_ai else None, "user_priority": priority, "user_favorite": favorite,
            "user_reading_status": "queued" if queued else "inbox", "user_learning_status": "none", "user_rating": 0,
            "user_reproduction_status": "none", "user_added_tags": user_tags or [], "user_last_read_at": None, "user_next_review_at": None,
        "system_import_method": import_method, "system_imported_at": iso_utc(), "system_last_synced_at": iso_utc(),
            "system_content_hash": content_hash, "system_pipeline_version": "0.1.0", "system_requires_manual_review": not bool(metadata.paper_pdf_url) or bool(unmatched_topics), "system_error": "",
            "extraction": extraction,
        })
        if captured_web_analysis is not None and captured_web_analysis.publisher:
            record["ai_analysis_publisher"] = captured_web_analysis.publisher
        if captured_web_analysis is not None and captured_web_analysis.result_sha256:
            record["web_result_sha256"] = captured_web_analysis.result_sha256
            if captured_web_analysis.publisher == "gpt-pro":
                from paperflow.ai.evidence_review import save_review

                save_review(cfg.root, record, pdf_path)
        if pdf_path.exists() and (not reuse_local_assets or extraction.get("visual_extraction_status") not in {"complete", "no-captioned-figures"}):
            try:
                refresh_record_visuals(cfg.root, record, local_only=reuse_local_assets)
            except Exception as exc:
                record["extraction"]["visual_assets"] = []
                record["extraction"]["visual_extraction_status"] = "failed"
                record["extraction"]["visual_extraction_error"] = str(exc)
        if topic:
            topic_primary, topic_values, topic_unmatched = canonicalize_topics(cfg.root, topic, [topic])
            if not record["ai_topic_primary"] and topic_primary:
                record["ai_topic_primary"] = topic_primary
            record["ai_topics"] = list(
                dict.fromkeys([*record["ai_topics"], *topic_values])
            )
            unmatched_topics.extend(value for value in topic_unmatched if value not in unmatched_topics)
            record["system_requires_manual_review"] = record["system_requires_manual_review"] or bool(topic_unmatched)
        if unmatched_topics:
            review_path = cfg.path("manual_review_folder") / f"{safe_slug(metadata.paper_uid)}-topics.md"
            atomic_write(review_path, "---\ntype: paper-topic-review\npaper_uid: " + metadata.paper_uid + "\nstatus: pending\ncreated_at: " + iso_utc() + "\n---\n\n# Topic 人工审核\n\n以下 AI 候选主题未自动创建：\n\n" + "\n".join(f"- {value}" for value in unmatched_topics) + "\n")
        existing_frontmatter: dict[str, Any] = {}
        if note_path.exists():
            existing_frontmatter, _ = read_note(note_path)
            if existing_frontmatter.get("system_imported_at"):
                record["system_imported_at"] = existing_frontmatter["system_imported_at"]
        # The aggregate compatibility record is persisted after rendering, so
        # merge the durable user sidecar into the caller-owned record here.
        # render_paper also merges it for the Markdown projection, but its
        # local mapping must not be relied on to update this JSON projection.
        if verified_revision is not None:
            record.update({k: v for k, v in existing_record.items() if k.startswith("user_")})
        record.update(merge_user_data(cfg.root, record, existing_frontmatter))
        record["note_path"] = note_path.relative_to(cfg.root).as_posix()
        record["json_path"] = json_path.relative_to(cfg.root).as_posix()
        if cfg.workspace is not None:
            ensure_user_note(
                cfg.root,
                cfg.workspace,
                record,
                locale=cfg.ui_locale.locale,
            )
        if verified_revision is not None:
            revision_checkpoint = RevisionCheckpoint(cfg.root, note_path, record)
        render_paper(cfg.root, record, note_path, import_method, cfg.ui_locale.locale)
        if revision_checkpoint:
            revision_checkpoint.written(revision_checkpoint.note, revision_checkpoint.user)
        db.set_import_job(job_id, paper_uid, "rendered", "render")
        if not revision_checkpoint:
            atomic_json(json_path, record)
        if cfg.workspace:
            record["layer_paths"] = persist_layer_records(
                cfg.root,
                record,
                preserve_existing_raw=preserve_existing_record,
            )
            if revision_checkpoint:
                revision_checkpoint.written(revision_checkpoint.derived, revision_checkpoint.user)
                if not pdf_path.is_file() or sha256_file(pdf_path) != content_hash:
                    raise ValueError("待升级的 PDF 已改变，已停止升级。")
            else:
                atomic_json(json_path, record)
            if pdf_path.exists():
                from paperflow.annotations.pdf_versions import build_pdf_index

                versions = {} if verified_revision is not None else {
                    int(item.stem[1:]): item
                    for item in pdf_path.parent.glob("v*.pdf")
                    if item.is_file() and item.stem[1:].isdecimal()
                }
                versions.update({version: item.path for version, item in indexed.items()})
                versions[metadata.paper_arxiv_version] = pdf_path
                build_pdf_index(
                    cfg.root,
                    metadata.paper_uid,
                    [
                        {
                            "version": version,
                            "path": item.relative_to(cfg.root).as_posix(),
                        }
                        for version, item in sorted(versions.items())
                    ],
                    current_version=metadata.paper_arxiv_version,
                )
                if revision_checkpoint:
                    revision_checkpoint.written(revision_checkpoint.index)
                    published = json.loads(revision_checkpoint.index.read_bytes())
                    if {item["version"]: item["sha256"] for item in published["versions"]} != {
                        version: item.sha256 for version, item in indexed.items()
                    }:
                        raise ValueError("版本 PDF 在建立索引期间已改变，已停止升级。")
            if revision_checkpoint:
                # Switch the record only after the new projections and index
                # are durable. Before this point a failed upgrade is retryable.
                if json.loads(json_path.read_bytes()) != existing_record:
                    raise ValueError("当前论文记录已被外部修改，已停止升级。")
                atomic_json(json_path, record)
                revision_checkpoint = None
        db.upsert_paper(record)
        if not cfg.section("retention").get("keep_extracted_text", True):
            text_path.unlink(missing_ok=True)
        db.set_import_job(job_id, paper_uid, "completed", "completed")
        logger.info("Paper import completed", extra={"run_id": job_id, "paper_uid": paper_uid, "stage": "completed"})
        payload = {
            "status": "updated" if decision.action == "update" else "imported",
            "paper_uid": metadata.paper_uid,
            "note_path": record["note_path"],
            "record": record,
        }
        if captured_web_analysis is not None:
            payload["analysis_reused"] = analysis_reused
        return payload
    except Exception as exc:
        if revision_checkpoint:
            revision_checkpoint.restore()
        if failure_checkpoint is not None and not preserve_existing_record:
            checkpoint_path, checkpoint = failure_checkpoint
            checkpoint["ai_analysis_status"] = "failed"
            checkpoint["system_status"] = "failed"
            checkpoint["system_error"] = str(exc)
            atomic_json(checkpoint_path, checkpoint)
        db.set_import_job(job_id, paper_uid, "failed_retryable", "failed", str(exc))
        logger.error(str(exc), extra={"run_id": job_id, "paper_uid": paper_uid, "stage": "failed", "error_type": type(exc).__name__})
        raise
    finally:
        db.close()
PROMPT_VERSION = "paper-analysis-v3"
