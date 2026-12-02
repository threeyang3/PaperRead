from __future__ import annotations
import json
from typing import Any
from paperflow.config import Config
from paperflow.obsidian.note_renderer import render_paper
from paperflow.data.compose import compose_record
from paperflow.paths.service import vault_paper_record_path


def render_uid(cfg: Config, uid: str, cancellation_token: Any | None = None):
    if cancellation_token is not None:
        cancellation_token.raise_if_cancelled()
    path = vault_paper_record_path(cfg.root, uid)
    record = json.loads(path.read_text(encoding="utf-8"))
    record = compose_record(
        cfg.root,
        {"paper_uid": record["paper_uid"], "metadata": record},
        overlay=record,
    )
    note = cfg.root / record["note_path"]
    if cancellation_token is not None:
        cancellation_token.raise_if_cancelled()
    return render_paper(cfg.root, record, note, record.get("system_import_method", "manual"), cfg.ui_locale.locale)
