from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from paperflow.config import Config
from paperflow.data.compose import compose_record
from paperflow.obsidian.note_renderer import render_paper
from paperflow.paths.service import vault_paper_record_path


def render_uid(cfg: Config, uid: str, cancellation_token: Any | None = None):
    if cancellation_token is not None:
        cancellation_token.raise_if_cancelled()
    path = vault_paper_record_path(cfg.root, uid)
    record = json.loads(path.read_text(encoding="utf-8"))
    return render_record(cfg, record, cancellation_token)


def render_record(cfg: Config, record: dict[str, Any], cancellation_token: Any | None = None) -> Path:
    # A Zotero snapshot can arrive before analysis. Only that projection needs
    # placeholder values; legacy Vaults can use different template fallbacks.
    if record.get("system_import_method") == "zotero" and not record.get("ai_analysis_status"):
        from paperflow.obsidian.view_model import section_bodies
        from paperflow.pipeline.import_paper import pending_analysis

        if not all(section_bodies(record).values()):
            record = {
                **pending_analysis(),
                "version_change_note": "",
                "ai_analysis_provider": "",
                "ai_analysis_model": "",
                "ai_analysis_prompt_version": "",
                "ai_analyzed_at": None,
                **record,
            }
    record = compose_record(
        cfg.root,
        {"paper_uid": record["paper_uid"], "metadata": record},
        overlay=record,
    )
    note = cfg.root / record["note_path"]
    if cancellation_token is not None:
        cancellation_token.raise_if_cancelled()
    return render_paper(cfg.root, record, note, record.get("system_import_method", "manual"), cfg.ui_locale.locale)
