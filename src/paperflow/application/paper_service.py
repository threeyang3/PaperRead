from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from paperflow.ai.edge_handoff import (
    legacy_edge_result_applied,
    load_edge_reply,
    prepare_edge_analysis,
)
from paperflow.ai.web_exchange import load_web_result, prepare_web_exchange
from paperflow.annotations.store import zotero_mirrors
from paperflow.clock import parse_aware_datetime
from paperflow.config import Config, ensure_layout, load_config
from paperflow.data.user_store import (
    merge_user_data,
    merge_user_values,
    save_user_record,
)
from paperflow.database import Database
from paperflow.locking import FileLock, pipeline_lock
from paperflow.obsidian.artifacts import artifact_path
from paperflow.obsidian.frontmatter import read_note, write_note
from paperflow.paths.service import extracted_text_path, vault_paper_record_path
from paperflow.pipeline.analyze import analyze_uid
from paperflow.pipeline.import_paper import ImportUserIntent, import_paper
from paperflow.pipeline.render import render_uid
from paperflow.utils import atomic_json, safe_slug, sha256_bytes
from paperflow.workspace import ProviderConfig


@dataclass(frozen=True)
class AddPaperRequest:
    """Application input shared by CLI and request-driven adapters."""

    source: str
    run_ai: bool = True
    topic_hint: str | None = None
    priority: int | None = None
    favorite: bool | None = None
    queued: bool | None = None
    user_tags: tuple[str, ...] | None = None
    user_note: str | None = None
    source_request_id: str | None = None
    import_method: str = "manual"
    force_refresh: bool = False
    provider: str | None = None

    def import_intent(self) -> ImportUserIntent | None:
        # CLI defaults describe a new import but are not durable user updates
        # for a duplicate. Request-driven adapters explicitly identify their
        # source so defaults and user intent cannot be confused.
        if self.import_method != "form-flow" and self.source_request_id is None:
            return None
        return ImportUserIntent(
            priority=self.priority if self.priority is not None else 3,
            favorite=self.favorite if self.favorite is not None else False,
            queued=self.queued if self.queued is not None else False,
            user_tags=self.user_tags or (),
            topic_hint=self.topic_hint or "",
            source=self.import_method,
        )


@dataclass(frozen=True)
class OperationResult:
    """Small, adapter-neutral result for a completed paper operation."""

    status: str
    paper_uid: str
    stage: str = ""
    message: str = ""
    artifacts: dict[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    retryable: bool = False

    def to_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "status": self.status,
            "paper_uid": self.paper_uid,
        }
        if self.stage:
            value["stage"] = self.stage
        if self.message:
            value["message"] = self.message
        value.update(self.artifacts)
        if self.warnings:
            value["warnings"] = list(self.warnings)
        if self.retryable:
            value["retryable"] = True
        return value


