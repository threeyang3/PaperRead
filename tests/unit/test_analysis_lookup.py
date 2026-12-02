from __future__ import annotations

from pathlib import Path
import os

from paperflow.data.store import persist_layer_records
from paperflow.zotero.core_service import PaperFlowCoreService
from paperflow.utils import atomic_json
from paperflow.paths.service import vault_paper_record_path


def test_reader_finds_analysis_from_canonical_storage(tmp_path: Path) -> None:
    result = persist_layer_records(tmp_path, {
        "paper_uid": "arxiv:2504.16054",
        "paper_arxiv_id": "2504.16054",
        "paper_arxiv_version": 1,
        "paper_title": "Example paper",
        "system_content_hash": "abc123",
        "ai_analysis_status": "complete",
        "ai_analysis_provider": "mock",
        "ai_analysis_model": "deterministic-v1",
        "ai_analysis_profile": "full_analysis",
        "ai_summary_short": "Persisted explanation",
    })
    assert "/2504.16054/" in result["ai"]
    service = PaperFlowCoreService(tmp_path, port=0)
    summary = service._analysis_summary("arxiv:2504.16054")
    assert summary["status"] == "complete"
    assert summary["summary"]["ai_summary_short"] == "Persisted explanation"

    aggregate = {"paper_uid": "arxiv:2504.16054", "layer_paths": result}
    atomic_json(vault_paper_record_path(tmp_path, aggregate["paper_uid"]), aggregate)
    later_file = (tmp_path / result["ai"]).with_name("restored-older-answer.json")
    atomic_json(later_file, {"paper_uid": aggregate["paper_uid"], "status": "complete",
                             "identity": {"provider": "old", "model": "old"}})
    os.utime(later_file, (2000000000, 2000000000))
    assert service._analysis_summary(aggregate["paper_uid"])["model"] == "deterministic-v1"
    (tmp_path / result["ai"]).unlink()
    assert service._analysis_summary(aggregate["paper_uid"])["status"] == "analysis-unavailable"
