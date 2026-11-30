"""Inputs shared by attached-browser and portable web-analysis handoffs."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from paperflow.models import Analysis, PaperMetadata
from paperflow.paths.service import vault_paper_record_path
from paperflow.pdf_resolver import ResolvedPdf, resolve_current_pdf
from paperflow.utils import sha256_file


@dataclass(frozen=True)
class CapturedWebAnalysis:
    analysis: Analysis
    model: str
    pdf: ResolvedPdf
    publisher: str = ""
    analyzed_at: str = ""
    result_sha256: str = ""


def selected_paper(root: Path, paper_uid: str) -> tuple[PaperMetadata, ResolvedPdf]:
    record = json.loads(vault_paper_record_path(root, paper_uid).read_text(encoding="utf-8"))
    metadata = PaperMetadata.model_validate(
        {key: record[key] for key in PaperMetadata.model_fields if key in record}
    )
    if metadata.paper_uid != paper_uid:
        raise ValueError("Selected paper UID does not match its record")
    pdf = resolve_current_pdf(root, metadata.paper_uid, record)
    if pdf.version != metadata.paper_arxiv_version:
        raise ValueError("Current PDF version does not match the paper record")
    return metadata, pdf


def copy_selected_pdf(pdf: ResolvedPdf, destination: Path) -> None:
    shutil.copyfile(pdf.path, destination)
    if sha256_file(destination) != pdf.sha256:
        raise ValueError("PDF changed while it was staged")


def observed_model(value: str) -> str:
    model = value.strip()
    if (
        not 1 <= len(model) <= 200
        or not model.isprintable()
        or model.casefold() in {"unknown", "未知", "latest", "最新", "auto", "自动"}
    ):
        raise ValueError("The web analysis needs an observed model name")
    return model
