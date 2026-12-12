"""Portable producer/consumer protocol for completed browser analyses."""

from __future__ import annotations

import json
import re
from datetime import timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from jsonschema import Draft202012Validator, ValidationError

from paperflow.clock import parse_aware_datetime
from paperflow.text_quality import validate_text_quality
from paperflow.pdf_resolver import ResolvedPdf
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json, atomic_write, sha256_bytes
from paperflow.zotero.store import runtime_root

from .chatgpt_web_adapter import PROMPT_VERSION
from .paths import protocol_resource, schema_path
from .schema_validation import validate_analysis
from .web_inputs import CapturedWebAnalysis, copy_selected_pdf, observed_model, selected_paper

PROTOCOL = "paperflow.web-analysis.v1"
WEB_PROVIDERS = ("chatgpt-web", "gemini-web", "deepseek-web")
MAX_RESULT_BYTES = 4 * 1024 * 1024


def _schema() -> dict[str, Any]:
    schema = json.loads(
        protocol_resource("schemas/web-analysis-exchange-v1.schema.json").read_bytes()
    )
    # Resolve the one relative reference locally so the same schema is usable offline
    # and can be supplied as a self-contained prompt to all three sites.
    schema["properties"]["analysis"]["allOf"][0] = json.loads(
        protocol_resource("schemas/paper-analysis.schema.json").read_bytes()
    )
    return schema


def _handoff_path(root: Path) -> Path:
    return resolve_under(root, ".paperflow", "runtime", "gpt-pro-handoff.json")


def handoff_mismatch(root: Path, packet: dict) -> dict | None:
    path = _handoff_path(root)
    if not path.is_file():
        return None
    try:
        expected = json.loads(path.read_bytes())
    except (FileNotFoundError, ValueError):
        return None
    if (
        not isinstance(expected, dict)
        or not isinstance(expected.get("paper_uid"), str)
        or expected.get("provider") not in WEB_PROVIDERS
    ):
        return None
    if all(expected[key] == packet.get(key) for key in ("paper_uid", "provider")):
        return None
    return {
        "status": "handoff-mismatch",
        "expected_paper": expected["paper_uid"],
        "expected_provider": expected["provider"],
        "paper_uid": packet.get("paper_uid"),
        "provider": packet.get("provider"),
    }


def _web_prompt(
    root: Path, paper_uid: str, provider: str, *, gpt_pro: bool
) -> tuple[dict[str, Any], ResolvedPdf, str]:
    if provider not in WEB_PROVIDERS:
        raise ValueError(f"Unsupported web analysis provider: {provider}")
    metadata, pdf = selected_paper(root, paper_uid)
    identity = {
        "protocol": PROTOCOL,
        "paper_uid": paper_uid,
        "source_version": pdf.version,
        "pdf_sha256": pdf.sha256,
        "prompt_version": PROMPT_VERSION,
        "provider": provider,
    }
    if gpt_pro:
        identity["producer"] = "gpt-pro"
    prompt = "\n\n".join(
        [
            protocol_resource("prompts/readpaper-web-exchange-v6.md").read_text(encoding="utf-8"),
            "Fixed envelope fields:\n" + json.dumps(identity, ensure_ascii=False, indent=2),
            "Paper metadata:\n" + metadata.model_dump_json(indent=2),
            "Instructions for the analysis field only (no fences inside the object):\n"
            + protocol_resource("prompts/paper-analysis-v3.md").read_text(encoding="utf-8"),
            "For delivery, wrap analysis in the full envelope. "
            + (
                "Send the envelope in one fenced `json` code block."
                if gpt_pro
                else "Return the envelope as JSON."
            ),
            "Follow-up schema (later turns only):\n"
            + protocol_resource("schemas/web-discussion-v1.schema.json").read_text(
                encoding="utf-8"
            ),
            "Initial response only. Full result schema:\n"
            + json.dumps(_schema(), ensure_ascii=False, indent=2),
        ]
    )
    return identity, pdf, prompt


def prepare_zotero_prompt(root: Path, paper_uid: str, provider: str, pdf_sha256: str) -> dict:
    """Prepare the protocol for the PDF already open in Zotero."""
    identity, pdf, prompt = _web_prompt(root, paper_uid, provider, gpt_pro=True)
    if pdf.sha256 != pdf_sha256:
        raise ValueError("Zotero PDF 与 Vault 当前版本不一致。")
    atomic_json(_handoff_path(root), identity)
    return {**identity, "prompt": prompt}


