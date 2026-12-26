"""Offline Core archive delivery. Every fixture is a fresh anonymous temporary Vault."""

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from threading import Event
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from paperflow import readpaper_publication, readpaper_sync
from paperflow.paths.service import vault_paper_record_path
from paperflow.utils import atomic_json, atomic_write
from paperflow.zotero import archive_index
from paperflow.zotero.archive_index import ArchiveIndex
from paperflow.zotero.core_service import PaperFlowCoreService
from paperflow.zotero.migration import ingest_plugin_results

UID = "arxiv:2601.12345"
PDF = b"%PDF-1.6\nfixture\n"
DIGEST = hashlib.sha256(PDF).hexdigest()


def seed(root: Path) -> dict:
    atomic_json(
        vault_paper_record_path(root, UID),
        {
            "paper_uid": UID,
            "paper_arxiv_id": UID[6:],
            "paper_arxiv_version": 2,
            "paper_pdf_path": "files/paper.pdf",
            "paper_title": "A synthetic case",
            "system_content_hash": DIGEST,
            "extraction": {
                "visual_assets": [{"figure_number": 1, "page": 4, "path": "files/fig.png"}]
            },
        },
    )
    atomic_write(root / "files/paper.pdf", PDF)
    atomic_write(root / "files/fig.png", b"fixture")
    reading = root / "files/paper.reading"
    atomic_json(reading / "archive.json", {"notes": ["archive/notes/a.md"], "pdf_sha256": DIGEST})
    atomic_write(reading / "archive/notes/a.md", "private body")
    return {"id": "test", "enabled": True, "papers": {UID: {"pdf_sha256": DIGEST}}}


def test_archive_cursor_rechecks_only_changed_inputs(tmp_path, monkeypatch):
    state = seed(tmp_path)
    service = ArchiveIndex(tmp_path)

    def revision(build="release"):
        result = service.summary(state, build)["papers"][UID]
        assert result["source_integrity"] == "present"
        return result["projection_revision"]

    first = revision()
    with monkeypatch.context() as m:
        m.setattr(archive_index, "_collect", lambda *_: pytest.fail("idle re-read"))
        m.setattr(archive_index, "sha256_file", lambda *_: pytest.fail("idle PDF verification"))
        assert revision() == first
    previous = first
    for name, content in [
        ("files/paper.reading/archive/notes/a.md", "changed reading"),
        ("files/paper.reading/turns/new.json", "{}"),
        ("files/paper.reading/turns/new.json", '{"question":"new"}'),
        (".paperflow/data/user/2601.12345.yaml", "user: {}"),
        (".paperflow/data/derived/2601.12345.json", '{"derived":{}}'),
        ("files/fig.png", "replacement"),
    ]:
        atomic_write(tmp_path / name, content)
        current = revision()
        assert current != previous
        previous = current
    assert revision("new build") != previous
    assert service.summary({"enabled": False}, "new build")["papers"] == {}
    assert state["papers"][UID] == {"pdf_sha256": DIGEST}


def test_archive_inspection_verifies_files_and_contains_no_prose(tmp_path):
    state = seed(tmp_path)
    service = ArchiveIndex(tmp_path)
    (tmp_path / "files/paper.reading/turns").mkdir()
    with pytest.raises(ValueError):
        service.summary(state, "b", audit="other")
    ingest_plugin_results(
        tmp_path, {"items": [{"paper_uid": UID, "item_key": "ABCDEFGH", "library_id": 1}]}
    )
    entry = service.summary(state, "b", audit=UID)["papers"][UID]
    assert entry["mapped_item"] == "ABCDEFGH"
    assert entry["source_integrity"] == "verified"
    assert entry["resources"]["reading_notes"] == ["archive/notes/a.md"]
    assert entry["resources"]["figures"] == [{"figure": 1, "page": 4, "path": "files/fig.png"}]
    assert "private body" not in str(entry) and str(tmp_path) not in str(entry)
    (tmp_path / "files/paper.pdf").write_bytes(b"%PDF-1.5\nchanged")
    assert service.summary(state, "b", audit=UID)["papers"][UID]["source_integrity"] == "conflict"
    (tmp_path / "files/paper.pdf").unlink()
    assert service.summary(state, "b")["papers"][UID]["source_integrity"] == "missing"
    (tmp_path / "files/paper.reading/archive/notes/a.md").unlink()
    assert service.summary(state, "b")["papers"][UID]["source_integrity"] == "unavailable"


