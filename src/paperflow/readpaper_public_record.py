"""Project bibliographic fields and reader turns into a public, link-only paper archive."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from paperflow.readpaper import _object, _paper_folder
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json, sha256_bytes


def new_public_paper(repo: Path, catalog: dict, record: dict, turn: dict) -> dict:
    uid = turn["paper_uid"]
    slug = re.sub(r"[^a-z0-9.-]+", "-", uid.casefold()).strip("-")[:110]
    folder = resolve_under(repo, "papers", "paperflow", "reader", slug)
    if folder.exists():
        folder = resolve_under(folder.parent, slug + "-" + sha256_bytes(uid.encode())[:16])
    if folder.exists():
        raise ValueError("ReadPaper paper folder already exists without a matching index entry")
    arxiv = uid.removeprefix("arxiv:") if uid.startswith("arxiv:") else ""
    doi = str(record.get("paper_doi") or (uid[4:] if uid.startswith("doi:") else ""))
    url = str(record.get("paper_abs_url") or "")
    parts = urlsplit(url)
    # Only export public bibliographic locators, never signed download links or file paths.
    url = (
        parts._replace(query="", fragment="").geturl()
        if (
            parts.scheme in {"http", "https"}
            and parts.hostname
            and not parts.username
            and not parts.password
        )
        else ""
    )
    version = turn["source_version"]
    source = (
        f"https://arxiv.org/abs/{arxiv}v{version}"
        if arxiv
        else (f"https://doi.org/{doi}" if doi else url)
    )
    meta = {
        "id": uid,
        "title": record["paper_title"],
        "authors": record.get("paper_authors") or [],
        "year": record.get("paper_year"),
        "primary_category": record.get("paper_primary_category") or "",
        "source_url": source or None,
        "source_pdf": f"https://arxiv.org/pdf/{arxiv}v{version}" if arxiv else None,
        "paper_file": None,
        "source_pdf_sha256": turn["pdf_sha256"],
        "arxiv_version": f"v{version}" if arxiv else None,
        "date_first_read": turn["local_date"],
        "notes": ["notes/explainer.zh-CN.md", "notes/dialogue.md"],
    }
    if arxiv:
        meta["arxiv"] = arxiv
    if doi:
        meta["doi"] = doi
    path = folder / "metadata.json"
    atomic_json(path, meta)
    entry = {
        "paper_uid": uid,
        "title": meta["title"],
        "title_zh": "",
        "authors": meta["authors"],
        "year": meta["year"],
        "category": meta["primary_category"],
        "tags": [],
        "first_read": meta["date_first_read"],
        "metadata_path": path.relative_to(repo).as_posix(),
        "pdf_path": None,
        "pdf_state": "link-only",
        "pdf_sha256": None,
        "source_pdf": meta["source_pdf"],
        "source_url": meta["source_url"],
        "arxiv_version": meta["arxiv_version"],
        "analysis_scope": None,
        "notes": [],
    }
    catalog["papers"].append(entry)
    catalog["papers"].sort(key=lambda item: item["metadata_path"])
    return entry


def public_note_folder(repo: Path, entry: dict, turn: dict) -> str:
    meta = _object(_paper_folder(repo, entry) / "metadata.json")
    immutable = [*(meta.get("feed_reading_notes") or []), meta.get("feed_reading_note")]
    source_hash = entry.get("pdf_sha256") or meta.get("source_pdf_sha256")
    if source_hash and source_hash != turn["pdf_sha256"]:
        return f"gpt-pro/v{turn['source_version']}-{turn['pdf_sha256'][:16]}/"
    if any(n in immutable for n in ("notes/explainer.zh-CN.md", "notes/dialogue.md")):
        return "gpt-pro/"
    return ""


def order_public_notes(repo: Path, entry: dict, index: dict) -> None:
    """Match the archive builder's declared-note order followed by additional Markdown."""
    folder = _paper_folder(repo, entry)
    meta = _object(folder / "metadata.json")
    primary = meta.get("notes")
    if primary is None:
        primary = [
            p for p in ("notes/explainer.zh-CN.md", "notes/dialogue.md") if (folder / p).is_file()
        ]
    paths = [folder / p for p in primary]
    paths.extend(sorted((folder / "notes").rglob("*.md"), key=Path.as_posix))
    entry["notes"] = list(dict.fromkeys(p.relative_to(repo).as_posix() for p in paths))
    order = {name: i for i, name in enumerate(entry["notes"])}
    rows = index["entries"]
    positions = [i for i, row in enumerate(rows) if row["paper_uid"] == entry["paper_uid"]]
    group = sorted((rows[i] for i in positions), key=lambda r: order.get(r["path"], len(order)))
    for i, row in zip(positions, group, strict=True):
        rows[i] = row
