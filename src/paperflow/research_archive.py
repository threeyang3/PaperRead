"""Local, non-generative reading pages for version-bound ReadPaper snapshots."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
import json
import re
from typing import Any
from uuid import uuid4

from paperflow.locking import pipeline_lock
from paperflow.obsidian.artifacts import (
    USER_RE,
    ambiguous_user_notes,
    artifact_path,
    has_external_user_note,
)
from paperflow.obsidian.frontmatter import dump_frontmatter, read_note
from paperflow.obsidian.view_model import reading_view
from paperflow.paths.service import vault_paper_record_path
from paperflow.reading import load_reading
from paperflow.security.paths import resolve_under
from paperflow.sync_safety import ExpectedFile
from paperflow.utils import atomic_write, now_beijing, sha256_bytes, sha256_file
from paperflow.workspace import load_workspace_settings

_ARCHIVE = "<!-- paperflow-research-archive-v1 -->"
_HISTORY = re.compile(
    r"^历史分析由 ([\w .+/-]{1,100}) 生成于 (\d{4}-\d\d-\d\d)(?:T[0-9:+.-]+Z?)?",
    re.M,
)
_LABELS = {
    "explainer.zh-CN.md": ("精读原稿", "Reading notes"),
    "dialogue.md": ("历史讨论", "Discussion"),
    "paperflow-analysis.md": ("公开分析", "Public analysis"),
}


def source_details(notes: list[Path], *, english: bool = False) -> tuple[str, str]:
    """Only copy constrained provenance. Never execute or quote arbitrary note markup."""
    for note in notes:
        if note.name == "explainer.zh-CN.md" and note.is_file():
            with note.open("rb") as stream:
                match = _HISTORY.search(stream.read(2048).decode("utf-8-sig", errors="replace"))
            if match:
                return (
                    "ReadPaper historical analysis" if english else "ReadPaper 历史分析",
                    f"{match[1]} · {match[2]}",
                )
    return ("ReadPaper archive" if english else "ReadPaper 阅读资料", "")


def historical_sections(notes: list[Path]) -> list[str]:
    """Present the six known Feed chapters as inert text, separate from local AI Raw."""
    headers = ["研究问题", "主要贡献", "方法", "实验", "结果", "局限性"]
    for note in notes:
        if note.name != "explainer.zh-CN.md" or not note.is_file() or note.stat().st_size > 192_000:
            continue
        text = note.read_text(encoding="utf-8-sig").split("<!-- paperflow-", 1)[0]
        if not _HISTORY.search(text[:2048]):
            continue
        parts = re.split(r"^## ([^\n]+)$", text, flags=re.M)
        if parts[1::2] != headers or any(not body.strip() for body in parts[2::2]):
            continue
        projected = []
        for name, raw in zip(headers, parts[2::2], strict=True):
            projected.append(f"### {name}")
            # Do not transclude untrusted source Markdown, executable code or remote images.
            paragraphs = []
            for paragraph in raw.strip().splitlines():
                if paragraph.strip():
                    safe = _safe_text(paragraph).replace("![", "!&#91;")
                    paragraphs.append("> " + safe)
            projected.append("\n".join(paragraphs))
        return projected
    return []


def public_pdf(record: dict) -> str:
    """Portable fallback only for a canonical arXiv identity and exact PDF version."""
    match = re.fullmatch(
        r"arxiv:([0-9]{4}\.[0-9]{4,5}|[a-z.-]+/[0-9]{7})", str(record.get("paper_uid", ""))
    )
    version = str(record.get("paper_arxiv_version") or "")
    if match and re.fullmatch("[1-9][0-9]{0,4}", version):
        return f"https://arxiv.org/pdf/{match[1]}v{version}"
    return ""


def _wiki(relative: str) -> str:
    if not relative or re.search(r"[\[\]|#\r\n<>]", relative):
        raise ValueError("Invalid archive link")
    return relative


def _safe_text(value: object) -> str:
    from paperflow.mcp_analysis import _public_text

    return _public_text(" ".join(str(value).split()).replace("](", "] ("))


def _figures(root: Path, record: dict, *, english: bool, cover: bool = False) -> list[str]:
    view = reading_view(root, record, {})
    if not view["cover"]:
        return []
    images = (
        [view["cover"]]
        if cover
        else [
            *(image for chapter in view["chapters"] for image in chapter["figures"]),
            *view["more_figures"],
        ]
    )
    lines = []
    for asset in images:
        target = _wiki(asset["path"])
        page = asset["page"]
        label = f"PDF p. {page}" if english else f"PDF 第 {page} 页"
        if view["pdf"]:
            label = f"[[{_wiki(view['pdf'])}#page={page}|{label}]]"
        lines.extend(
            (
                f"![[{target}|{800 if cover else 950}]]",
                f"> Figure {_safe_text(asset['figure_number'])} · {label} · {_safe_text(asset['caption'])}",
            )
        )
    return lines


def material_body(root: Path, record: dict, notes: list[Path], *, english: bool = False) -> str:
    """A new reading archive is not a locally scored or generated AI analysis."""
    label, provenance = source_details(notes, english=english)
    title = _safe_text(
        record.get("paper_title_display") or record.get("paper_title") or record["paper_uid"]
    )
    hub = _wiki(record["note_path"].removesuffix(".md"))
    pdf = _wiki(record["paper_pdf_path"])
    nav = [
        f"[[{hub}|{'Paper Hub' if english else '论文主页'}]]",
        f"[[{pdf}|{'PDF' if english else '本机 PDF'}]]",
    ]
    if url := public_pdf(record):
        nav.append(f"[arXiv v{record['paper_arxiv_version']}]({url})")
    message = (
        "Archived sources are available. No local structured analysis yet."
        if english
        else "已归档原有阅读资料，尚未生成本地结构化精读。"
    )
    lines = [
        f"# {title}",
        _ARCHIVE,
        " · ".join(nav),
        f"> {message}",
        f"## {label}",
        provenance,
    ]
    for note in notes:
        target = _wiki(note.relative_to(root).with_suffix("").as_posix())
        name = _LABELS.get(note.name, ("补充材料", "Supplement"))[int(english)]
        lines.append(f"[[{target}|{name}]]")
    lines.extend(historical_sections(notes))
    figures = _figures(root, record, english=english)
    if figures:
        lines.extend(["## Original figures" if english else "## 论文原图", *figures])
    return "\n\n".join(line for line in lines if line) + "\n"


def archive_hub(
    root: Path,
    record: dict,
    notes: list[Path],
    body: str,
    analysis_path: Path,
    *,
    english: bool = False,
) -> str:
    """Update stock placeholders only. Keep the user's entire note region byte-for-byte."""
    label, _ = source_details(notes, english=english)
    target = _wiki(analysis_path.relative_to(root).with_suffix("").as_posix())
    stop = body.find("<!-- USER_NOTES_START -->")
    lead, tail = (body[:stop], body[stop:]) if stop >= 0 else (body, "")
    if record.get("ai_analysis_status") in ("pending", "skipped", "", None):
        status = label if english else f"已收录 {label}"
        title = "Research archive" if english else "研究档案"
        lead = lead.replace("> [!abstract] 未分析\n", f"> [!abstract] {status}\n", 1)
        lead = lead.replace(
            "> [!abstract] 一句话概述\n> 尚未执行 AI 分析。\n",
            f"> [!abstract] {title}\n> {status}\n",
            1,
        )
        lead = lead.replace("> 尚未执行 AI 分析。\n", f"> {status}\n", 1)
        lead = lead.replace("## 阅读建议\n\n待分析\n", "", 1)
    extra = []
    if f"[[{target}|" not in body and f"[[{target}]]" not in body:
        extra.append(f"[[{target}|{'Open research archive' if english else '打开研究档案'}]]")
    if not any(
        f"![[{a['path']}" in lead
        for a in (record.get("extraction") or {}).get("visual_assets", [])
        if isinstance(a, dict) and a.get("path")
    ):
        extra.extend(_figures(root, record, english=english, cover=True))
    if extra:
        lead += "\n\n" + "\n\n".join(extra) + "\n\n"
    return lead + tail