def test_readpaper_auth_and_stalled_publication_cannot_block_delivery(tmp_path, monkeypatch):
    state = seed(tmp_path)
    publishing, delivered, release = Event(), Event(), Event()

    def stall(root, *, startup):
        publishing.set()
        assert release.wait(10)

    def fetch(root):
        if publishing.wait(5):
            delivered.set()

    monkeypatch.setattr(readpaper_publication, "publish_pending", stall)
    monkeypatch.setattr(readpaper_sync, "refresh", fetch)
    monkeypatch.setattr(readpaper_sync, "status", lambda _: state)
    service = PaperFlowCoreService(tmp_path, port=0)
    service.start()
    try:
        assert delivered.wait(6)
        assert service.health()["readpaper_workers"]["publication"]["state"] == "running"
        assert "archive-audit" in service.health()["capabilities"]
        url = service.url + "/zotero/readpaper-sync?audit=arxiv%3A2601.12345"
        with pytest.raises(HTTPError) as err:
            urlopen(url, timeout=4)
        assert err.value.code == 401
        err.value.close()
        headers = {"Authorization": "Bearer " + service.token}
        with urlopen(Request(url, headers=headers), timeout=4) as response:
            result = json.load(response)
            assert result["papers"][UID]["source_integrity"] == "verified"
        with pytest.raises(HTTPError) as bad:
            urlopen(Request(url + "&audit=other", headers=headers), timeout=4)
        assert bad.value.code == 400
        bad.value.close()
    finally:
        release.set()
        service.stop()
    assert not any(t.is_alive() for t in service.readpaper_threads)


def test_reader_sql_contract_compiles_and_selects_one_synthetic_turn():
    """Exercise the JS consumer's own SELECTs on a disposable SQLite database."""
    source = (
        Path(__file__).resolve().parents[2]
        / "integrations/zotero-paperflow/src/reader-discussions.js"
    ).read_text(encoding="utf-8")
    queries = dict(re.findall(r"const (reader\w+) = \`([^\`]+)\`;", source))
    params = {
        "since": 0,
        "installed": 0,
        "pendingTimes": "[]",
        "scope": "synthetic",
        "conversation": "thread",
    }
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    try:
        db.executescript("""
            CREATE TABLE conversations(surface, scope_key, conversation_id, metadata_json);
            CREATE TABLE messages(surface, scope_key, conversation_id, created_at, position,
                                  branch_id, variant_index, content, role, data_json);
            INSERT INTO conversations VALUES ('sidepanel','synthetic','thread','{}');
            INSERT INTO messages VALUES ('sidepanel','synthetic','thread',1,0,
                '',-1,'prompt','user','{"userInput":"question"}');
            INSERT INTO messages VALUES ('sidepanel','synthetic','thread',2,1,
                '',-1,'answer','assistant','{"api":"Zotero GPT Connector","model":"test"}');
            PRAGMA query_only=ON;
        """)
        for key, column, expected in [
            ("readerHistoryScopes", "count", 1),
            ("readerHistoryTurns", "question", "question"),
        ]:
            sql = queries[key].replace("${readerCandidate}", queries["readerCandidate"])
            assert not db.execute(sql + " LIMIT 0", params).fetchall()
            (row,) = db.execute(sql, params)
            assert row[column] == expected
    finally:
        db.close()
