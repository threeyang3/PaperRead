"""Compare archived GPT Pro turns with both canonical notes on a ReadPaper main snapshot."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from paperflow.clock import parse_aware_datetime
from paperflow.discussion import _validated_turn
from paperflow.pdf_resolver import pdf_index_path
from paperflow.reading import reading_folder
from paperflow.readpaper import _catalog, _object, _paper_folder
from paperflow.readpaper_public_record import public_note_folder
from paperflow.security.paths import resolve_under

_MARKER = re.compile(r"^<!-- paperflow-turn:([0-9a-f]{64}) -->$", re.MULTILINE)


def _reading_folders(vault: Path, record: dict) -> set[Path]:
    paths = {record["paper_pdf_path"]} if record.get("paper_pdf_path") else set()
    index = pdf_index_path(vault, record["paper_uid"])
    if index.is_file():
        paths.update(version["path"] for version in _object(index)["versions"])
    folders = {reading_folder(vault, name) for name in paths}
    # Older Vaults can have versioned sibling PDFs without a PDF index.
    if not index.is_file():
        folders.update(
            other
            for folder in tuple(folders)
            for other in folder.parent.glob("v*.reading")
            if re.fullmatch(r"v[1-9][0-9]*\.reading", other.name)
        )
    return folders


def _published_ids(stage: Path, notes: Path, indexed: dict) -> set[str]:
    def markers(name: str, kind: str) -> set[str]:
        path = resolve_under(notes, name)
        row = indexed.get((path.relative_to(stage).as_posix(), kind))
        if not row or not path.is_file():
            return set()
        text = path.read_text(encoding="utf-8")
        indexed_text = "\n".join(section["text"] for section in row["sections"])
        return set(_MARKER.findall(text)).intersection(_MARKER.findall(indexed_text))

    return markers("explainer.zh-CN.md", "reading-note") & markers("dialogue.md", "discussion")


def _turn_files(vault: Path, errors: dict) -> Iterator[tuple[str, Path]]:
    for source in sorted((vault / ".paperflow/data/papers").glob("*.json")):
        try:
            record = _object(source)
            for folder in sorted(_reading_folders(vault, record)):
                for path in sorted((folder / "turns").glob("*.json")):
                    yield record["paper_uid"], resolve_under(vault, *path.relative_to(vault).parts)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            errors[source.name] = str(exc)


def missing_history(vault: Path, stage: Path) -> tuple[list[dict], dict]:
    catalog = _catalog(stage)
    rows = _object(resolve_under(stage, "analysis-index.json")).get("entries")
    if not isinstance(rows, list):
        raise ValueError("Invalid ReadPaper analysis index")
    indexed = {(r["path"], r["kind"]): r for r in rows}
    published: dict[Path, set[str]] = {}
    missing = []
    matched = 0
    errors = {}
    for uid, path in _turn_files(vault.resolve(), errors):
        try:
            turn = _object(path)
            if turn.get("producer") != "gpt-pro" or turn.get("paper_uid") != uid:
                continue
            if turn["id"] != path.stem or not re.fullmatch(r"[0-9a-f]{64}", path.stem):
                raise ValueError("Archived turn identity differs from its filename")
            entry = catalog.get(uid.casefold())
            if entry:
                subfolder = public_note_folder(stage, entry, turn)
                notes = resolve_under(_paper_folder(stage, entry), "notes", *Path(subfolder).parts)
                if notes not in published:
                    published[notes] = _published_ids(stage, notes, indexed)
                if path.stem in published[notes]:
                    matched += 1
                    continue
            packet = {k: v for k, v in turn.items() if k not in {"id", "local_date"}}
            if _validated_turn(packet) != turn:
                raise ValueError("Archived GPT Pro reply has changed")
            when = parse_aware_datetime(turn["discussed_at"])
            item = {k: turn[k] for k in ("id", "paper_uid", "source_version")}
            missing.append((when, item))
        except (ValueError, OSError, KeyError, TypeError) as exc:
            errors[str(path.relative_to(vault.resolve()))] = str(exc)
    ordered = [item for _, item in sorted(missing, key=lambda pair: (pair[0], pair[1]["id"]))]
    return ordered, {"matched": matched, "missing": len(ordered), "errors": errors}
