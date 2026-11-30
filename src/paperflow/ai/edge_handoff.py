"""Stage one paper for the attached Edge session and validate its return."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from paperflow.models import Analysis, PaperMetadata
from paperflow.paths.service import vault_paper_record_path
from paperflow.pdf_resolver import ResolvedPdf, resolve_current_pdf
from paperflow.text_quality import validate_text_quality
from paperflow.utils import atomic_json, atomic_write, sha256_bytes, sha256_file
from paperflow.workspace import StrictModel
from paperflow.zotero.store import runtime_root

from .chatgpt_web_adapter import PROMPT_VERSION, _extract_json
from .paths import prompt_path, schema_path
from .schema_validation import validate_analysis


class EdgeJob(StrictModel):
    paper_uid: str
    version: int
    pdf_sha256: str
    prompt_sha256: str
    schema_sha256: str
    prompt_version: str


class EdgeReply(StrictModel):
    job_id: str
    conversation_url: str
    model: str
    response: str


@dataclass(frozen=True)
class CapturedWebAnalysis:
    analysis: Analysis
    model: str
    pdf: ResolvedPdf


def _job_directory(root: Path, job_id: str) -> Path:
    if re.fullmatch(r"[a-f0-9]{32}", job_id) is None:
        raise ValueError("Invalid Edge analysis job ID")
    directory = runtime_root(root) / "staging" / "edge-analysis" / job_id
    if not directory.resolve().is_relative_to(root.resolve()):
        raise ValueError("Edge analysis staging is outside the Vault")
    return directory


def _paper(root: Path, paper_uid: str) -> tuple[PaperMetadata, ResolvedPdf]:
    record = json.loads(vault_paper_record_path(root, paper_uid).read_text(encoding="utf-8"))
    metadata = PaperMetadata.model_validate(
        {key: record[key] for key in PaperMetadata.model_fields if key in record}
    )
    pdf = resolve_current_pdf(root, metadata.paper_uid, record)
    if pdf.version != metadata.paper_arxiv_version:
        raise ValueError("Current PDF version does not match the paper record")
    return metadata, pdf


def prepare_edge_analysis(root: Path, paper_uid: str) -> dict[str, Any]:
    metadata, pdf = _paper(root, paper_uid)
    schema = schema_path(root).read_bytes()
    prompt = (
        prompt_path(root).read_text(encoding="utf-8")
        + "\n\nAnalyze the attached PDF. METADATA:\n"
        + metadata.model_dump_json(indent=2)
        + "\nReturn one schema-valid JSON object. JSON SCHEMA:\n"
        + schema.decode("utf-8")
    )
    prompt_bytes = prompt.encode("utf-8")
    job_id = uuid4().hex
    directory = _job_directory(root, job_id)
    directory.mkdir(parents=True)
    staged_pdf = directory / "paper.pdf"
    staged_prompt = directory / "prompt.txt"
    try:
        shutil.copyfile(pdf.path, staged_pdf)
        if sha256_file(staged_pdf) != pdf.sha256:
            raise ValueError("PDF changed while it was staged")
        atomic_write(staged_prompt, prompt_bytes)
        job = EdgeJob(
            paper_uid=metadata.paper_uid,
            version=pdf.version,
            pdf_sha256=pdf.sha256,
            prompt_sha256=sha256_bytes(prompt_bytes),
            schema_sha256=sha256_bytes(schema),
            prompt_version=PROMPT_VERSION,
        )
        atomic_json(directory / "job.json", job.model_dump())
    except Exception:
        staged_pdf.unlink(missing_ok=True)
        staged_prompt.unlink(missing_ok=True)
        directory.rmdir()
        raise
    return {
        "status": "awaiting-browser",
        "paper_uid": metadata.paper_uid,
        "job_id": job_id,
        "pdf_path": str(staged_pdf),
        "pdf_sha256": pdf.sha256,
        "prompt_path": str(staged_prompt),
    }


def load_edge_reply(
    root: Path, paper_uid: str, result_path: Path
) -> tuple[CapturedWebAnalysis, EdgeReply, Path]:
    reply = EdgeReply.model_validate_json(result_path.read_bytes())
    directory = _job_directory(root, reply.job_id)
    job = EdgeJob.model_validate_json((directory / "job.json").read_bytes())
    metadata, pdf = _paper(root, paper_uid)
    if (job.paper_uid, job.version, job.pdf_sha256) != (
        metadata.paper_uid,
        pdf.version,
        pdf.sha256,
    ) or sha256_file(directory / "paper.pdf") != job.pdf_sha256:
        raise ValueError("Staged PDF no longer matches the selected paper and version")
    schema = schema_path(root)
    if (
        job.prompt_version != PROMPT_VERSION
        or sha256_file(directory / "prompt.txt") != job.prompt_sha256
        or sha256_file(schema) != job.schema_sha256
    ):
        raise ValueError("Edge prompt or schema changed since preparation")
    model = reply.model.strip()
    if (
        not 1 <= len(model) <= 200
        or not model.isprintable()
        or model.casefold() in {"unknown", "未知", "latest", "最新", "auto"}
    ):
        raise ValueError("The Edge reply needs an observed model name")
    if re.fullmatch(r"https://chatgpt\.com/c/[a-zA-Z0-9-]+/?", reply.conversation_url) is None:
        raise ValueError("The Edge reply needs its ChatGPT conversation URL")
    value = _extract_json(reply.response)
    validate_text_quality(value, label="chatgpt-web-analysis")
    analysis = validate_analysis(value, schema)
    if analysis.ai_analysis_status != "complete":
        raise ValueError("The Edge reply is not a completed analysis")
    return CapturedWebAnalysis(analysis, model, pdf), reply, directory
