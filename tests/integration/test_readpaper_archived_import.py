from __future__ import annotations

import json
import socket

import pymupdf
import pytest

from paperflow.application import PaperApplicationService
from paperflow.data.user_store import merge_and_save_user_record
from paperflow.paths.service import vault_paper_record_path
from paperflow.readpaper_import import add_archived_paper
from paperflow.utils import atomic_json, sha256_bytes
from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings

UID = "arxiv:2503.03726"


@pytest.fixture
def archived(tmp_path, monkeypatch):
    def prohibit_network(*args, **kwargs):
        pytest.fail("Archived PDF import must work offline")

    monkeypatch.setattr(socket.socket, "connect", prohibit_network)
    repository, vault = tmp_path / "ReadPaper", tmp_path / "Vault"
    folder = repository / "papers" / "archived"
    folder.mkdir(parents=True)
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Archived import fixture")
        content = pdf.tobytes()
    (folder / "paper.pdf").write_bytes(content)
    common = {
        "title": "Archived paper",
        "authors": ["A. Turing"],
        "year": 2025,
        "arxiv_version": "v2",
        "source_url": "https://arxiv.org/abs/2503.03726",
        "source_pdf": "https://arxiv.org/pdf/2503.03726v2",
    }
    atomic_json(
        folder / "metadata.json",
        {"id": UID, "arxiv": "2503.03726", "paper_file": "paper.pdf", **common},
    )
    entry = {
        "paper_uid": UID,
        "metadata_path": "papers/archived/metadata.json",
        **common,
        "pdf_path": "papers/archived/paper.pdf",
        "pdf_sha256": sha256_bytes(content),
        "pdf_state": "archived",
    }
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    init_workspace(vault)
    install_workspace_resources(vault, load_workspace_settings(vault)[1])
    return repository, vault, entry


def test_archived_import_reuses_existing_analysis_and_personal_notes(archived):
    repository, vault, entry = archived
    first = add_archived_paper(repository, vault, UID)
    assert first["status"] == "imported" and first["source_version"] == 2
    assert first["pdf_sha256"] == entry["pdf_sha256"]
    assert first["pdf_path"].endswith("/v2.pdf")
    service = PaperApplicationService(vault)
    service.analyze(UID, provider="mock")
    report = service.inspect(UID)
    assert report["ai"]["status"] == "complete" and report["ai"]["model"]
    record_path = vault_paper_record_path(vault, UID)
    record = json.loads(record_path.read_text(encoding="utf-8"))
    merge_and_save_user_record(vault, record, {"user_added_tags": ["my-tag"], "user_priority": 5})
    (vault / report["user_note"]["path"]).write_text("My private note.", encoding="utf-8")
    paths = [
        record_path,
        *(vault / p for p in record["layer_paths"].values()),
        vault / report["user_note"]["path"],
        vault / report["ai"]["markdown_path"],
        vault / first["pdf_path"],
        vault / first["note_path"],
    ]
    before = {p: p.read_bytes() for p in paths}
    assert add_archived_paper(repository, vault, UID) == {**first, "status": "reused"}
    assert {p: p.read_bytes() for p in paths} == before


@pytest.mark.parametrize(
    "problem", ["link-only", "hash", "magic", "size", "identity", "version", "title", "url"]
)
def test_invalid_archived_source_creates_no_paper(archived, monkeypatch, problem):
    repository, vault, entry = archived
    metadata_path = repository / entry["metadata_path"]
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if problem == "link-only":
        entry["pdf_state"] = "link-only"
    elif problem == "hash":
        entry["pdf_sha256"] = "0" * 64
    elif problem == "magic":
        data = b"not a PDF"
        (repository / entry["pdf_path"]).write_bytes(data)
        entry["pdf_sha256"] = sha256_bytes(data)
    elif problem == "size":
        monkeypatch.setattr("paperflow.readpaper_import.MAX_PDF_BYTES", 5)
    elif problem == "identity":
        metadata["arxiv"] = "2503.00000"
    elif problem == "version":
        metadata["arxiv_version"] = "v3"
    elif problem == "url":
        metadata["source_pdf"] = entry["source_pdf"] = "https://arxiv.org/pdf/2503.03726v1"
    else:
        metadata["title"] = entry["title"] = ""
    atomic_json(metadata_path, metadata)
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    with pytest.raises(ValueError):
        add_archived_paper(repository, vault, UID)
    assert not vault_paper_record_path(vault, UID).exists()
    assert not list(vault.rglob("*.pdf"))


def test_interrupted_import_retries_and_conflicting_version_preserves_existing(
    archived, monkeypatch
):
    repository, vault, entry = archived
    with monkeypatch.context() as patch:

        def interrupted(*args, **kwargs):
            raise RuntimeError("interrupted after PDF promotion")

        patch.setattr("paperflow.readpaper_import.import_paper", interrupted)
        with pytest.raises(RuntimeError, match="interrupted"):
            add_archived_paper(repository, vault, UID)
    record_path = vault_paper_record_path(vault, UID)
    partial = json.loads(record_path.read_text(encoding="utf-8"))
    partial["user_priority"] = 5
    partial["user_added_tags"] = ["legacy-note"]
    atomic_json(record_path, partial)
    first = add_archived_paper(repository, vault, UID)
    assert first["status"] == "imported"
    before = record_path.read_bytes()
    assert json.loads(before)["user_priority"] == 5
    assert "legacy-note" in json.loads(before)["user_added_tags"]
    metadata_path = repository / entry["metadata_path"]
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    entry["arxiv_version"] = metadata["arxiv_version"] = "v3"
    entry["source_pdf"] = metadata["source_pdf"] = "https://arxiv.org/pdf/2503.03726v3"
    atomic_json(metadata_path, metadata)
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    with pytest.raises(ValueError, match="conflicts"):
        add_archived_paper(repository, vault, UID)
    assert record_path.read_bytes() == before
    assert not list(vault.rglob("v3.pdf"))


def test_doi_archive_validates_resolver_and_defaults_to_first_pdf_version(archived):
    repository, vault, entry = archived
    metadata_path = repository / entry["metadata_path"]
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    uid = "doi:10.5555/example"
    metadata.update(id=uid, doi="10.5555/EXAMPLE")
    entry["paper_uid"] = uid
    for data in (entry, metadata):
        data.pop("arxiv_version")
        data["source_pdf"] = "https://publisher.example/paper.pdf"
        data["source_url"] = "https://dx.doi.org/10.5555/other"
    atomic_json(metadata_path, metadata)
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    with pytest.raises(ValueError, match="DOI URL conflicts"):
        add_archived_paper(repository, vault, uid)
    metadata["source_url"] = entry["source_url"] = "https://doi.org/10.5555%2FEXAMPLE"
    atomic_json(metadata_path, metadata)
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    assert add_archived_paper(repository, vault, uid)["source_version"] == 1