def _checked_path(root: Path, relative: str, suffix: str) -> Path:
    path = resolve_under(root, *Path(relative).parts)
    if path != root / relative or path.suffix.lower() != suffix or path.is_symlink():
        raise ValueError("unsafe-path")
    return path


def _plan(root: Path, settings: Any, record: dict) -> dict[Path, tuple[ExpectedFile, bytes]]:
    from paperflow.mcp_analysis import mcp_markdown
    from paperflow.obsidian.artifacts import analysis_projection

    if not record.get("paper_pdf_path"):
        return {}
    uid = record["paper_uid"]
    pdf = _checked_path(root, record["paper_pdf_path"], ".pdf")
    manifest = pdf.with_suffix(".reading") / "archive.json"
    if not manifest.is_file():
        return {}
    notes, turns = load_reading(root, record)
    if not notes:
        raise ValueError("stale-or-empty-reading-snapshot")
    if not pdf.is_file() or sha256_file(pdf) != record["system_content_hash"]:
        raise ValueError("pdf-mismatch")
    if any(not path.is_file() or path.suffix != ".md" for path in notes):
        raise ValueError("missing-reading-source")
    hub = _checked_path(root, record["note_path"], ".md")
    ai = artifact_path(root, settings, record, "ai_analysis_note")
    if (
        hub == ai
        or not hub.is_relative_to(root / settings.paths.note.root)
        or not ai.is_relative_to(root / settings.paths.ai_analysis_note.root)
        or not ai.is_relative_to(root)
        or not hub.is_file()
    ):
        raise ValueError("invalid-destination")
    old_hub, old_ai = ExpectedFile.capture(hub), ExpectedFile.capture(ai)
    fields, body = read_note(hub)
    if (
        fields.get("type") != "paper"
        or fields.get("paper_uid") != uid
        or fields.get("system_content_hash") != record["system_content_hash"]
        or ambiguous_user_notes(body)
        or (not USER_RE.search(body) and not has_external_user_note(root, record, body))
    ):
        raise ValueError("unverified-hub")
    # Preserve an existing structured, discussion or MCP document exactly. Its
    # own renderer owns updates and its protected sections. Do not downgrade it.
    previous = ""
    existing: dict[str, Any] = {}
    if ai.exists():
        existing, previous = read_note(ai)
        if (
            existing.get("paper_uid") != uid
            or existing.get("type") != "paper-ai-analysis"
            or existing.get("system_generated") is not True
            or existing.get("analysis_content_hash") != sha256_bytes(previous.encode())
        ):
            raise ValueError("unverified-or-edited-analysis")
    changes: dict[Path, tuple[ExpectedFile, bytes]] = {}
    english = settings.language == "en"
    mcp = mcp_markdown(notes)
    if not previous or (_ARCHIVE in previous and "<!-- paperflow-readpaper-start " not in previous):
        if mcp or turns or record.get("ai_analysis_status") == "complete":
            raise ValueError("requires-full-analysis-render")
        new_fields, generated = analysis_projection(
            {
                **record,
                "ai_analysis_status": "pending",
                "ai_summary_short": "",
                "ai_recommendation": "",
            },
            material_body(root, record, notes, english=english),
            locale="en" if english else "zh-CN",
        )
        if generated != previous:
            text = dump_frontmatter({**existing, **new_fields}) + "\n" + generated
            changes[ai] = old_ai, text.encode()
    proposed = archive_hub(root, record, notes, body, ai, english=english)
    if proposed != body:
        # No YAML round-trip. Keep comments, unknown fields and original line endings.
        original = hub.read_bytes()
        crlf = b"\r\n" in original
        if crlf and b"\n" in original.replace(b"\r\n", b""):
            raise ValueError("mixed-newlines")
        old_bytes = body.replace("\n", "\r\n" if crlf else "\n").encode()
        if not old_bytes or not original.endswith(old_bytes):
            raise ValueError("unexpected-hub-body")
        updated = proposed.replace("\n", "\r\n" if crlf else "\n").encode()
        changes[hub] = old_hub, original[: -len(old_bytes)] + updated
    return changes


