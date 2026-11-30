from __future__ import annotations
import json
from typing import Any
from paperflow.ai.edge_handoff import CapturedWebAnalysis
from paperflow.config import Config
from paperflow.models import PaperMetadata
from paperflow.paths.service import vault_paper_record_path
from .import_paper import import_paper


def analyze_uid(
    cfg: Config,
    uid: str,
    provider: str | None = None,
    cancellation_token: Any | None = None,
    *,
    analysis_profile: str | None = None,
    analysis_model: str | None = None,
    captured_web_analysis: CapturedWebAnalysis | None = None,
):
    if cancellation_token is not None:
        cancellation_token.raise_if_cancelled()
    path = vault_paper_record_path(cfg.root, uid)
    record = json.loads(path.read_text(encoding="utf-8"))
    retry_context = record.get("system_retry_context") or {}
    metadata = PaperMetadata.model_validate(
        {
            name: record[name]
            for name in PaperMetadata.model_fields
            if name in record
        }
    )
    value = record.get("paper_abs_url") or record.get("paper_pdf_url")
    if cancellation_token is not None:
        cancellation_token.raise_if_cancelled()
    return import_paper(
        cfg,
        value,
        force=True,
        run_ai=True,
        provider=provider,
        analysis_profile=analysis_profile,
        analysis_model=analysis_model,
        metadata_override=metadata,
        reuse_local_assets=True,
        captured_web_analysis=captured_web_analysis,
        topic=str(retry_context.get("topic_hint") or ""),
        import_method=str(
            retry_context.get("import_method") or record.get("system_import_method") or "manual"
        ),
    )
