"""Private, PDF-versioned reading material shared by Obsidian and Zotero."""

from __future__ import annotations

import json
import os
import re
from urllib.parse import quote
from pathlib import Path
from typing import Any

from markdown_it import MarkdownIt

from paperflow.clock import parse_aware_datetime
from paperflow.utils import atomic_json, atomic_write, sha256_bytes
from paperflow.security.paths import resolve_under


def reading_folder(root: Path, pdf_relative: str) -> Path:
    pdf = resolve_under(root, *Path(pdf_relative).parts)
    return resolve_under(root, *pdf.relative_to(root.resolve()).with_suffix(".reading").parts)


def load_reading(root: Path, record: dict[str, Any]) -> tuple[list[Path], list[dict]]:
    if not record.get("paper_pdf_path"):
        return [], []
    directory = reading_folder(root, record["paper_pdf_path"])
    if not directory.exists():
        return [], []
    manifest = resolve_under(directory, "archive.json")
    notes: list[Path] = []
    if manifest.is_file():
        archive = json.loads(manifest.read_bytes())
        if archive["pdf_sha256"] == record.get("system_content_hash"):
            notes = [resolve_under(directory, *Path(name).parts) for name in archive["notes"]]
    turns = []
    for file in sorted(resolve_under(directory, "turns").glob("*.json")):
        packet = json.loads(resolve_under(directory, "turns", file.name).read_bytes())
        if (
            packet["pdf_sha256"] == record.get("system_content_hash")
            and packet["paper_uid"] == record["paper_uid"]
        ):
            turns.append(packet)
    return notes, sorted(turns, key=lambda p: (parse_aware_datetime(p["discussed_at"]), p["id"]))


def _rebase_pdf_links(data: bytes, note: Path, source_pdf: Path, pdf: Path, dest: Path) -> bytes:
    def replace(match: re.Match[str]) -> str:
        if (note.parent / match[1]).resolve() != source_pdf:
            return match[0]
        relative = quote(os.path.relpath(pdf, dest.parent).replace(os.sep, "/"), safe="/.")
        return f"]({relative}{match[2] or ''})"

    # Published journal hashes cover the original Markdown, including PDF references.
    pattern = re.compile(r"\]\(([^()\s#:]+\.pdf)(#[^()\s]*)?\)")
    text = data.decode("utf-8-sig")
    if "<!-- paperflow-mcp-" not in text:
        return pattern.sub(replace, text).encode()
    lines = text.splitlines(keepends=True)
    in_journal = False
    for index, line in enumerate(lines):
        if line.startswith("<!-- paperflow-mcp-"):
            in_journal = True
        elif line.startswith("<!-- /paperflow-mcp-"):
            in_journal = False
        elif not in_journal:
            lines[index] = pattern.sub(replace, line)
    return "".join(lines).encode()


def archive_snapshot(
    root: Path, pdf: Path, digest: str, source_pdf: Path, folder: Path, notes: list[Path]
) -> bool:
    """Keep source-relative image and sibling note links usable inside the Vault."""

    directory = reading_folder(root, pdf.relative_to(root.resolve()).as_posix())
    manifest = resolve_under(directory, "archive.json")
    if not notes and not manifest.exists():
        return False
    documents: dict[str, bytes] = {}
    for note in notes:
        documents[note.relative_to(folder).as_posix()] = note.read_bytes()
    asset_root = resolve_under(folder, "assets")
    if documents and asset_root.is_dir():
        for asset in sorted(asset_root.rglob("*")):
            if (
                asset.suffix.lower() in {".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp"}
                and asset.is_file()
            ):
                name = asset.relative_to(folder)
                documents[name.as_posix()] = resolve_under(folder, *name.parts).read_bytes()
    identity = [(name, sha256_bytes(data)) for name, data in sorted(documents.items())]
    snapshot = "archive-" + sha256_bytes(json.dumps(identity).encode())[:16]
    paths = []
    for name, data in documents.items():
        dest = resolve_under(directory, snapshot, *Path(name).parts)
        if dest.suffix == ".md":
            # Rebase the archive's relative PDF link onto the verified Vault PDF.
            data = _rebase_pdf_links(data, folder / name, source_pdf, pdf, dest)
            paths.append(dest.relative_to(directory).as_posix())
        if dest.exists() and dest.read_bytes() != data:
            raise ValueError(f"Archived reading copy has local edits: {dest.name}")
        if not dest.exists():
            atomic_write(dest, data)
    state = {"pdf_sha256": digest, "notes": paths}
    if manifest.is_file() and json.loads(manifest.read_bytes()) == state:
        return False
    atomic_json(manifest, state)
    return True


def discussion_answer(turn: dict) -> str:
    if turn.get("answer_note"):
        return f"{turn['answer']}\n\n**补充说明**\n\n{turn['answer_note']}"
    return turn["answer"]


def nested_discussion_answer(turn: dict) -> str:
    """Fit a reply beneath its chapter without changing the archived source."""
    answer = discussion_answer(turn)
    headings = [
        token for token in MarkdownIt().parse(answer)
        if token.type == "heading_open" and token.level == 0
    ]
    shift = 3 - min((int(token.tag[1:]) for token in headings), default=3)
    if shift <= 0:
        return answer
    lines = answer.splitlines(keepends=True)
    for token in reversed(headings):
        start, end = token.map
        prefix = "#" * min(6, int(token.tag[1:]) + shift)
        if token.markup.startswith("#"):
            lines[start] = re.sub(r"^( {0,3})#+", r"\g<1>" + prefix, lines[start], count=1)
        else:
            # Setext headings use the last line as the underline.
            title = " ".join(line.strip() for line in lines[start:end - 1])
            newline = lines[end - 1][len(lines[end - 1].rstrip("\r\n")):]
            lines[start:end] = [f"{prefix} {title}{newline}"]
    return "".join(lines)


def discussion_body(turn: dict) -> str:
    return f"**{turn['question'].strip()}**\n\n{nested_discussion_answer(turn)}\n\n— {turn['local_date']} · {turn['provider']} · {turn['model']}"


def reading_links(
    root: Path, record: dict, *, english: bool = False
) -> tuple[str, str, dict[str, list[str]]]:
    notes, turns = load_reading(root, record)
    if not notes and not turns:
        return "", "", {}
    links, archive = [], []
    for path in notes:
        target = path.relative_to(root.resolve()).with_suffix("").as_posix()
        label = {"explainer.zh-CN": "ReadPaper 精读", "dialogue": "ReadPaper 历史讨论"}.get(
            path.stem, path.stem
        )
        link = f"[[{target}|{label}]]"
        links.append(link)
        # MCP entries are rendered inline on the AI page. Do not transclude them again.
        embed = (
            path.stem == "explainer.zh-CN"
            and path.is_file()
            and path.stat().st_size <= 2_000_000
            and b"<!-- paperflow-mcp-" not in path.read_bytes()
        )
        archive.append("!" + link if embed else link)
    grouped: dict[str, list[str]] = {}
    if turns:
        directory = reading_folder(root, record["paper_pdf_path"])
        log = (directory / "dialogue").relative_to(root.resolve()).as_posix()
        links.append(
            f"[[{log}|{'Follow-up discussion' if english else '后续讨论'} · {len(turns)}]]"
        )
        archive.append(links[-1])
        for turn in turns:
            grouped.setdefault(turn["section"], []).append(discussion_body(turn))
    return " · ".join(links), "\n\n".join(archive), grouped
