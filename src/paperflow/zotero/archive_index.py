"""Authenticated ReadPaper delivery summaries. No keys, paths or prose in the cursor."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from paperflow.paths.templates import safe_component
from paperflow.reading import reading_folder
from paperflow.security.paths import resolve_under
from paperflow.utils import sha256_file
from paperflow.zotero.mapping_index import _load_index, build_mapping_index
from paperflow.zotero.store import checked_paper_path


def _stamp(path: Path) -> tuple[int, ...]:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return ()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


@dataclass
class _Inputs:
    paths: tuple[Path, ...]
    stamps: list[tuple[int, ...]]
    revision: str
    pdf: Path
    pdf_hash: str
    assets: dict[str, Any]

    def changed(self) -> bool:
        return any(
            _stamp(path) != previous for path, previous in zip(self.paths, self.stamps, strict=True)
        )


def _collect(root: Path, uid: str, build: str) -> _Inputs:
    # Normal polls stat cached dependencies. Re-read metadata only on the first
    # poll, a changed dependency, or an explicit inspection. No Markdown render.
    from paperflow.zotero.markdown import _paper_record

    path = checked_paper_path(root, uid)
    base = json.loads(path.read_bytes())
    if base["paper_uid"] != uid:
        raise ValueError("mismatched identity")
    paper_id = safe_component(str(base.get("paper_arxiv_id") or uid).replace(":", "_"))
    data = root / ".paperflow/data"
    paths = [path, data / "user" / (paper_id + ".yaml"), data / "derived" / (paper_id + ".json")]
    before = [_stamp(p) for p in paths]
    record = _paper_record(root, uid)
    if before != [_stamp(p) for p in paths]:
        raise ValueError("metadata changed during inspection")
    pdf = resolve_under(root, *Path(record["paper_pdf_path"]).parts)
    digest = record["system_content_hash"]
    if pdf.suffix.lower() != ".pdf" or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("unverified source")
    reading = reading_folder(root, record["paper_pdf_path"])
    manifest = reading / "archive.json"
    turns = resolve_under(reading, "turns")
    paths.extend((pdf, manifest, turns, reading / "dialogue.md"))
    inputs = [_stamp(p) for p in paths]
    paths.extend(sorted(turns.glob("*.json")))
    notes = []
    if manifest.is_file():
        archive = json.loads(resolve_under(reading, "archive.json").read_bytes())
        if archive["pdf_sha256"] == digest:
            for name in archive["notes"]:
                note = resolve_under(reading, *Path(name).parts)
                if note.suffix.lower() != ".md" or not note.is_file():
                    raise ValueError("missing reading note")
                paths.append(note)
                notes.append(note.relative_to(reading).as_posix())
    figures = []
    for figure in (record.get("extraction") or {}).get("visual_assets") or []:
        if not isinstance(figure, dict) or not isinstance(figure.get("path"), str):
            continue
        image = resolve_under(root, *Path(figure["path"]).parts)
        paths.append(image)
        if image.is_file() and image.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            figures.append(
                {
                    "page": figure.get("page"),
                    "figure": figure.get("figure_number"),
                    "path": image.relative_to(root).as_posix(),
                }
            )
    web_hash = record.get("web_result_sha256")
    if isinstance(web_hash, str) and re.fullmatch("[a-f0-9]{64}", web_hash):
        paths.append(data / "derived/evidence" / (web_hash + ".json"))
    version = record.get("paper_arxiv_version")
    if isinstance(version, int) and version > 1:
        key = hashlib.sha256(f"{uid}\n{version}\n{digest}".encode()).hexdigest()
        comparison = data / "derived/revisions" / (key + ".json")
        paths.append(comparison)
        if (
            comparison.is_file()
            and comparison.stat().st_size <= 32768
            and comparison.resolve() == comparison
        ):
            try:
                prior = json.loads(comparison.read_bytes())
                for name in ("previous_note_path", "previous_pdf_path"):
                    if prior.get(name):
                        paths.append(resolve_under(root, *Path(prior[name]).parts))
            except (AttributeError, OSError, TypeError, ValueError):
                pass  # As with load_comparison, a bad optional report does not block reading.
    stamps = [_stamp(p) for p in paths]
    if stamps[: len(inputs)] != inputs or before != stamps[:3]:
        raise ValueError("archive changed during inspection")
    # A moved Vault needs fresh file links, without exposing its absolute path.
    wire = json.dumps([build, uid, [(str(p), s) for p, s in zip(paths, stamps, strict=True)]])
    revision = hashlib.sha256(wire.encode()).hexdigest()
    assets = {
        "schema": 1,
        "paper_uid": uid,
        "pdf_sha256": digest,
        "version": version,
        "figures": figures,
        "reading_notes": notes,
    }
    return _Inputs(tuple(paths), stamps, revision, pdf, digest, assets)


class ArchiveIndex:
    """One volatile cache per running Core. Explicit inspection also checks PDF bytes."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._cache: dict[str, _Inputs] = {}
        self._lock = threading.Lock()
        self._build = ""

    def _bindings(self) -> dict[str, str]:
        index = _load_index(self.root) or build_mapping_index(self.root)
        keys = {name: key for key, name in index["by_item_key"].items()}
        return {uid: keys.get(name, "") for uid, name in index["by_paper_uid"].items()}

    def summary(self, state: dict, build: str, *, audit: str | None = None) -> dict:
        current = state.get("papers", {}) if state.get("enabled") else {}
        if audit is not None and audit not in current:
            raise ValueError("Unknown ReadPaper entry")
        papers: dict[str, Any] = {}
        with self._lock:
            if self._build != build:
                self._cache.clear()
                self._build = build
            bindings = self._bindings() if current else {}
            for uid in self._cache.keys() - current.keys():
                self._cache.pop(uid)
            for uid in [audit] if audit is not None else current:
                entry = dict(current[uid])
                papers[uid] = entry
                try:
                    if uid in bindings:
                        entry["mapped_item"] = bindings[uid]
                        if not bindings[uid]:
                            raise ValueError("Unresolved Zotero identity")
                    source = self._cache.get(uid)
                    if audit is not None or source is None or source.changed():
                        source = _collect(self.root, uid, build)
                        self._cache[uid] = source
                    entry["projection_revision"] = source.revision
                    if not source.pdf.is_file():
                        entry["source_integrity"] = "missing"
                    elif source.pdf_hash != entry.get("pdf_sha256"):
                        entry["source_integrity"] = "conflict"
                    elif audit is None:
                        entry["source_integrity"] = "present"
                    elif sha256_file(source.pdf) != source.pdf_hash or source.changed():
                        entry["source_integrity"] = "conflict"
                    else:
                        entry["source_integrity"] = "verified"
                        entry["resources"] = source.assets
                except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError):
                    # Never expose paths or malformed notes over the status channel.
                    entry["source_integrity"] = "unavailable"
                    self._cache.pop(uid, None)
        return {
            "id": state.get("id"),
            "enabled": bool(state.get("enabled")),
            "papers": papers,
            "revision": state.get("revision"),
            "checked_at": state.get("checked_at"),
            "paused": len(state.get("cloud_paused") or {}),
            "errors": len(state.get("errors") or {}),
        }
