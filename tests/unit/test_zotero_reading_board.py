from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from paperflow.utils import atomic_json
from paperflow.zotero.core_service import PaperFlowCoreService
from paperflow.zotero.mapping_index import index_path, mapping_root, rebuild_mapping_index

KEY = "ABCD1234"
UID = "arxiv:2610.01234"
DIGEST = "b" * 64


def _link(root: Path, key=KEY, uid=UID, library=1, **fields) -> None:
    atomic_json(
        mapping_root(root) / f"{key}.json",
        {"paper_uid": uid, "zotero": {"item_key": key, "library_id": library}},
    )
    atomic_json(
        root / ".paperflow/data/papers" / f"{uid.replace(':', '_')}.json",
        {
            "paper_uid": uid,
            "paper_arxiv_version": 2,
            "user_notes": "private note",
            "paper_title": "private title",
            "paper_pdf_path": "library/v2.pdf",
            "system_content_hash": DIGEST,
            **fields,
        },
    )


def _turn(root: Path, number: int, when: str, **overrides) -> None:
    turn_id = f"{number:064x}"
    atomic_json(
        root / "library/v2.reading/turns" / f"{turn_id}.json",
        {
            "id": turn_id,
            "paper_uid": UID,
            "source_version": 2,
            "pdf_sha256": DIGEST,
            "discussed_at": when,
            "answer": "private answer",
            **overrides,
        },
    )


def test_board_uses_only_current_version_and_no_private_text(tmp_path, monkeypatch):
    service = PaperFlowCoreService(tmp_path)
    _link(tmp_path, ai_analysis_status="complete")
    _link(tmp_path, "GROUP001", "arxiv:2610.01235", 9)
    _link(tmp_path, "LEGACY01", "arxiv:2610.01236", None)
    rebuild_mapping_index(tmp_path)
    _turn(tmp_path, 1, "2026-10-10T09:09:00+08:00")
    _turn(tmp_path, 2, "2026-10-10T22:32:00Z")
    _turn(tmp_path, 3, "2026-10-14T00:00:00Z", source_version=1)
    _turn(tmp_path, 4, "2026-10-15T00:00:00Z", pdf_sha256="a" * 64)
    (tmp_path / "library/v2.pdf").write_bytes(b"%PDF-1.7\nfixture\n")
    monkeypatch.setattr(service, "iter_job_states", lambda: pytest.fail("job scan"))
    monkeypatch.setattr(service, "item_workspace", lambda *_: pytest.fail("full workspace"))
    monkeypatch.setattr(
        "paperflow.zotero.reading_status.load_review",
        lambda *_: {
            "status": "unverified",
            "issues": [{"code": "attribution", "message": "private message"}],
            "coverage": [
                {"section": "method", "status": "missing", "question": "private question"}
            ],
        },
    )
    before = {path: path.stat().st_mtime_ns for path in tmp_path.rglob("*")}
    page = service.reading_board("1")
    assert before == {path: path.stat().st_mtime_ns for path in tmp_path.rglob("*")}
    assert "private" not in json.dumps(page)
    assert page["indexed"] and not page["next"]
    [row] = page["items"]
    assert row["item_key"] == KEY and row["paper_uid"] == UID
    assert row["needs_material"] and row["needs_review"] and row["needs_experiment_review"]
    assert row["analysis_status"] == "complete" and row["pdf_ready"]
    assert row["discussion_count"] == 2 and not row["discussion_truncated"]
    assert row["discussion_latest"] == "2026-10-11T06:32:00+08:00"


def test_board_never_repairs_index_and_paginates_links(tmp_path):
    service = PaperFlowCoreService(tmp_path)
    for i in range(34):
        _link(tmp_path, f"K{i:07}", f"arxiv:2610.{i:05}")
    assert service.reading_board("1")["indexed"] is False
    assert not index_path(tmp_path).exists()
    rebuild_mapping_index(tmp_path)
    page = service.reading_board("1", selected="K0000033")
    assert page["next"] == "K0000031"
    assert len(page["items"]) == 33 and page["items"][0]["item_key"] == "K0000033"
    last = service.reading_board("1", after=page["next"])
    assert not last["next"]
    assert [row["item_key"] for row in last["items"]] == ["K0000032", "K0000033"]
    # Ignore stale or unsafe references. Never resolve user-supplied file paths.
    index = json.loads(index_path(tmp_path).read_bytes())
    index["by_item_key"]["K0000032"] = "../K0000032.json"
    index["by_paper_uid"]["arxiv:2610.00033"] = "other.json"
    atomic_json(index_path(tmp_path), index)
    assert not service.reading_board("1", after=page["next"])["items"]


@pytest.mark.parametrize(
    "section,question,material,experiment",
    [
        ("figures", "", False, False),
        ("limitations", "check limitation", True, False),
        ("results", "check evidence", True, True),
    ],
)
def test_board_counts_only_actionable_gaps(
    tmp_path, monkeypatch, section, question, material, experiment
):
    service = PaperFlowCoreService(tmp_path)
    _link(tmp_path, ai_analysis_status="complete")
    rebuild_mapping_index(tmp_path)
    (tmp_path / "library").mkdir(exist_ok=True)
    (tmp_path / "library/v2.pdf").write_bytes(b"%PDF-1.7\nfixture\n")
    coverage = [{"section": section, "status": "unverified", "question": question}]
    monkeypatch.setattr(
        "paperflow.zotero.reading_status.load_review", lambda *_: {"coverage": coverage}
    )
    [row] = service.reading_board("1")["items"]
    assert row["needs_material"] is material
    assert row["needs_experiment_review"] is experiment
    assert row["needs_review"] is experiment


def test_board_limits_history_and_uses_active_job(tmp_path):
    service = PaperFlowCoreService(tmp_path)
    _link(tmp_path)
    rebuild_mapping_index(tmp_path)
    for i in range(70):
        _turn(tmp_path, i, "2026-12-10T23:30:00Z")
    service.active_job_id = "zotero-analysis-abc"
    atomic_json(
        tmp_path / ".paperflow/state/jobs/zotero-analysis-abc.json",
        {
            "job_id": service.active_job_id,
            "kind": "analysis",
            "paper_uid": UID,
            "status": "running",
        },
    )
    [row] = service.reading_board("1")["items"]
    assert row["analysis_status"] == "running"
    assert row["discussion_count"] == 64 and row["discussion_truncated"]
    assert not row["discussion_latest"]
    assert service.item_workspace(KEY)["reading_status"]["discussion_count"] == 70


def test_board_route_requires_auth_and_valid_keys(tmp_path):
    service = PaperFlowCoreService(tmp_path, port=0)
    _link(tmp_path)
    rebuild_mapping_index(tmp_path)
    service.start()
    try:
        endpoint = service.url + "/zotero/reading-board"
        headers = {"Authorization": "Bearer " + service.token}
        for query, code in [
            ("?library_id=1", 401),
            ("?library_id=0", 400),
            ("?library_id=1&after=../", 400),
            ("?library_id=1&library_id=2", 400),
            ("?library_id=1&selected=x", 400),
        ]:
            request = urllib.request.Request(
                endpoint + query, headers=headers if code != 401 else {}
            )
            with pytest.raises(urllib.error.HTTPError) as failed:
                urllib.request.urlopen(request, timeout=3)
            with failed.value:
                assert failed.value.code == code
        request = urllib.request.Request(
            endpoint + "?library_id=1&selected=" + KEY, headers=headers
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            assert json.load(response)["items"][0]["paper_uid"] == UID
    finally:
        service.stop()
