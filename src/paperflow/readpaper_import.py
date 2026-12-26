"""Import a verified archived ReadPaper PDF into a local reading workspace."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import unquote, urlsplit

from paperflow.config import Config, load_config
from paperflow.net.pdf_download import download_pdf_safely
from paperflow.data.user_store import merge_user_data, save_user_record
from paperflow.locking import pipeline_lock
from paperflow.models import PaperMetadata
from paperflow.obsidian.frontmatter import read_note
from paperflow.paths.service import preview_record_paths, vault_paper_record_path
from paperflow.pipeline.import_paper import import_paper
from paperflow.pipeline.render import render_uid
from paperflow.pipeline.visuals import refresh_record_visuals, save_visual_projection
from paperflow.reading import archive_snapshot
from paperflow.readpaper import _catalog, _entry_file, _object, _paper_folder, remember_checkout
from paperflow.security.paths import resolve_under
from paperflow.sources.url_parser import ARXIV_RE, DOI_RE, PORTABLE_UID_RE, normalize_url
from paperflow.utils import sha256_bytes, sha256_file
from paperflow.zotero.paper_import import MAX_PDF_BYTES, merge_paper_snapshot, store_verified_pdf


def _metadata(entry: dict[str, Any], source: dict[str, Any]) -> PaperMetadata:
    uid = entry["paper_uid"]
    kind, identifier = uid.split(":", 1)
    if kind in {"arxiv", "doi"}:
        matched = (ARXIV_RE if kind == "arxiv" else DOI_RE).fullmatch(identifier)
        if (
            not matched
            or (kind == "arxiv" and matched["version"])
            or (kind == "doi" and matched["doi"] != identifier)
        ):
            raise ValueError(f"Invalid ReadPaper paper UID: {uid}")
        declared = source.get(kind)
        if declared and str(declared).casefold() != identifier.casefold():
            raise ValueError("ReadPaper metadata identifier differs from its catalog UID")
    elif not PORTABLE_UID_RE.fullmatch(uid):
        raise ValueError(f"Invalid ReadPaper paper UID: {uid}")
    for key in ("title", "authors", "year", "arxiv_version"):
        declared_value = source.get(key)
        if key == "authors" and kind in {"local", "url"} and declared_value is None:
            declared_value = []
        if entry.get(key) != declared_value:
            raise ValueError(f"ReadPaper catalog and metadata disagree on {key}")
    version = str(entry.get("arxiv_version") or ("1" if kind != "arxiv" else ""))
    if not re.fullmatch(r"v?[1-9][0-9]*", version):
        raise ValueError("ReadPaper requires a positive source version")
    authors, year, title = entry.get("authors"), entry.get("year"), entry.get("title")
    if (
        not isinstance(title, str)
        or not title.strip()
        or (year is None and kind in {"doi", "arxiv"})
        or (year is not None and (type(year) is not int or not 1000 <= year <= 9999))
    ):
        raise ValueError("ReadPaper requires a paper title and a four-digit year")
    if not isinstance(authors, list) or not all(
        isinstance(author, str) and author.strip() for author in authors
    ):
        raise ValueError("Invalid ReadPaper authors")
    urls = {
        "source_url": source.get("source_url") or source.get("url") or "",
        "source_pdf": source.get("source_pdf") or source.get("pdf_source_url") or "",
    }
    if any(url != (entry.get(key) or "") for key, url in urls.items()):
        raise ValueError("ReadPaper catalog and metadata disagree on source URLs")
    for url in (*urls.values(), source.get("project_url"), source.get("code_url")):
        if url and (
            not isinstance(url, str)
            or urlsplit(url).scheme not in {"http", "https"}
            or not urlsplit(url).hostname
        ):
            raise ValueError("Invalid ReadPaper source URL")
    for url in urls.values():
        parts = urlsplit(url)
        if kind == "doi" and parts.hostname in {"doi.org", "dx.doi.org"}:
            if unquote(parts.path.lstrip("/")).casefold() != identifier.casefold():
                raise ValueError("ReadPaper DOI URL conflicts with the selected identity")
        if kind == "arxiv" and parts.hostname in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
            linked = ARXIV_RE.fullmatch(
                re.sub(r"^/(?:abs|pdf)/", "", parts.path).removesuffix(".pdf")
            )
            if (
                not linked
                or linked["id"].casefold() != identifier.casefold()
                or (linked["version"] and int(linked["version"]) != int(version.removeprefix("v")))
            ):
                raise ValueError(
                    "ReadPaper arXiv URL conflicts with the selected identity or version"
                )
    if kind == "url":
        canonical = normalize_url(urls["source_url"] or urls["source_pdf"])
        if not canonical or sha256_bytes(canonical.encode())[:16] != identifier:
            raise ValueError("ReadPaper source URL conflicts with the selected identity")
        urls["source_url"] = canonical
    return PaperMetadata(
        paper_uid=uid,
        paper_source=kind,
        paper_title=title,
        paper_year=year,
        paper_arxiv_id=identifier if kind == "arxiv" else "",
        paper_doi=identifier
        if kind == "doi"
        else source.get("journal_doi") or source.get("doi") or "",
        paper_arxiv_version=int(version.removeprefix("v")),
        paper_authors=authors,
        paper_first_author=authors[0] if authors else "",
        paper_abstract=source.get("abstract") or "",
        paper_abs_url=urls["source_url"],
        paper_pdf_url=urls["source_pdf"],
        paper_project_url=source.get("project_url") or "",
        paper_code_url=source.get("code_url") or "",
        paper_published_venue=source.get("journal") or source.get("venue") or "",
        paper_updated_date=source.get("arxiv_updated") or None,
    )


class NoLocalPDF(ValueError):
    """This pass can still deliver public MCP text without a PDF."""


def _linked_pdf(
    cfg: Config,
    metadata: PaperMetadata,
    source: dict,
    limit: int,
    reserve: Callable[[str], None] | None,
) -> tuple[bytes, Path]:
    """Use a pinned local copy or stage one official, version-specific download.

    Never issue a network request to an address supplied by a checkout. A local
    record or a source checksum is required to reuse an existing file.
    """
    uid = metadata.paper_uid
    version = metadata.paper_arxiv_version
    digest = source.get("source_pdf_sha256") or ""
    if not isinstance(digest, str) or (digest and not re.fullmatch("[a-f0-9]{64}", digest)):
        raise ValueError("Invalid ReadPaper source PDF checksum")
    record_path = vault_paper_record_path(cfg.root, uid)
    record = _object(record_path) if record_path.is_file() else {}
    pinned = record.get("system_content_hash")
    if record and (
        record.get("paper_uid") != uid
        or record.get("paper_arxiv_version", 1) != version
        or (digest and pinned and pinned != digest)
    ):
        raise ValueError("Existing paper UID, source version or PDF hash conflicts with ReadPaper")
    assert cfg.workspace is not None
    relative = (
        record.get("paper_pdf_path")
        or preview_record_paths(cfg.root, cfg.workspace, metadata.model_dump(mode="json"))["pdf"][
            "new_path"
        ]
    )
    target = resolve_under(cfg.root, *Path(relative).parts)
    if target.suffix.lower() != ".pdf":
        raise ValueError("Invalid local PDF path")
    expected = digest or pinned or ""
    if target.exists():
        if not expected:
            raise ValueError("Cannot identify existing Vault PDF without a checksum")
        if not target.is_file() or not 5 < target.stat().st_size <= limit:
            raise ValueError("Invalid local PDF size")
        with target.open("rb") as stream:
            data = stream.read(limit + 1)
        if sha256_bytes(data) != expected:
            raise ValueError("Existing Vault PDF conflicts with ReadPaper")
        return data, target

    if not cfg.workspace.downloads.enabled or not metadata.paper_arxiv_id:
        raise NoLocalPDF("No eligible automatic PDF source")
    base = f"https://arxiv.org/pdf/{metadata.paper_arxiv_id}"
    url = f"{base}v{version}"
    if metadata.paper_pdf_url not in {
        url,
        url + ".pdf",
        base,
        base + ".pdf",
    }:
        raise NoLocalPDF("Automatic downloads require an official arXiv PDF link")
    if reserve:
        reserve(f"{url}#{expected}")
    runtime = resolve_under(cfg.root, ".paperflow", "runtime")
    runtime.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=runtime) as stage:
        result = download_pdf_safely(
            url,
            Path(stage) / "source.pdf",
            expected_sha256=expected,
            maximum_size=limit,
            follow_redirects=False,
            timeout=cfg.workspace.downloads.timeout_seconds,
        )
        return result.path.read_bytes(), target


def sync_notes_without_pdf(repository: Path, vault: Path, entry: dict) -> None:
    """A pending or unavailable PDF must not block separately published MCP notes."""
    from paperflow.mcp_analysis import sync_mcp_analysis

    folder = _paper_folder(repository, entry)
    notes = [_entry_file(repository, n, folder / "notes", ".md") for n in entry.get("notes", [])]
    if not any(b"<!-- paperflow-mcp-" in n.read_bytes() for n in notes):
        return
    metadata = _metadata(entry, _object(folder / "metadata.json"))
    uid = metadata.paper_uid
    cfg = load_config(vault)
    assert cfg.workspace is not None
    with pipeline_lock(vault):
        path = vault_paper_record_path(vault, uid)
        if not path.exists():
            merge_paper_snapshot(vault, metadata.model_dump(mode="json"), project_hub=True)
        record = _object(path)
        if (
            record["paper_uid"] != uid
            or record.get("paper_arxiv_version", 1) != metadata.paper_arxiv_version
        ):
            raise ValueError("Cannot attach MCP notes to a different paper or version")
        if sync_mcp_analysis(
            vault, cfg.workspace, record, notes=notes, locale=cfg.ui_locale.locale
        ) and record.get("note_path"):
            render_uid(cfg, uid)


def add_archived_paper(
    repository: Path,
    vault: Path,
    paper_uid: str,
    *,
    reserve: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    repository, vault = repository.resolve(), vault.resolve()
    if not (vault / ".paperflow/workspace.yaml").is_file():
        raise ValueError("Select an initialized PaperFlow Vault")
    if repository.is_relative_to(vault) or vault.is_relative_to(repository):
        raise ValueError("Keep the ReadPaper checkout and the PaperFlow Vault separate")
    entry = _catalog(repository).get(paper_uid.casefold())
    if entry is None or entry.get("pdf_state") not in {"archived", "link-only"}:
        raise ValueError(f"No archived ReadPaper PDF for {paper_uid}")
    folder = _paper_folder(repository, entry)
    source = _object(folder / "metadata.json")
    metadata = _metadata(entry, source)
    cfg = load_config(vault)
    limit = min(MAX_PDF_BYTES, int(cfg.section("arxiv")["max_pdf_size_mb"]) * 1024 * 1024)
    if entry["pdf_state"] == "link-only":
        if entry.get("pdf_path") or entry.get("pdf_sha256") or source.get("paper_file"):
            raise ValueError("Unexpected archived PDF fields for a link-only paper")
        content, pdf = _linked_pdf(cfg, metadata, source, limit, reserve)
    else:
        pdf = _entry_file(repository, entry.get("pdf_path"), folder, ".pdf")
        if pdf.relative_to(folder).as_posix() != source.get("paper_file"):
            raise ValueError("ReadPaper metadata and catalog select different PDFs")
        if not 5 < pdf.stat().st_size <= limit:
            raise ValueError("ReadPaper PDF exceeds the allowed size or is empty")
        with pdf.open("rb") as stream:
            content = stream.read(limit + 1)
    digest = sha256_bytes(content)
    if (
        len(content) > limit
        or not content.startswith(b"%PDF-")
        or (entry["pdf_state"] == "archived" and digest != entry.get("pdf_sha256"))
    ):
        raise ValueError("Invalid ReadPaper PDF header, size or SHA-256")

    uid = metadata.paper_uid
    record_path = vault_paper_record_path(vault, uid)
    snapshot = metadata.model_dump(mode="json")
    assert cfg.workspace is not None
    paths = preview_record_paths(vault, cfg.workspace, snapshot)
    with pipeline_lock(vault):
        record = _object(record_path) if record_path.exists() else {}
        if record_path.exists() and (
            record.get("paper_uid") != uid
            or record.get("paper_arxiv_version", 1) != metadata.paper_arxiv_version
            or record.get("system_content_hash") not in {None, "", digest}
        ):
            raise ValueError(
                "Existing paper UID, source version or PDF hash conflicts with ReadPaper"
            )
        relative_pdf = record.get("paper_pdf_path") or paths["pdf"]["new_path"]
        target = resolve_under(vault, *Path(relative_pdf).parts)
        if target.suffix.lower() != ".pdf" or (target.exists() and sha256_file(target) != digest):
            raise ValueError("Existing Vault PDF conflicts with ReadPaper")
        note = record.get("note_path")
        hub = resolve_under(vault, *Path(note or paths["note"]["new_path"]).parts)
        frontmatter = {}
        if hub.exists():
            frontmatter, _ = read_note(hub)
            if not record or frontmatter.get("paper_uid") != uid:
                raise ValueError("The destination paper note belongs to a different record")
        raw = (record.get("layer_paths") or {}).get("raw")
        # Native Zotero snapshots can already own a verified PDF, a Hub and
        # personal discussions before there is a structured Raw layer. Preserve
        # that record instead of trying to replace its bibliography on import.
        existing_zotero = (
            entry["pdf_state"] == "link-only"
            and record.get("system_import_method") == "zotero"
            and not raw
            and record.get("paper_pdf_path")
            and record.get("system_content_hash") == digest
            and target.is_file()
        )
        ready = bool(
            note
            and hub.is_file()
            and (existing_zotero or (raw and resolve_under(vault, *Path(raw).parts).is_file()))
        )
        if not ready and (
            (record.get("layer_paths") or {}).get("ai")
            or record.get("ai_analysis_status") not in {None, "", "pending"}
        ):
            raise ValueError("Existing analyzed paper needs its projections repaired before import")
        if (
            record
            and not ready
            and any(
                record.get(key) and value and record[key] != value
                for key, value in snapshot.items()
            )
        ):
            raise ValueError("Incomplete Vault record has conflicting bibliography")
        if not record:
            # This locked archive import renders its own homepage after adding the reading files.
            merge_paper_snapshot(vault, snapshot, project_hub=False)
        if (
            not target.is_file()
            or not record.get("paper_pdf_path")
            or not record.get("system_content_hash")
        ):
            # Reuse Core's atomic promotion for a local, already verified file.
            # Its temporary file lives on the destination volume, including on Windows.
            with TemporaryDirectory(dir=vault / ".paperflow/runtime") as stage:
                part = Path(stage) / "source.pdf"
                part.write_bytes(content)
                result = store_verified_pdf(vault, uid, part, digest)
                if result["status"] not in {"stored", "reused"}:
                    raise ValueError("Existing Vault PDF conflicts with ReadPaper")
            record = _object(record_path)
        note_files = [
            _entry_file(repository, name, folder / "notes", ".md")
            for name in entry.get("notes", [])
        ]
        archive_changed = archive_snapshot(vault, target, digest, pdf, folder, note_files)
        if not ready:
            if any(key.startswith("user_") for key in record):
                # Older, partially imported aggregates can hold the only copy of a User field.
                save_user_record(vault, record, merge_user_data(vault, record, frontmatter))
            imported = import_paper(
                cfg,
                uid,
                run_ai=False,
                metadata_override=metadata,
                import_method="readpaper",
                reuse_local_assets=True,
                force=True,
            )
            note = imported["note_path"]
        else:
            missing_visuals = (record.get("extraction") or {}).get(
                "visual_extraction_status"
            ) not in {"complete", "no-captioned-figures"}
            if missing_visuals:
                refresh_record_visuals(vault, record, local_only=True)
                save_visual_projection(cfg, record_path, record)
            if (
                missing_visuals
                or archive_changed
                or (note_files and ".reading/" not in hub.read_text(encoding="utf-8"))
            ):
                render_uid(cfg, uid)
        from paperflow.mcp_analysis import sync_mcp_analysis

        if sync_mcp_analysis(
            vault, cfg.workspace, _object(record_path), locale=cfg.ui_locale.locale
        ):
            render_uid(cfg, uid)
        remember_checkout(vault, repository)
        return {
            "status": "reused" if ready else "imported",
            "paper_uid": uid,
            "source_version": metadata.paper_arxiv_version,
            "pdf_sha256": digest,
            "pdf_path": target.relative_to(vault).as_posix(),
            "note_path": note,
        }
