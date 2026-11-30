import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from paperflow.cli import app
from paperflow.readpaper import repository_result, sync_catalog
from paperflow.utils import atomic_json, sha256_bytes
from paperflow.workspace import init_workspace


def test_catalog_sync_checks_real_files_and_preserves_reader_edits(tmp_path: Path):
    repo = tmp_path / "ReadPaper checkout"
    folder = repo / "papers/robotics/example"
    uid = "doi:10.1234/example"
    atomic_json(folder / "metadata.json", {"id": uid.upper()})
    notes = folder / "notes"
    notes.mkdir()
    (notes / "explainer.zh-CN.md").write_text("# Example", encoding="utf-8")
    pdf = folder / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.4\narchived example")
    entry = {
        "paper_uid": uid,
        "title": "[example]",
        "pdf_state": "archived",
        "pdf_path": pdf.relative_to(repo).as_posix(),
        "pdf_sha256": sha256_bytes(pdf.read_bytes()),
        "metadata_path": (folder / "metadata.json").relative_to(repo).as_posix(),
        "notes": ["papers/robotics/example/notes/explainer.zh-CN.md"],
        "analysis_scope": "Abstract only",
    }
    catalog = repo / "catalog.json"
    atomic_json(catalog, {"schema_version": 1, "papers": [entry]})
    vault = tmp_path / "My Vault"
    init_workspace(vault)
    result = CliRunner().invoke(
        app, ["readpaper", "sync", "--repository", str(repo), "--vault", str(vault)]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["archived_pdfs"] == 1
    note = vault / payload["index_path"]
    original = note.read_text(encoding="utf-8")
    assert pdf.as_uri() in original and "Abstract only" in original
    assert not sync_catalog(repo, vault)["changed"]

    pdf.write_bytes(b"%PDF-1.4\nother file")
    with pytest.raises(ValueError, match="hash"):
        sync_catalog(repo, vault)
    entry.update(pdf_state="link-only", pdf_path=None, pdf_sha256=None)
    atomic_json(catalog, {"schema_version": 1, "papers": [entry]})
    assert sync_catalog(repo, vault)["archived_pdfs"] == 0
    assert "[PDF]" not in note.read_text(encoding="utf-8")
    note.write_text("Private edit", encoding="utf-8")
    with pytest.raises(ValueError, match="local edits"):
        sync_catalog(repo, vault)
    assert note.read_text(encoding="utf-8") == "Private edit"
    entry["notes"] = ["papers/robotics/example/../../private.md"]
    atomic_json(catalog, {"schema_version": 1, "papers": [entry]})
    with pytest.raises(ValueError, match="component"):
        sync_catalog(repo, vault)
    with pytest.raises(FileNotFoundError, match="No structured"):
        repository_result(repo, uid, "gemini-web")
    packet = notes / "paperflow/gemini-web.json"
    atomic_json(packet, {})
    assert repository_result(repo, uid, "gemini-web") == packet
