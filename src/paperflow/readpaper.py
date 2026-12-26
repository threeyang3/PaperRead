"""Read a local ReadPaper catalog without running code or altering the checkout."""

from __future__ import annotations

import json
import posixpath
import re
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urlsplit

from paperflow.locking import pipeline_lock
from paperflow.pdf_resolver import ResolvedPdf
from paperflow.paths.service import vault_paper_record_path
from paperflow.sources.url_parser import PORTABLE_UID_RE
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json, atomic_write, sha256_bytes, sha256_file
from paperflow.workspace import load_workspace_settings


def _object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return value


def _entry_file(repository: Path, relative: str, parent: Path, suffix: str) -> Path:
    if not isinstance(relative, str):
        raise ValueError("ReadPaper requires repository-relative file paths")
    path = resolve_under(repository, *relative.split("/"))
    if not path.is_relative_to(parent) or path.suffix.lower() != suffix or not path.is_file():
        raise ValueError(f"Invalid ReadPaper file: {relative}")
    return path


def _catalog(repository: Path) -> dict[str, dict[str, Any]]:
    return _catalog_entries(_object(resolve_under(repository, "catalog.json")))


def _catalog_entries(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if type(catalog.get("schema_version")) is not int or catalog["schema_version"] != 1:
        raise ValueError("Unsupported ReadPaper catalog version")
    if not isinstance(catalog.get("papers"), list):
        raise ValueError("ReadPaper catalog requires a papers array")
    entries = {}
    for entry in catalog["papers"]:
        if not isinstance(entry, dict):
            raise ValueError("Invalid ReadPaper catalog entry")
        uid = entry.get("paper_uid")
        if not isinstance(uid, str) or not (
            uid.startswith(("arxiv:", "doi:")) or PORTABLE_UID_RE.fullmatch(uid)
        ):
            raise ValueError("ReadPaper entry requires a supported paper_uid")
        key = uid.casefold()
        if key in entries:
            raise ValueError(f"Duplicate ReadPaper identity: {uid}")
        entries[key] = entry
    return entries


def _paper_folder(repository: Path, entry: dict[str, Any]) -> Path:
    relative = str(entry.get("metadata_path") or "")
    path = _entry_file(repository, relative, repository / "papers", ".json")
    if (
        path.name != "metadata.json"
        or str(_object(path).get("id")).casefold() != entry["paper_uid"].casefold()
    ):
        raise ValueError("ReadPaper catalog and metadata identities differ")
    return path.parent


def _label(value: object) -> str:
    # Source strings are plain text, including inside a Markdown link label.
    line = " ".join(str(value or "").split())
    return re.sub(r"([\\`*_{}\[\]()<>|!#~$^=])", r"\\\1", line)


def remember_checkout(vault: Path, repository: Path) -> None:
    # Runtime state is local to this computer, unlike a synced Vault setting.
    path = resolve_under(vault, ".paperflow", "runtime", "readpaper-checkout.json")
    state = {"repository": str(repository)}
    if not path.is_file() or _object(path) != state:
        atomic_json(path, state)


def attach_known_reading(vault: Path, pdf: ResolvedPdf) -> None:
    from paperflow.reading import archive_snapshot

    path = resolve_under(vault, ".paperflow", "runtime", "readpaper-checkout.json")
    if not path.is_file():
        return
    repository = Path(_object(path)["repository"]).resolve()
    if not (repository / "catalog.json").is_file():
        return  # Offline on this machine; keep the existing Vault snapshot.
    entry = _catalog(repository).get(pdf.paper_uid.casefold())
    if not entry or entry.get("pdf_state") not in {"archived", "link-only"}:
        return
    if str(entry.get("arxiv_version") or "1").removeprefix("v") != str(pdf.version):
        return
    folder = _paper_folder(repository, entry)
    if entry["pdf_state"] == "archived":
        if entry.get("pdf_sha256") != pdf.sha256:
            return
        source = _entry_file(repository, entry.get("pdf_path"), folder, ".pdf")
    else:
        if _object(folder / "metadata.json").get("source_pdf_sha256") != pdf.sha256:
            return
        source = pdf.path
    notes = [
        _entry_file(repository, name, folder / "notes", ".md") for name in entry.get("notes", [])
    ]
    if sha256_file(source) != pdf.sha256:
        raise ValueError("ReadPaper PDF no longer matches its catalog")
    archive_snapshot(vault, pdf.path, pdf.sha256, source, folder, notes)


def sync_catalog(repository: Path, vault: Path) -> dict[str, Any]:
    repository, vault = repository.resolve(), vault.resolve()
    if not (vault / ".paperflow/workspace.yaml").is_file():
        raise ValueError("Select an initialized PaperFlow Vault")
    if repository.is_relative_to(vault) or vault.is_relative_to(repository):
        raise ValueError("Keep the ReadPaper checkout and the PaperFlow Vault separate")
    entries = _catalog(repository)
    _, settings = load_workspace_settings(vault)
    index = resolve_under(
        vault, *PurePosixPath(settings.paths.dashboard.root).parts, "ReadPaper.md"
    )
    state = resolve_under(vault, ".paperflow", "state", "readpaper-index.json")
    lines = ["# ReadPaper", "", "打开本机资料即可离线阅读。每篇的 PDF 状态和已有解读范围单独列出。"]
    available = 0
    for entry in entries.values():
        uid = entry["paper_uid"]
        folder = _paper_folder(repository, entry)
        status = entry.get("pdf_state")
        if status not in {"archived", "link-only", "missing"}:
            raise ValueError(f"Invalid ReadPaper PDF state for {uid}")
        links = []
        note_paths = entry.get("notes")
        if not isinstance(note_paths, list):
            raise ValueError(f"Invalid ReadPaper notes for {uid}")
        for relative in note_paths:
            note = _entry_file(repository, relative, folder / "notes", ".md")
            links.append(f"[{_label(note.stem)}]({note.as_uri()})")
        if status == "archived":
            pdf = _entry_file(repository, str(entry.get("pdf_path") or ""), folder, ".pdf")
            with pdf.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    raise ValueError(f"ReadPaper archived file is not a PDF for {uid}")
            if sha256_file(pdf) != entry.get("pdf_sha256"):
                raise ValueError(f"ReadPaper PDF hash differs for {uid}")
            available += 1
            links.append(f"[PDF]({pdf.as_uri()})")
        source = entry.get("source_url")
        if (
            isinstance(source, str)
            and urlsplit(source).scheme == "https"
            and urlsplit(source).hostname
        ):
            links.append("[原文来源](" + quote(source, safe=":/?#&%=+@,;") + ")")
        overview = folder / "README.md"
        if overview.exists():
            overview = _entry_file(
                repository, overview.relative_to(repository).as_posix(), folder, ".md"
            )
            links.insert(0, f"[档案]({overview.as_uri()})")
        record_path = vault_paper_record_path(vault, uid)
        if record_path.is_file():
            record = _object(record_path)
            hub = record.get("note_path")
            if record.get("paper_uid", "").casefold() == uid.casefold() and hub:
                hub_path = resolve_under(vault, *PurePosixPath(hub).parts)
                if hub_path.is_file() and hub_path.suffix == ".md":
                    href = posixpath.relpath(
                        hub_path.relative_to(vault).as_posix(),
                        index.parent.relative_to(vault).as_posix(),
                    )
                    links.append(f"[Paper Hub]({quote(href, safe='/')})")
                    if status == "link-only" and record.get("paper_pdf_path"):
                        local = resolve_under(vault, *PurePosixPath(record["paper_pdf_path"]).parts)
                        expected = _object(folder / "metadata.json").get("source_pdf_sha256")
                        digest = record.get("system_content_hash")
                        if (
                            str(entry.get("arxiv_version") or "1").removeprefix("v")
                            == str(record.get("paper_arxiv_version", 1))
                            and digest
                            and (not expected or expected == digest)
                            and local.suffix.lower() == ".pdf"
                            and local.is_file()
                            and sha256_file(local) == digest
                        ):
                            href = posixpath.relpath(
                                local.relative_to(vault).as_posix(),
                                index.parent.relative_to(vault).as_posix(),
                            )
                            links.append(f"[本机 PDF]({quote(href, safe='/')})")
                            status = "本机已归档 · 公开仓库 link-only"
        title = entry.get("title_zh") or entry.get("title") or uid
        lines.extend(
            [
                "",
                f"## {_label(title)}",
                "",
                _label(uid),
                "",
                f"PDF · {status}",
                "",
                f"解读范围 · {_label(entry.get('analysis_scope') or '档案未声明')}",
                "",
                " · ".join(links),
            ]
        )
    content = ("\n".join(lines).rstrip() + "\n").encode("utf-8")
    digest = sha256_bytes(content)
    with pipeline_lock(vault):
        existing = sha256_file(index) if index.is_file() else None
        if existing not in {None, digest} and (
            not state.is_file() or _object(state).get("sha256") != existing
        ):
            raise ValueError(
                "ReadPaper index contains local edits. Move the edited note before syncing."
            )
        if existing != digest:
            atomic_write(index, content)
        if not state.is_file() or _object(state).get("sha256") != digest:
            atomic_json(state, {"sha256": digest})
        remember_checkout(vault, repository)
    return {
        "papers": len(entries),
        "archived_pdfs": available,
        "changed": existing != digest,
        "index_path": index.relative_to(vault).as_posix(),
    }


def repository_result(repository: Path, paper_uid: str, provider: str) -> Path:
    repository = repository.resolve()
    entry = _catalog(repository).get(paper_uid.casefold())
    if entry is None:
        raise ValueError(f"Paper is absent from the ReadPaper catalog: {paper_uid}")
    folder = _paper_folder(repository, entry)
    if provider not in {"chatgpt-web", "gemini-web", "deepseek-web"}:
        raise ValueError("Unknown web analysis provider")
    path = resolve_under(folder, "notes", "paperflow", provider + ".json")
    if not path.is_file():
        raise FileNotFoundError(f"No structured {provider} result for {paper_uid}")
    return path
