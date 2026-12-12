from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from paperflow.utils import atomic_json
from paperflow.zotero.core_service import PaperFlowCoreService

UID = "arxiv:2607.00001"
ITEM = "ABCD1234"
PDF = b"%PDF-1.7\nfixture\n%%EOF"
DIGEST = hashlib.sha256(PDF).hexdigest()
REMOTE = "https://example.invalid/owner/ReadPaper.git"


def _paper(root: Path, *, standalone: bool = False, **updates) -> Path:
    data = root / ("data" if standalone else ".paperflow/data")
    atomic_json(
        data / "connectors/zotero/mappings/paper.json",
        {"paper_uid": UID, "zotero": {"item_key": ITEM}},
    )
    path = data / "papers/arxiv_2607.00001.json"
    atomic_json(
        path,
        {
            "paper_uid": UID,
            "paper_arxiv_version": 2,
            "paper_pdf_path": "attachments/v2.pdf",
            "system_content_hash": DIGEST,
            **updates,
        },
    )
    return path


def _publication(root: Path, *, enabled: bool = True) -> Path:
    atomic_json(
        root / ".paperflow/runtime/readpaper-publication.json",
        {"enabled": enabled, "remote": REMOTE, "repository": "/private/checkout"},
    )
    return (
        root
        / ".paperflow/state/readpaper-publication"
        / hashlib.sha256(REMOTE.encode()).hexdigest()
    )


def test_reading_status_combines_analysis_discussions_and_publication_without_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = PaperFlowCoreService(tmp_path)
    folder = _publication(tmp_path)
    unlinked = service.item_workspace(ITEM)
    assert not unlinked["linked"] and unlinked["reading_status"]["publication_enabled"]
    analysis = ".paperflow/data/ai/full_analysis/2607.00001/v2/selected.json"
    _paper(tmp_path, ai_analysis_status="complete", layer_paths={"ai": analysis})
    atomic_json(
        tmp_path / analysis,
        {
            "paper_uid": UID,
            "status": "complete",
            "identity": {"source_content_hash": DIGEST},
            "analysis": {"ai_summary_short": "Public summary"},
        },
    )
    pdf = tmp_path / "attachments/v2.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(PDF)
    atomic_json(
        tmp_path / ".paperflow/runtime/gpt-pro-handoff.json",
        {"paper_uid": UID, "provider": "chatgpt-web"},
    )
    turns = pdf.with_suffix(".reading") / "turns"
    for letter, overrides in (
        ("a", {}),
        ("b", {"paper_uid": "another"}),
        ("c", {"source_version": 1}),
        ("d", {"pdf_sha256": "f" * 64}),
        ("e", {"id": "a" * 64}),
    ):
        entry = {
            "id": letter * 64,
            "paper_uid": UID,
            "source_version": 2,
            "pdf_sha256": DIGEST,
            "answer": "private answer",
            **overrides,
        }
        atomic_json(turns / f"{letter * 64}.json", entry)
        if letter in "abc":
            atomic_json(
                folder / "pending" / f"{letter * 64}.json",
                {
                    "id": entry["id"],
                    "paper_uid": entry["paper_uid"],
                    "source_version": entry["source_version"],
                    "error": "/private/error" if letter == "c" else "",
                },
            )
    (turns / f"{'f' * 64}.json").write_text("{broken", encoding="utf-8")
    atomic_json(
        folder / "last-result.json",
        {
            "paper_uid": "another",
            "id": "b" * 64,
            "commit": "1" * 40,
        },
    )
    expected = {
        "analysis_status": "complete",
        "discussion_count": 1,
        "pdf_ready": True,
        "handoff_prepared": True,
        "publication_enabled": True,
        "publication_pending": 2,
        "publication_failed": True,
        "publication_last_success": False,
        "review": None,
    }
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    monkeypatch.setattr(
        "paperflow.zotero.core_service.sha256_file", lambda *_: pytest.fail("PDF hash")
    )
    for _ in range(2):
        workspace = service.item_workspace(ITEM)
        assert workspace["analysis"]["summary"]["ai_summary_short"] == "Public summary"
        assert workspace["reading_status"] == expected
        assert "private" not in json.dumps(workspace)
    assert before == {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}

    (folder / "pending" / f"{'c' * 64}.json").unlink()
    atomic_json(
        folder / "last-result.json",
        {
            "paper_uid": UID,
            "id": "c" * 64,
            "commit": "2" * 40,
        },
    )
    _publication(tmp_path, enabled=False)
    assert service.item_workspace(ITEM)["reading_status"] == {
        **expected,
        "publication_enabled": False,
        "publication_pending": 1,
        "publication_failed": False,
        "publication_last_success": True,
    }
    atomic_json(
        folder / "last-result.json",
        {
            "paper_uid": UID,
            "id": "a" * 64,
            "error": "/private/error",
        },
    )
    latest = service.item_workspace(ITEM)["reading_status"]
    assert latest["publication_failed"] and not latest["publication_last_success"]


@pytest.mark.parametrize(
    "state,expected",
    [
        ("queued", "pending"),
        ("running", "running"),
        ("interrupted", "failed"),
        ("failed", "failed"),
        ("completed", "pending"),
    ],
)
def test_reading_status_uses_only_matching_analysis_jobs(
    tmp_path: Path, state: str, expected: str
) -> None:
    _paper(tmp_path, ai_analysis_status="pending")
    atomic_json(
        tmp_path / ".paperflow/runtime/gpt-pro-handoff.json",
        {
            "paper_uid": "another-paper",
            "provider": "chatgpt-web",
        },
    )
    for index, overrides in enumerate(
        (
            {"status": state},
            {"paper_uid": "another"},
            {"kind": "render"},
            {"source_content_hash": "stale"},
        )
    ):
        job = {
            "job_id": f"job-{index}",
            "kind": "analysis",
            "paper_uid": UID,
            "source_content_hash": DIGEST,
            "updated_at": str(index),
            "status": "running",
            **overrides,
        }
        atomic_json(tmp_path / ".paperflow/state/jobs" / f"job-{index}.json", job)
    status = PaperFlowCoreService(tmp_path).item_workspace(ITEM)["reading_status"]
    assert status["analysis_status"] == expected
    assert not status["handoff_prepared"] and not status["pdf_ready"]