class PaperApplicationService:
    """Stable core-paper operations for CLI and future UI adapters.

    Existing pipeline functions remain the implementation boundary.  This
    service only centralizes Vault resolution, locking, and result assembly so
    user interfaces cannot silently grow independent workflow variants.
    """

    def __init__(
        self,
        vault: Path | None = None,
        *,
        config: Config | None = None,
    ):
        self.config = config or load_config(vault)
        ensure_layout(self.config)

    def _record_path(self, paper_uid: str) -> Path:
        return vault_paper_record_path(self.config.root, paper_uid)

    def _operation_result(self, payload: dict[str, Any]) -> OperationResult:
        paper_uid = str(payload.get("paper_uid") or "")
        db = Database(self.config.root / ".paperflow/state/paperflow.db")
        try:
            job = db.latest_import_job(paper_uid) if paper_uid else None
        finally:
            db.close()
        artifacts = {
            key: value for key, value in payload.items() if key not in {"status", "paper_uid"}
        }
        return OperationResult(
            status=str(payload.get("status") or "completed"),
            paper_uid=paper_uid,
            stage=str((job or {}).get("stage") or ""),
            artifacts=artifacts,
            retryable=str((job or {}).get("status") or "") == "failed_retryable",
        )

    def _refresh_user_projection(
        self,
        paper_uid: str,
        intent: ImportUserIntent,
    ) -> bool:
        record_path = self._record_path(paper_uid)
        record = json.loads(record_path.read_text(encoding="utf-8"))
        note_value = str(record.get("note_path") or "").strip()
        note_path = self.config.root / note_value if note_value else None
        frontmatter: dict[str, Any] = {}
        body = ""
        if note_path and note_path.is_file():
            frontmatter, body = read_note(note_path)
        merged = merge_user_values(
            merge_user_data(self.config.root, record, frontmatter),
            intent.user_values(),
        )
        save_user_record(self.config.root, record, merged)
        record.update(merged)
        atomic_json(record_path, record)
        if note_path and note_path.is_file():
            refreshed_frontmatter = dict(frontmatter)
            refreshed_frontmatter.update(merged)
            write_note(note_path, refreshed_frontmatter, body)
        db = Database(self.config.root / ".paperflow/state/paperflow.db")
        try:
            db.upsert_paper(record)
        finally:
            db.close()
        return bool(note_path and note_path.is_file())

    def add(self, request: AddPaperRequest, *, held_lock: FileLock | None = None) -> OperationResult:
        intent = request.import_intent()
        with pipeline_lock(self.config.root, held_lock):
            payload = import_paper(
                self.config,
                request.source,
                priority=request.priority if request.priority is not None else 3,
                topic=request.topic_hint or "",
                run_ai=request.run_ai,
                force=request.force_refresh,
                favorite=request.favorite if request.favorite is not None else False,
                queued=request.queued if request.queued is not None else False,
                user_tags=list(request.user_tags or ()),
                user_note=request.user_note or "",
                user_note_source_id=request.source_request_id,
                import_method=request.import_method,
                provider=request.provider,
                user_intent=intent,
            )
            if payload.get("status") == "skipped" and intent is not None:
                payload["system_work"] = "skipped"
                payload["user_state_updated"] = True
                payload["projection_refreshed"] = self._refresh_user_projection(
                    str(payload["paper_uid"]),
                    intent,
                )
        return self._operation_result(payload)

    def add_paper(
        self,
        source: str,
        *,
        priority: int = 3,
        topic: str = "",
        run_ai: bool = True,
        force_refresh: bool = False,
        provider: str | None = None,
    ) -> dict[str, Any]:
        return self.add(
            AddPaperRequest(
                source=source,
                priority=priority,
                topic_hint=topic,
                run_ai=run_ai,
                force_refresh=force_refresh,
                provider=provider,
            )
        ).to_dict()

    def analyze(
        self,
        paper_uid: str,
        *,
        provider: str | None = None,
    ) -> OperationResult:
        with FileLock(self.config.root / ".paperflow/runtime/pipeline.lock"):
            payload = analyze_uid(self.config, paper_uid, provider)
        return self._operation_result(payload)

    def analyze_paper(
        self,
        paper_uid: str,
        *,
        provider: str | None = None,
    ) -> dict[str, Any]:
        return self.analyze(paper_uid, provider=provider).to_dict()

    def _edge_provider(self) -> ProviderConfig:
        workspace = self.config.workspace
        if workspace is None or "chatgpt-web" not in workspace.ai.providers:
            raise ValueError("The attached Edge workflow requires a Workspace with chatgpt-web")
        return workspace.ai.providers["chatgpt-web"]

    def prepare_edge(
        self, paper_uid: str, *, allow_pdf_upload: bool = False
    ) -> dict[str, Any]:
        if not (self._edge_provider().allow_pdf_upload or allow_pdf_upload):
            raise PermissionError("PDF upload requires explicit --allow-pdf-upload consent")
        with pipeline_lock(self.config.root):
            return prepare_edge_analysis(self.config.root, paper_uid)

    def prepare_web_exchange(
        self, paper_uid: str, provider: str, *, allow_pdf_upload: bool = False, gpt_pro: bool = False
    ) -> dict[str, Any]:
        if self.config.workspace is None:
            raise ValueError("Web analysis exchange requires a PaperFlow Workspace")
        with pipeline_lock(self.config.root):
            return prepare_web_exchange(
                self.config.root, paper_uid, provider, allow_pdf_upload=allow_pdf_upload, gpt_pro=gpt_pro
            )

    def consume_web_packet(self, packet: dict, *, paper_uid: str | None = None, repository: Path | None = None) -> dict:
        from paperflow.discussion import import_discussion

        if self.config.workspace is None:
            raise ValueError("Web analysis exchange requires a PaperFlow Workspace")
        if paper_uid is not None and paper_uid != packet.get("paper_uid"):
            raise ValueError("回包论文与当前论文不同，请确认 Zotero 中打开的论文。")
        if packet.get("protocol") == "paperflow.discussion.v1":
            return import_discussion(self.config, packet, repository)
        if repository is not None:
            raise ValueError("ReadPaper writeback requires a follow-up reply")
        result = self.import_web_result(paper_uid, packet)
        record = result.artifacts["record"]
        return {
            "paper_uid": record["paper_uid"],
            "model": record["ai_analysis_model"],
            "note_path": record["note_path"],
            "analysis_reused": bool(result.artifacts.get("analysis_reused")),
            "provider": record["ai_analysis_provider"],
            "producer": record["ai_analysis_publisher"],
            "source_version": record["paper_arxiv_version"],
            "pdf_sha256": record["system_content_hash"],
            "web_result_sha256": record["web_result_sha256"],
        }

    def import_web_result(
        self, paper_uid: str | None, result_path: Path | dict[str, Any], *,
        expected_provider: str | None = None, preserve_newer: bool = False,
    ) -> OperationResult:
        if self.config.workspace is None:
            raise ValueError("Web analysis exchange requires a PaperFlow Workspace")
        with pipeline_lock(self.config.root):
            provider, captured = load_web_result(self.config.root, paper_uid, result_path)
            if expected_provider is not None and expected_provider != provider:
                raise ValueError("Web result provider does not match the selected repository file")
            if preserve_newer:
                uid = captured.pdf.paper_uid
                record = json.loads(self._record_path(uid).read_bytes())
                current = record.get("ai_analyzed_at")
                if current and parse_aware_datetime(current) > parse_aware_datetime(captured.analyzed_at):
                    return OperationResult("newer-local-analysis", uid, artifacts={"record": record})
            from paperflow.readpaper import attach_known_reading

            attach_known_reading(self.config.root, captured.pdf)
            payload = analyze_uid(
                self.config,
                captured.pdf.paper_uid,
                provider,
                captured_web_analysis=captured,
            )
        return self._operation_result(payload)

    def complete_edge(self, paper_uid: str, result_path: Path) -> OperationResult:
        self._edge_provider()
        with pipeline_lock(self.config.root):
            captured, reply, directory = load_edge_reply(self.config.root, paper_uid, result_path)
            receipt_path = directory / "receipt.json"
            receipt = {
                "conversation_url": reply.conversation_url,
                "model": captured.model,
                "response_sha256": sha256_bytes(reply.response.encode("utf-8")),
            }
            if receipt_path.exists():
                saved = json.loads(receipt_path.read_text(encoding="utf-8"))
                applied = saved.pop("applied", None)
                if saved != receipt:
                    raise ValueError("This Edge analysis job already accepted a different reply")
                current = json.loads(self._record_path(paper_uid).read_bytes())
                if applied is True or (
                    applied is None
                    and legacy_edge_result_applied(self.config.root, current, captured)
                ):
                    return self._operation_result(
                        {
                            "paper_uid": paper_uid,
                            "status": "reused",
                            "analysis_reused": True,
                            "record": current,
                            "note_path": current.get("note_path", ""),
                        }
                    )
            else:
                atomic_json(receipt_path, {**receipt, "applied": False})
            payload = analyze_uid(
                self.config,
                paper_uid,
                "chatgpt-web",
                analysis_model=captured.model,
                captured_web_analysis=captured,
            )
            atomic_json(receipt_path, {**receipt, "applied": True})
        return self._operation_result(payload)

    def refresh(self, paper_uid: str) -> OperationResult:
        record = json.loads(self._record_path(paper_uid).read_text(encoding="utf-8"))
        source = record.get("paper_abs_url") or record.get("paper_pdf_url")
        if paper_uid.startswith("arxiv:") and record.get("paper_uid") == paper_uid:
            # Explicit add links pin a revision. Refresh asks for the latest.
            source = "https://arxiv.org/abs/" + paper_uid.removeprefix("arxiv:")
        if not source:
            raise ValueError(f"Paper {paper_uid} has no refreshable source URL")
        with FileLock(self.config.root / ".paperflow/runtime/pipeline.lock"):
            payload = import_paper(self.config, source, force=True)
        return self._operation_result(payload)

    def refresh_paper(self, paper_uid: str) -> dict[str, Any]:
        return self.refresh(paper_uid).to_dict()

    def render(self, paper_uid: str) -> OperationResult:
        with FileLock(self.config.root / ".paperflow/runtime/pipeline.lock"):
            note_path = render_uid(self.config, paper_uid)
        return OperationResult(
            status="completed",
            paper_uid=paper_uid,
            stage="render",
            artifacts={"note_path": str(note_path)},
        )

    def render_paper(self, paper_uid: str) -> Path:
        return Path(str(self.render(paper_uid).artifacts["note_path"]))

    def inspect(self, paper_uid: str) -> dict[str, Any]:
        return self.inspect_paper(paper_uid)

    def inspect_paper(self, paper_uid: str) -> dict[str, Any]:
        record_path = self._record_path(paper_uid)
        if not record_path.exists():
            return {"paper_uid": paper_uid, "exists": False}
        record = json.loads(record_path.read_text(encoding="utf-8"))
        canonical_uid = str(record.get("paper_uid") or paper_uid)

        def artifact(relative: str | None) -> tuple[bool, str]:
            value = str(relative or "").strip()
            path = self.config.root / value if value else None
            return bool(path and path.is_file()), value

        layer_paths = record.get("layer_paths") or {}
        raw_exists, raw_path = artifact(layer_paths.get("raw"))
        pdf_exists, pdf_path = artifact(record.get("paper_pdf_path"))
        note_exists, note_path = artifact(record.get("note_path"))
        text_path = extracted_text_path(
            self.config.root, canonical_uid, int(record.get("paper_arxiv_version") or 1)
        )
        ai_record_exists, ai_record_path = artifact(layer_paths.get("ai"))

        ai_note_exists = False
        ai_note_path = ""
        user_note_exists = False
        user_note_path = ""
        review_info: dict[str, Any] = {"exists": False}
        annotation_count = 0
        if self.config.workspace is not None:
            ai_note = artifact_path(
                self.config.root,
                self.config.workspace,
                record,
                "ai_analysis_note",
            )
            user_note = artifact_path(
                self.config.root,
                self.config.workspace,
                record,
                "user_note",
            )
            ai_note_exists = ai_note.is_file()
            ai_note_path = ai_note.relative_to(self.config.root).as_posix()
            user_note_exists = user_note.is_file()
            user_note_path = user_note.relative_to(self.config.root).as_posix()
            review_root = self.config.root / self.config.workspace.paths.paper_review.root
            candidates = sorted(review_root.rglob("*.review.md")) if review_root.exists() else []
            for candidate in candidates:
                try:
                    frontmatter, _ = read_note(candidate)
                except Exception:
                    continue
                if str(frontmatter.get("paper_uid") or "") == canonical_uid:
                    review_info = {
                        "exists": True,
                        "path": candidate.relative_to(self.config.root).as_posix(),
                        "review_id": str(frontmatter.get("review_id") or ""),
                    }
                    break
            annotation_root = self.config.root / self.config.workspace.paths.annotation_note.root
            candidates = (
                annotation_root.rglob("*.annotation.md") if annotation_root.exists() else []
            )
            for candidate in candidates:
                try:
                    frontmatter, _ = read_note(candidate)
                except Exception:
                    continue
                if str(frontmatter.get("paper_uid") or "") == canonical_uid:
                    annotation_count += 1
            annotation_count += sum(
                1 for mirror in zotero_mirrors(self.config.root, canonical_uid)
                if not mirror.get("deleted")
            )

        reasons: list[str] = []
        topic_review = (
            self.config.path("manual_review_folder") / f"{safe_slug(canonical_uid)}-topics.md"
        )
        if topic_review.exists():
            reasons.append("unmatched-topic")
        if not pdf_exists:
            reasons.append("missing-pdf")
        if record.get("system_requires_manual_review") and not reasons:
            reasons.append("unspecified")

        db = Database(self.config.root / ".paperflow/state/paperflow.db")
        try:
            latest_job = db.latest_import_job(canonical_uid)
        finally:
            db.close()
        return {
            "paper_uid": canonical_uid,
            "exists": True,
            "raw": {"exists": raw_exists, "path": raw_path},
            "pdf": {
                "exists": pdf_exists,
                "path": pdf_path,
                "sha256": (
                    hashlib.sha256((self.config.root / pdf_path).read_bytes()).hexdigest()
                    if pdf_exists
                    else ""
                ),
            },
            "text": {
                "exists": text_path.is_file(),
                "path": text_path.relative_to(self.config.root).as_posix(),
            },
            "ai": {
                "exists": ai_record_exists,
                "path": ai_record_path,
                "markdown_exists": ai_note_exists,
                "markdown_path": ai_note_path,
                "provider": record.get("ai_analysis_provider", ""),
                "model": record.get("ai_analysis_model", ""),
                "analyzed_at": record.get("ai_analyzed_at"),
                "status": record.get("ai_analysis_status", "pending"),
            },
            "paper_hub": {"exists": note_exists, "path": note_path},
            "user_note": {
                "exists": user_note_exists,
                "path": user_note_path,
            },
            "review": review_info,
            "annotations": {"count": annotation_count},
            "manual_review": {
                "required": bool(record.get("system_requires_manual_review")),
                "reasons": reasons,
            },
            "job": latest_job,
        }