def repair_research_archive(
    vault: Path, paper_uid: str | None = None, *, apply: bool = False
) -> dict[str, Any]:
    """Repair local reading projections only. Never fetch, publish or invoke an AI."""
    root = vault.expanduser().resolve()
    _, settings = load_workspace_settings(root)
    records = resolve_under(root, ".paperflow", "data", "papers")
    name = f"research-{now_beijing():%Y%m%d-%H%M%S}-{uuid4().hex[:8]}"
    backup = resolve_under(root, ".paperflow", "backups", name)
    items: list[dict[str, str]] = []
    conflicts: list[dict[str, str]] = []
    paths = (
        [vault_paper_record_path(root, paper_uid)] if paper_uid else sorted(records.glob("*.json"))
    )
    with pipeline_lock(root) if apply else nullcontext():
        for path in paths:
            uid = paper_uid or ""
            try:
                if not path.is_file() or path.is_symlink() or path.resolve().parent != records:
                    raise ValueError("missing-or-unsafe-record")
                record = json.loads(path.read_bytes())
                uid = record["paper_uid"]
                if not isinstance(uid, str) or (paper_uid and uid != paper_uid):
                    raise ValueError("paper-identity-mismatch")
                changes = _plan(root, settings, record)
                if changes and apply:
                    for dest, (expected, _) in changes.items():
                        expected.assert_unchanged()
                        if dest.is_file():
                            copy = resolve_under(backup, *dest.relative_to(root).parts)
                            atomic_write(copy, dest.read_bytes(), overwrite=False)
                    for dest, (expected, content) in changes.items():
                        expected.assert_unchanged()
                        atomic_write(dest, content, overwrite=bool(expected.sha256))
                result = "changed" if changes else "unchanged"
                items.append({"paper_uid": uid, "status": result})
            except (OSError, KeyError, ValueError, RuntimeError, TypeError, AttributeError) as exc:
                # Avoid exposing paths, archive contents or the user's note text.
                reason = str(exc) if isinstance(exc, ValueError) else ""
                if not re.fullmatch("[a-z-]{3,60}", reason):
                    reason = "source-or-projection-conflict"
                conflicts.append({"paper_uid": str(uid), "reason": reason})
    return {
        "dry_run": not apply,
        "ok": not conflicts,
        "checked": len(items) + len(conflicts),
        "changed": sum(item["status"] == "changed" for item in items),
        "unchanged": sum(item["status"] == "unchanged" for item in items),
        "items": items,
        "conflicts": conflicts,
        "backup": backup.relative_to(root).as_posix() if backup.is_dir() else "",
    }
