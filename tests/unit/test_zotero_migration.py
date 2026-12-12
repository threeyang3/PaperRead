from __future__ import annotations

import json
from pathlib import Path

from paperflow.zotero.migration import ingest_plugin_results, plan_migration, verify_migration


def _workspace(tmp_path: Path) -> None:
    record_dir = tmp_path / ".paperflow/data/papers"
    record_dir.mkdir(parents=True)
    pdf = tmp_path / "80 Attachments/Papers/2025/p.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"pdf")
    (record_dir / "arxiv_2504.16054.json").write_text(
        json.dumps(
            {
                "paper_uid": "arxiv:2504.16054",
                "paper_arxiv_id": "2504.16054",
                "paper_title": "π0.5",
                "paper_pdf_path": "80 Attachments/Papers/2025/p.pdf",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_plan_contains_pdf_hash_and_never_writes_mapping(tmp_path: Path) -> None:
    _workspace(tmp_path)
    plan = plan_migration(
        tmp_path,
        [{"key": "ABCD1234", "data": {"title": "π0.5", "extra": "arXiv:2504.16054"}}],
    )
    item = plan["papers"][0]
    assert item["item_action"] == "reuse"
    assert item["attachment"]["sha256"]
    assert not (tmp_path / ".paperflow/data/connectors/zotero/mappings").exists()


def test_ingest_results_and_verify(tmp_path: Path) -> None:
    result = ingest_plugin_results(
        tmp_path,
        {"items": [{"paper_uid": "arxiv:2504.16054", "item_key": "ABCD1234", "library_id": 1}]},
    )
    assert result["status"] == "applied"
    verified = verify_migration(tmp_path)
    assert verified == {"ok": True, "checked": 1, "valid": 1, "issues": []}


def test_ingest_rejects_invalid_attachment_hash(tmp_path: Path) -> None:
    result = ingest_plugin_results(
        tmp_path,
        {"items": [{
            "paper_uid": "arxiv:2504.16054",
            "item_key": "ABCD1234",
            "attachments": [{"key": "ATT00001", "mode": "stored", "sha256": "not-a-hash"}],
        }]},
    )
    assert result["status"] == "partial"
    assert result["rejected"][0]["reason"] == "invalid-attachment-fact"


def test_mapping_accepts_canonical_doi_and_preserves_colliding_uid(tmp_path: Path):
    for uid, status in [("doi:10.1000/a/b", "applied"), ("doi:10.1000/a-b", "partial"),
                        ("../../invalid", "partial")]:
        result = ingest_plugin_results(tmp_path, {"items": [{"paper_uid": uid, "item_key": "ABC"}]})
        assert result["status"] == status
    assert verify_migration(tmp_path)["valid"] == 1


def test_existing_reader_associations_survive_conflicting_and_stale_imports(tmp_path: Path):
    from paperflow.zotero.core_service import PaperFlowCoreService
    from paperflow.zotero.mapping_index import diagnose_mapping_index, index_path

    service = PaperFlowCoreService(tmp_path)
    original = {"paper_uid": "arxiv:2504.16054", "item_key": "PAPER001", "library_id": 1}
    replacements = [
        {**original, "item_key": "PAPER002"},
        {**original, "paper_uid": "arxiv:2504.16055"},
        {**original, "library_id": 2},
    ]
    result = service.migration_results({"items": [original, *replacements]})
    assert len(result["mappings"]) == 1 and len(result["rejected"]) == 3
    assert {item["reason"] for item in result["rejected"]} == {"mapping-identity-conflict"}
    assert diagnose_mapping_index(tmp_path)["ok"]
    mapping = tmp_path / result["mappings"][0]
    saved = mapping.read_bytes()
    index_path(tmp_path).write_text("broken", encoding="utf-8")
    linked = service.item_status("PAPER001")
    unlinked = service.item_status("PAPER002")
    assert linked["linked"] and linked["mapping_identity_guard"] is True
    assert not unlinked["linked"] and unlinked["mapping_identity_guard"] is True
    assert index_path(tmp_path).read_text() == "broken"
    assert not service.migration_results({"items": replacements})["mappings"]
    assert mapping.read_bytes() == saved
    assert service.migration_results({"items": [original]})["status"] == "applied"
    assert diagnose_mapping_index(tmp_path)["ok"]
