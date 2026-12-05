"""Explicitly fold a private reading turn into a local ReadPaper checkout."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

from paperflow.discussion import SECTION_LABELS
from paperflow.locking import FileLock
from paperflow.reading import discussion_body, nested_discussion_answer
from paperflow.readpaper import _catalog_entries, _entry_file, _object, _paper_folder
from paperflow.security.paths import resolve_under
from paperflow.sync_safety import ExpectedFile
from paperflow.utils import atomic_json, atomic_write, sha256_bytes, sha256_file


def _insert(text: str, turn: dict, passage: str) -> str:
    """Prefer a known heading, then an existing thematic section outside code blocks."""
    topic = turn["section"]
    exact = turn.get("archive_heading")
    title = exact or f"追问 · {SECTION_LABELS[topic]}"
    keywords = {
        "problem": ("问题", "动机", "motivation"),
        "contributions": ("贡献", "contribution"),
        "method": ("方法", "框架", "method"),
        "experiments": ("实验", "评估", "experiment"),
        "results": ("结果", "results"),
        "limitations": ("局限", "limitation"),
    }[topic]
    lines = text.splitlines(keepends=True)
    start = None
    fence = ""
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            token = stripped[:3]
            if not fence or fence == token:
                fence = "" if fence else token
        elif not fence and line.startswith("## "):
            if start is not None:
                break
            if stripped[3:] == title or (
                not exact and any(word in stripped[3:].casefold() for word in keywords)
            ):
                start = i
    else:
        i = len(lines)
    if start is None:
        return text.rstrip() + f"\n\n## {title}\n\n{passage}\n"
    return "".join(lines[:i]).rstrip() + "\n\n" + passage + "\n\n" + "".join(lines[i:])


def export_discussion(repository: Path, vault: Path, turn: dict, *, public_record: dict | None = None) -> dict:
    repo = repository.resolve()
    if repo.is_relative_to(vault.resolve()) or vault.resolve().is_relative_to(repo):
        raise ValueError("Select a ReadPaper checkout separate from the Vault")
    uid = turn["paper_uid"]
    lock = Path.home() / ".cache/paperflow/readpaper" / sha256_bytes(str(repo).encode())
    # The publisher already owns an isolated temporary checkout.
    with FileLock(lock) if public_record is None else nullcontext():
        index_path = resolve_under(repo, "analysis-index.json")
        catalog_path = resolve_under(repo, "catalog.json")
        guards = {p: ExpectedFile.capture(p) for p in (index_path, catalog_path)}
        catalog = _object(catalog_path)
        entry = _catalog_entries(catalog).get(uid.casefold())
        subfolder = ""
        if public_record is not None:
            from paperflow.readpaper_public_record import new_public_paper, public_note_folder

            if not entry:
                entry = new_public_paper(repo, catalog, public_record, turn)
            subfolder = public_note_folder(repo, entry, turn)
        else:
            if not entry or entry.get("pdf_state") != "archived":
                raise ValueError("ReadPaper needs the matching archived PDF for writeback")
            folder = _paper_folder(repo, entry)
            pdf = _entry_file(repo, entry.get("pdf_path"), folder, ".pdf")
            if (
                str(entry.get("arxiv_version") or 1).removeprefix("v") != str(turn["source_version"])
                or entry.get("pdf_sha256") != turn["pdf_sha256"]
                or sha256_file(pdf) != turn["pdf_sha256"]
            ):
                raise ValueError("ReadPaper source version or PDF SHA-256 differs")
        folder = _paper_folder(repo, entry)
        index = _object(index_path)
        if index.get("schema_version") != 1 or not isinstance(index.get("entries"), list) or any(
            not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("path", "paper_uid", "kind"))
            for row in index["entries"]
        ):
            raise ValueError("Invalid ReadPaper analysis index")
        if not isinstance(entry.setdefault("notes", []), list):
            raise ValueError("ReadPaper catalog entry requires a notes array")
        metadata = _object(folder / "metadata.json")
        derived = metadata.get("feed_reading_notes")
        if derived is None:
            derived = []
        primary = metadata.get("feed_reading_note")
        if (not isinstance(derived, list) or not all(isinstance(name, str) for name in derived)
                or (primary is not None and not isinstance(primary, str))):
            raise ValueError("Invalid Feed note paths in ReadPaper metadata.json")

        marker = f"<!-- paperflow-turn:{turn['id']} -->"
        anchor = f"paperflow-{turn['id']}"
        files = {}
        for name, kind in [("explainer.zh-CN.md", "reading-note"), ("dialogue.md", "discussion")]:
            path = resolve_under(folder, "notes", *(subfolder + name).split("/"))
            local_name = path.relative_to(folder).as_posix()
            if local_name == primary or local_name in derived:
                raise ValueError("ReadPaper reserves this note for immutable imported Feed content")
            guards[path] = ExpectedFile.capture(path)
            old = path.read_text(encoding="utf-8") if path.is_file() else ""
            title = "论文精读" if kind == "reading-note" else "论文讨论与更新日志"
            body = old or f"# {title}\n"
            if marker not in body:
                if kind == "reading-note":
                    passage = f'<a id="{anchor}"></a>\n\n{discussion_body(turn)}\n\n{marker}'
                    body = _insert(body, turn, passage)
                else:
                    question = " ".join(turn["question"].split())
                    body = (
                        body.rstrip()
                        + f"\n\n## {turn['local_date']} · {question}\n\n{nested_discussion_answer(turn)}\n\n[相关精读章节](explainer.zh-CN.md#{anchor}) · {turn['provider']} · {turn['model']}\n\n{marker}\n"
                    )
            if public_record is not None and marker not in old:
                source = f"PDF v{turn['source_version']} · SHA-256 `{turn['pdf_sha256']}`"
                body = body.replace(marker, source + "\n\n" + marker)
            relative = path.relative_to(repo).as_posix()
            if old != body:
                files[path] = body
            if relative not in entry["notes"]:
                entry["notes"].append(relative)
            item = next((row for row in index["entries"] if row["path"] == relative), None)
            if item is None:
                item = {
                    "paper_uid": uid,
                    "kind": kind,
                    "path": relative,
                    "sha256": "",
                    "provider": None,
                    "model": None,
                    "analyzed_at": None,
                    "source_version": None,
                    "pdf_sha256": None,
                    "sections": [],
                }
                # The canonical index groups reading notes by paper before Feed and web analyses.
                following = {
                    p["paper_uid"] for p in catalog["papers"][catalog["papers"].index(entry) + 1 :]
                }
                pos = next(
                    (
                        i
                        for i, row in enumerate(index["entries"])
                        if row["paper_uid"] in following
                        or (
                            row["paper_uid"] == uid
                            and row["kind"] not in {"reading-note", "discussion"}
                        )
                    ),
                    len(index["entries"]),
                )
                index["entries"].insert(pos, item)
            if item["paper_uid"] != uid or item["kind"] != kind:
                raise ValueError("ReadPaper index and note identity disagree")
            item.update(
                sha256=sha256_bytes(body.encode()), sections=[{"heading": path.stem, "text": body}]
            )
        for path, body in files.items():
            guards[path].assert_unchanged()
            atomic_write(path, body)
        if public_record is not None:
            from paperflow.readpaper_public_record import order_public_notes

            order_public_notes(repo, entry, index)
        for path, value in [(catalog_path, catalog), (index_path, index)]:
            if _object(path) != value:
                guards[path].assert_unchanged()
                atomic_json(path, value)
        return {
            "explainer": str(folder / "notes" / subfolder / "explainer.zh-CN.md"),
            "dialogue": str(folder / "notes" / subfolder / "dialogue.md"),
        }