def prepare_web_exchange(
    root: Path, paper_uid: str, provider: str, *, allow_pdf_upload: bool, gpt_pro: bool = False
) -> dict[str, Any]:
    if not allow_pdf_upload:
        raise PermissionError("PDF upload requires explicit --allow-pdf-upload consent")
    identity, pdf, prompt = _web_prompt(root, paper_uid, provider, gpt_pro=gpt_pro)
    directory = runtime_root(root) / "staging" / "web-exchange" / uuid4().hex
    if not directory.resolve().is_relative_to(root.resolve()):
        raise ValueError("Web analysis staging is outside the Vault")
    directory.mkdir(parents=True)
    staged_pdf, staged_prompt = directory / "paper.pdf", directory / "prompt.txt"
    try:
        copy_selected_pdf(pdf, staged_pdf)
        atomic_write(staged_prompt, prompt)
        if gpt_pro:
            atomic_json(_handoff_path(root), identity)
    except Exception:
        staged_pdf.unlink(missing_ok=True)
        staged_prompt.unlink(missing_ok=True)
        directory.rmdir()
        raise
    return {
        **identity,
        "status": "awaiting-web-result",
        "pdf_path": str(staged_pdf),
        "prompt_path": str(staged_prompt),
    }


def read_web_packet(result_path: Path) -> dict[str, Any]:
    with result_path.open("rb") as stream:
        raw = stream.read(MAX_RESULT_BYTES + 1)
    return parse_web_packet(raw)


def parse_web_packet(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_RESULT_BYTES:
        raise ValueError("Web analysis result exceeds 4 MiB")
    content = raw.decode("utf-8-sig").strip()
    if content.startswith("{"):
        packet = json.loads(content)
    else:
        blocks = re.findall(
            r"^```(?:json)?[^\S\r\n]*\r?\n(.*?)\r?\n```[^\S\r\n]*$",
            content,
            re.MULTILINE | re.IGNORECASE | re.DOTALL,
        )
        packets = []
        for block in blocks:
            try:
                candidate = json.loads(block)
            except ValueError:
                if "paperflow.discussion.v1" in block or PROTOCOL in block:
                    raise ValueError(
                        "Incomplete PaperFlow reply. Copy one complete reply."
                    ) from None
                continue
            if isinstance(candidate, dict) and candidate.get("protocol") in (
                PROTOCOL,
                "paperflow.discussion.v1",
            ):
                packets.append(candidate)
        if len(packets) != 1:
            raise ValueError(
                "请复制一份完整的 GPT Pro 回复（JSON）。 Copy exactly one complete PaperFlow reply."
            )
        packet = packets[0]
    if not isinstance(packet, dict):
        raise ValueError("Expected a JSON object")
    return packet


def load_web_result(
    root: Path, paper_uid: str | None, result_path: Path | dict[str, Any]
) -> tuple[str, CapturedWebAnalysis]:
    packet = read_web_packet(result_path) if isinstance(result_path, Path) else result_path
    validator = Draft202012Validator(_schema(), format_checker=Draft202012Validator.FORMAT_CHECKER)
    error = next(validator.iter_errors(packet), None)
    if error is not None:
        location = ".".join(str(part) for part in error.absolute_path) or "envelope"
        raise ValueError(f"Invalid web analysis result at {location}: failed {error.validator}")
    validate_text_quality(packet, label="web analysis result")
    try:
        analysis = validate_analysis(packet["analysis"], schema_path(root))
    except ValidationError as exc:
        location = ".".join(str(part) for part in exc.absolute_path) or "analysis"
        raise ValueError(f"Local Workspace analysis schema rejected {location}") from exc
    model = observed_model(packet["model"])
    analyzed_at = parse_aware_datetime(packet["analyzed_at"], field="analyzed_at")
    if paper_uid is not None and packet["paper_uid"] != paper_uid:
        raise ValueError("Web result UID does not match the selected paper")
    metadata, pdf = selected_paper(root, packet["paper_uid"])
    if (packet["paper_uid"], packet["source_version"], packet["pdf_sha256"]) != (
        metadata.paper_uid,
        pdf.version,
        pdf.sha256,
    ):
        raise ValueError("Web result UID, version or PDF SHA-256 does not match the selected paper")
    digest = sha256_bytes(
        json.dumps(
            packet, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    )
    return packet["provider"], CapturedWebAnalysis(
        analysis=analysis,
        model=model,
        pdf=pdf,
        publisher=packet["producer"],
        analyzed_at=analyzed_at.astimezone(timezone.utc).isoformat(),
        result_sha256=digest,
    )