def test_reading_status_ignores_stale_analysis_and_an_escaping_pdf(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    (tmp_path / "outside.pdf").write_bytes(PDF)
    relative = ".paperflow/data/ai/full_analysis/2607.00001/v1/selected.json"
    _paper(
        root,
        ai_analysis_status="complete",
        paper_pdf_path="../outside.pdf",
        layer_paths={"ai": relative},
    )
    atomic_json(
        root / relative,
        {
            "paper_uid": UID,
            "status": "complete",
            "identity": {"source_content_hash": "stale"},
        },
    )
    status = PaperFlowCoreService(root).item_workspace(ITEM)["reading_status"]
    assert status["analysis_status"] == "failed"
    assert not status["pdf_ready"]


def test_reading_status_standalone_legacy_aggregate_is_read_only(tmp_path: Path) -> None:
    _paper(tmp_path, standalone=True, ai_analysis_status="complete")
    status = PaperFlowCoreService(tmp_path).item_workspace(ITEM)["reading_status"]
    assert status["analysis_status"] == "complete"
    assert not status["publication_enabled"] and not status["publication_last_success"]
    assert not (tmp_path / ".paperflow").exists()
    assert not (tmp_path / "data/connectors/zotero/mapping-index.json").exists()


def test_unknown_publication_setting_does_not_promise_privacy(tmp_path: Path) -> None:
    service = PaperFlowCoreService(tmp_path)
    assert service.item_workspace(ITEM)["reading_status"]["publication_enabled"] is False
    settings = tmp_path / ".paperflow/runtime/readpaper-publication.json"
    settings.parent.mkdir(parents=True)
    settings.write_text("{broken", encoding="utf-8")
    assert service.item_workspace(ITEM)["reading_status"]["publication_enabled"] is None
    assert settings.read_text(encoding="utf-8") == "{broken"


def test_reader_ignores_newer_legacy_files_for_wrong_revision_or_digest(tmp_path: Path):
    import os

    _paper(tmp_path)
    service = PaperFlowCoreService(tmp_path)
    folder = tmp_path / ".paperflow/data/ai/full_analysis/2607.00001"
    current = folder / "v2/current-analysis.json"
    sample = {
        "paper_uid": UID, "status": "complete", "identity": {"source_content_hash": DIGEST},
        "analysis": {"ai_summary_short": "Current paper"},
    }
    atomic_json(current, sample)
    os.utime(current, (1, 1))
    atomic_json(folder / "v1/prior.json", {**sample, "identity": {}})
    atomic_json(folder / "v2/stale.json", {**sample, "identity": {"source_content_hash": "old"}})
    service_status = service.item_workspace(ITEM)
    assert service_status["analysis"]["summary"] == {"ai_summary_short": "Current paper"}
    assert service_status["reading_status"]["analysis_status"] == "complete"
    current.unlink()
    assert service.item_workspace(ITEM)["reading_status"]["analysis_status"] == "pending"
    atomic_json(tmp_path / ".paperflow/runtime/gpt-pro-handoff.json", {
        "paper_uid": UID, "provider": "chatgpt-web", "source_version": 1, "pdf_sha256": DIGEST,
    })
    assert not service.item_workspace(ITEM)["reading_status"]["handoff_prepared"]


def test_reader_ignores_standalone_pointer_for_older_pdf(tmp_path: Path):
    _paper(tmp_path, standalone=True)
    path = tmp_path / "data/ai/full_analysis/arxiv_2607.00001/v1/older.json"
    atomic_json(path, {"paper_uid": UID, "status": "complete", "analysis": {"ai_summary_short": "Old text"}})
    pointer = {"analysis_path": path.relative_to(tmp_path).as_posix()}
    atomic_json(path.with_name("current.json"), pointer)
    atomic_json(path.parent.parent / "v2/current.json", pointer)
    service = PaperFlowCoreService(tmp_path)
    assert service.item_workspace(ITEM)["reading_status"]["analysis_status"] == "pending"
    assert "Old text" not in service.ai_markdown(UID)["content"]


def test_old_zotero_six_section_record_has_consistent_state_in_all_views(tmp_path: Path):
    from paperflow.config import load_config
    from paperflow.obsidian.frontmatter import read_note
    from paperflow.pipeline.render import render_uid
    from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings

    init_workspace(tmp_path)
    install_workspace_resources(tmp_path, load_workspace_settings(tmp_path)[1])
    _paper(
        tmp_path, system_import_method="zotero", paper_title="Old paper", paper_arxiv_id="2607.00001",
        note_path="10 Papers/2026/old.md",
        sections={
            "problem": "问题", "method": "方法", "contributions": ["贡献"], "experiments": "实验",
            "results": "结果", "limitations": "局限",
        },
    )
    hub = render_uid(load_config(tmp_path), UID)
    assert "完整精读" in read_note(hub)[1]
    service = PaperFlowCoreService(tmp_path)
    assert service.item_workspace(ITEM)["reading_status"]["analysis_status"] == "complete"
    assert "完整精读" in service.ai_markdown(UID)["content"]
