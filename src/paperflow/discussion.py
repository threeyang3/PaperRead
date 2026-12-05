"""Import a single follow-up from an identified web conversation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from paperflow.ai.paths import protocol_resource
from paperflow.ai.web_inputs import observed_model, selected_paper
from paperflow.clock import parse_aware_datetime
from paperflow.config import Config
from paperflow.locking import pipeline_lock
from paperflow.paths.service import vault_paper_record_path
from paperflow.pdf_resolver import resolve_pdf_version
from paperflow.pipeline.render import render_uid
from paperflow.reading import discussion_answer, discussion_body, reading_folder
from paperflow.security.paths import resolve_under
from paperflow.text_quality import validate_text_quality
from paperflow.utils import BEIJING_TZ, atomic_json, atomic_write, sha256_bytes

SECTION_LABELS = {
    "problem": "研究问题",
    "contributions": "主要贡献",
    "method": "方法",
    "experiments": "实验设计",
    "results": "结果",
    "limitations": "局限",
}


def import_discussion(cfg: Config, packet: dict[str, Any], repository: Path | None = None) -> dict:
    with pipeline_lock(cfg.root):
        return _import_locked(cfg, packet, repository)


def _queue_folder(cfg: Config, repository: Path) -> Path:
    checkout_id = sha256_bytes(str(repository.expanduser().resolve()).encode())
    return resolve_under(cfg.root, ".paperflow", "state", "readpaper-writebacks", checkout_id)


def _packet_id(packet: dict) -> str:
    return sha256_bytes(
        json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    )


def retry_writebacks(cfg: Config, repository: Path) -> dict:
    completed = 0
    pending = []
    with pipeline_lock(cfg.root):
        folder = _queue_folder(cfg, repository)
        for path in sorted(folder.glob("*.json"), key=lambda entry: (entry.lstat().st_mtime_ns, entry.name)):
            failure = {"id": path.stem}
            try:
                packet = json.loads(resolve_under(folder, path.name).read_bytes())
                if not isinstance(packet, dict) or path.stem != _packet_id(packet):
                    raise ValueError("Queued discussion identity differs from its filename")
                failure.update(paper_uid=packet.get("paper_uid"), provider=packet.get("provider"))
                result = _import_locked(cfg, packet, repository, retry=True)
                if "readpaper_error" in result:
                    pending.append({**failure, "error": result["readpaper_error"]})
                else:
                    completed += 1
            except (OSError, ValueError, RuntimeError) as exc:
                pending.append({**failure, "error": str(exc)})
    return {"completed": completed, "pending": pending}


def _validated_turn(packet: dict) -> dict:
    schema = json.loads(protocol_resource("schemas/web-discussion-v1.schema.json").read_bytes())
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    error = next(validator.iter_errors(packet), None)
    if error:
        raise ValueError(f"Invalid discussion at {error.json_path}: failed {error.validator}")
    validate_text_quality(packet, label="discussion")
    observed_model(packet["model"])
    if (
        not packet["question"].strip()
        or not packet["answer"].strip()
        or any(
            token in json.dumps(packet)
            for token in ("USER_NOTES_START", "USER_NOTES_END", "<!-- paperflow-turn:")
        )
    ):
        raise ValueError("Invalid discussion text")
    instant = parse_aware_datetime(packet["discussed_at"]).astimezone(BEIJING_TZ)
    return {**packet, "id": _packet_id(packet), "local_date": instant.date().isoformat()}


def _import_locked(cfg: Config, packet: dict, repository: Path | None, *, retry: bool = False) -> dict:
    turn = _validated_turn(packet)
    digest, uid = turn["id"], turn["paper_uid"]
    _, pdf = selected_paper(cfg.root, uid)
    record = json.loads(vault_paper_record_path(cfg.root, uid).read_bytes())
    if not record.get("note_path") or record.get("system_content_hash") != pdf.sha256:
        raise ValueError("Import the paper in this Vault before archiving a discussion")
    historical = retry and pdf.version > turn["source_version"]
    if historical:
        pdf = resolve_pdf_version(cfg.root, uid, turn["source_version"], record)
    if (pdf.version, pdf.sha256) != (turn["source_version"], turn["pdf_sha256"]):
        raise ValueError("Discussion version or PDF SHA-256 differs from the selected paper")
    folder = reading_folder(cfg.root, pdf.relative_path)
    path = resolve_under(folder, "turns", digest + ".json")
    log = resolve_under(folder, "dialogue.md")
    reused = path.is_file()
    if reused and json.loads(path.read_bytes()) != turn:
        raise ValueError("Stored discussion record differs from this reply")
    marker = f"<!-- paperflow-turn:{digest} -->"
    existing = log.read_text(encoding="utf-8") if log.is_file() else "# 后续讨论\n"
    if historical and (not reused or marker not in existing):
        raise ValueError("旧版 PDF 的本地追问或日志尚未完整保存，请核对该版本的讨论记录。")
    if repository is not None:
        repository = repository.expanduser().resolve()
        pending = resolve_under(_queue_folder(cfg, repository), digest + ".json")
        if not pending.is_file():
            atomic_json(pending, packet)
    if not reused:
        atomic_json(path, turn)
    header = f"## {turn['local_date']} · {SECTION_LABELS[turn['section']]}\n\n"
    entry = f"{header}{discussion_body(turn)}\n\n{marker}"
    if marker not in existing:
        atomic_write(log, existing.rstrip() + f"\n\n{entry}\n")
    elif entry not in existing:
        # Upgrade only an exact previous rendering of this identified turn.
        footer = f"\n\n— {turn['local_date']} · {turn['provider']} · {turn['model']}\n\n{marker}"
        for question in (turn["question"].strip(), turn["question"]):
            previous = f"{header}**{question}**\n\n{discussion_answer(turn)}{footer}"
            if previous in existing:
                atomic_write(log, existing.replace(previous, entry, 1))
                break
    if not historical:
        render_uid(cfg, uid)
    result = {
        "paper_uid": uid,
        "discussion_reused": reused,
        "discussion_id": digest,
        "section": turn["section"],
        "note_path": record["note_path"],
        "dialogue_path": log.relative_to(cfg.root).as_posix(),
    }
    if repository is not None:
        from paperflow.readpaper_discussion import export_discussion

        try:
            result["readpaper"] = export_discussion(repository, cfg.root, turn)
            pending.unlink()
        except (OSError, ValueError, RuntimeError) as exc:
            result.update(status="writeback-pending", readpaper_error=str(exc))
    return result
