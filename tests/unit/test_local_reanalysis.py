from __future__ import annotations

import json

import pytest

from paperflow.ai.mock_adapter import MockAdapter
from paperflow.config import load_config
from paperflow.models import PaperMetadata
from paperflow.paths.service import vault_paper_record_path
from paperflow.pdf_resolver import resolve_current_pdf
from paperflow.pipeline import analyze
from paperflow.pipeline.render import render_uid
from paperflow.workspace import dump_yaml, init_workspace, install_workspace_resources, load_workspace_settings


@pytest.mark.parametrize(
    ("provenance", "expected_origin"),
    [
        ({}, "manual"),
        ({"system_import_method": "daily"}, "daily"),
        ({"system_import_method": "daily", "system_retry_context": None}, "daily"),
        (
            {
                "system_import_method": "daily",
                "system_retry_context": {"import_method": "form-flow"},
            },
            "form-flow",
        ),
    ],
)
def test_analyze_uid_uses_local_metadata_and_assets(
    tmp_path, monkeypatch, provenance, expected_origin,
) -> None:
    record_dir = tmp_path / ".paperflow/data/papers"
    record_dir.mkdir(parents=True)
    record = {
        "paper_uid": "arxiv:2406.09246",
        "paper_source": "arxiv",
        "paper_arxiv_id": "2406.09246",
        "paper_arxiv_version": 1,
        "paper_title": "OpenVLA",
        "paper_authors": ["Moo Jin Kim"],
        "paper_first_author": "Moo Jin Kim",
        "paper_year": 2024,
        "paper_pdf_url": "https://arxiv.org/pdf/2406.09246",
        "paper_abs_url": "https://arxiv.org/abs/2406.09246",
        "system_status": "failed",
        "ai_analysis_status": "failed",
        **provenance,
    }
    (record_dir / "arxiv_2406.09246.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
    captured = {}

    def fake_import(cfg, value, **kwargs):
        captured.update({"value": value, **kwargs})
        return {"status": "updated"}

    monkeypatch.setattr(analyze, "import_paper", fake_import)
    cfg = type("Config", (), {"root": tmp_path})()

    assert analyze.analyze_uid(cfg, "arxiv:2406.09246") == {
        "status": "updated"
    }
    assert captured["value"] == record["paper_abs_url"]
    assert isinstance(captured["metadata_override"], PaperMetadata)
    assert captured["reuse_local_assets"] is True
    assert captured["force"] is True
    assert captured["import_method"] == expected_origin


def test_doi_reanalysis_uses_requested_profile_model_and_named_fallback(tmp_path, monkeypatch):
    uid = "doi:10.1234/workflow"
    init_workspace(tmp_path)
    install_workspace_resources(tmp_path, load_workspace_settings(tmp_path)[1])
    dump_yaml(tmp_path / ".paperflow/workspace.local.yaml", {
        "ai": {
            "providers": {"openai-api": {"model": "provider-default"}},
            "profiles": {
                "full_analysis": {"provider": "openai-api", "model": "full-default"},
                "requested": {
                    "provider": "openai-api", "model": "profile-model",
                    "fallback_profile": "named_fallback", "timeout_seconds": 77,
                },
                "named_fallback": {
                    "provider": "openai-api", "model": "fallback-model", "timeout_seconds": 33,
                },
            },
        },
    })
    pdf = tmp_path / "Test Library/workflow.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(b"%PDF-1.4\nsynthetic fixture\n%%EOF\n")
    pdf.with_name("v1.pdf").write_bytes(b"%PDF-1.4\nnoncanonical copy\n%%EOF\n")
    pdf.with_name("voice-notes.pdf").write_bytes(b"not a paper version")
    record_path = vault_paper_record_path(tmp_path, uid)
    record_path.parent.mkdir(parents=True, exist_ok=True)
    metadata = PaperMetadata(
        paper_uid=uid, paper_source="doi", paper_doi="10.1234/workflow",
        paper_title="Workflow proof", paper_abs_url="https://doi.org/10.1234/workflow",
    )
    record_path.write_text(json.dumps({
        **metadata.model_dump(mode="json"),
        "paper_pdf_path": pdf.relative_to(tmp_path).as_posix(),
    }), encoding="utf-8")
    text_path = tmp_path / ".paperflow/cache/doi_10.1234_workflow.txt"
    text_path.parent.mkdir(parents=True, exist_ok=True)
    text_path.write_text("Workflow proof extracted text", encoding="utf-8")
    response = MockAdapter().analyze(metadata, text_path).model_dump(mode="json")
    calls: list[tuple[str, int]] = []

    def fake_chat(*, model, timeout, **kwargs):
        calls.append((model, timeout))
        if model == "failing-job-model":
            raise RuntimeError("synthetic primary provider failure")
        return response

    monkeypatch.setattr("paperflow.ai.openai_compatible_adapter.chat_json", fake_chat)
    cfg = load_config(tmp_path)
    fallback = analyze.analyze_uid(
        cfg, uid, analysis_profile="requested", analysis_model="failing-job-model",
    )["record"]
    assert calls == [("failing-job-model", 77), ("failing-job-model", 77), ("fallback-model", 33)]
    assert fallback["ai_analysis_profile"] == "named_fallback"
    assert fallback["ai_analysis_model"] == "fallback-model"
    assert resolve_current_pdf(tmp_path, uid, fallback).path == pdf
    assert render_uid(cfg, uid).is_file()

    def analyze_again():
        return analyze.analyze_uid(
            cfg, uid, analysis_profile="requested", analysis_model="successful-job-model",
        )["record"]

    completed = analyze_again()
    repeated = analyze_again()
    assert calls[3:] == [("successful-job-model", 77)]
    assert completed["ai_analysis_profile"] == "requested"
    assert completed["ai_analysis_model"] == "successful-job-model"
    assert completed["layer_paths"]["ai"] == repeated["layer_paths"]["ai"]
