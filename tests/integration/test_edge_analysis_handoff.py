from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pymupdf
import pytest
from typer.testing import CliRunner

from paperflow.ai.chatgpt_web_adapter import ChatGPTWebAdapter
from paperflow.ai.edge_handoff import load_edge_reply
from paperflow.ai.mock_adapter import MockAdapter
from paperflow.application import PaperApplicationService
from paperflow.cli import app
from paperflow.data.user_store import merge_and_save_user_record
from paperflow.models import PaperMetadata
from paperflow.obsidian.frontmatter import read_note, write_note
from paperflow.pipeline.analyze import analyze_uid
from paperflow.utils import atomic_json, sha256_bytes
from paperflow.workspace import (
    init_workspace,
    install_workspace_resources,
    load_workspace_settings,
)
from paperflow.zotero.core_service import PaperFlowCoreService


def test_edge_handoff_rejects_invalid_input_and_writes_actual_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = tmp_path / "vault"
    init_workspace(vault)
    install_workspace_resources(vault, load_workspace_settings(vault)[1])
    uid = "arxiv:2606.00123"
    metadata = PaperMetadata(
        paper_uid=uid,
        paper_source="arxiv",
        paper_arxiv_id="2606.00123",
        paper_title="Edge handoff regression fixture",
        paper_year=2026,
        paper_abstract="A local robot learning paper for the browser handoff test.",
        paper_pdf_url="https://arxiv.org/pdf/2606.00123v1",
        paper_abs_url="https://arxiv.org/abs/2606.00123v1",
    )
    core = PaperFlowCoreService(vault, port=0)
    core.import_paper(metadata.model_dump(mode="json"))
    with pymupdf.open() as document:
        document.new_page().insert_text((70, 80), "PaperFlow Edge fixture")
        source_pdf = document.tobytes()
    digest = sha256_bytes(source_pdf)
    core.stage_pdf_chunk(
        uid,
        source_pdf,
        offset="0",
        total=str(len(source_pdf)),
        expected_sha256=digest,
        filename="source.pdf",
    )
    prior = PaperApplicationService(vault).analyze(uid, provider="mock").artifacts["record"]
    original_pdf = core.paper_pdf(uid).path
    unrelated_pdf = vault / "unrelated.pdf"
    unrelated_pdf.write_bytes(b"another private file in this test vault")
    record_path = vault / prior["json_path"]
    hub = vault / prior["note_path"]
    prior_ai = vault / prior["layer_paths"]["ai"]
    merge_and_save_user_record(
        vault,
        prior,
        {"user_favorite": True, "user_rating": 5, "user_added_tags": ["keep-my-tag"]},
    )
    frontmatter, body = read_note(hub)
    frontmatter.pop("user_favorite", None)
    frontmatter.pop("user_rating", None)
    frontmatter["user_added_tags"] = ["keep-my-note-added-tag"]
    frontmatter["tags"] = [*frontmatter["tags"], "keep-my-note-tag"]
    note_marker = "<!-- USER_NOTES_START -->"
    assert note_marker in body
    user_notes = "Keep my personal notes out of the browser prompt."
    write_note(hub, frontmatter, body.replace(note_marker, f"{note_marker}\n\n{user_notes}"))
    expected_unchanged = {path: path.read_bytes() for path in (record_path, hub, prior_ai)}

    def reject_dedicated_browser(*_args: object, **_kwargs: object) -> None:
        pytest.fail("An Edge handoff must not launch the dedicated browser adapter")

    monkeypatch.setattr(ChatGPTWebAdapter, "analyze", reject_dedicated_browser)
    runner = CliRunner()
    command = ["paper", "analyze", uid, "--vault", str(vault)]
    unapproved = runner.invoke(app, [*command, "--edge-prepare"])
    assert unapproved.exit_code != 0
    assert not list((vault / ".paperflow/runtime/staging").rglob("*.pdf"))

    prepared = runner.invoke(app, [*command, "--edge-prepare", "--allow-pdf-upload"])
    assert prepared.exit_code == 0, prepared.output or repr(prepared.exception)
    job = json.loads(prepared.stdout)
    pdf = vault / job["pdf_path"]
    prompt = (vault / job["prompt_path"]).read_text(encoding="utf-8")
    staging = vault / ".paperflow/runtime/staging"
    assert job["status"] == "awaiting-browser"
    assert pdf.is_relative_to(staging) and pdf != original_pdf
    assert list(staging.rglob("*.pdf")) == [pdf]
    assert pdf.read_bytes() == source_pdf
    assert job["pdf_sha256"] == digest
    assert uid in prompt
    assert user_notes not in prompt
    assert str(original_pdf) not in prompt

    capture = tmp_path / "edge-capture.json"
    analysis = (
        MockAdapter()
        .analyze(metadata, tmp_path / "unused.txt")
        .model_copy(
            update={"ai_summary_short": "Analysis from the explicitly selected browser response."},
        )
    )
    actual_model = "gpt-6-2-thinking"
    envelope = {
        "job_id": job["job_id"],
        "conversation_url": "https://chatgpt.com/c/079ba1bc-23f5-42d6-8a50-ce3a1b174334",
        "model": actual_model,
        "response": analysis.model_dump_json(),
    }
    submit = [*command, "--edge-result", str(capture)]

    atomic_json(capture, {**envelope, "model": "unknown"})
    assert runner.invoke(app, submit).exit_code != 0
    assert all(path.read_bytes() == data for path, data in expected_unchanged.items())

    atomic_json(capture, envelope)
    pdf.write_bytes(source_pdf + b"modified after preparation")
    assert runner.invoke(app, submit).exit_code != 0
    assert all(path.read_bytes() == data for path, data in expected_unchanged.items())
    pdf.write_bytes(source_pdf)

    completed = runner.invoke(app, submit)
    assert completed.exit_code == 0, completed.output or repr(completed.exception)
    assert json.loads(completed.stdout)["analysis_reused"] is False
    current = json.loads(record_path.read_text(encoding="utf-8"))
    ai_path = vault / current["layer_paths"]["ai"]
    written = json.loads(ai_path.read_text(encoding="utf-8"))
    assert current["ai_analysis_status"] == "complete"
    assert current["ai_analysis_provider"] == "chatgpt-web"
    assert current["ai_analysis_model"] == written["identity"]["model"] == actual_model
    assert written["identity"]["source_content_hash"] == digest
    assert written["analysis"]["ai_summary_short"] == analysis.ai_summary_short
    assert ai_path != prior_ai and prior_ai.read_bytes() == expected_unchanged[prior_ai]
    assert current["user_favorite"] is True
    assert current["user_rating"] == 5
    assert current["user_added_tags"] == ["keep-my-tag", "keep-my-note-added-tag"]
    final_hub, final_body = read_note(hub)
    assert final_hub["ai_analysis_model"] == actual_model
    assert "keep-my-note-tag" in final_hub["tags"]
    assert user_notes in final_body
    assert original_pdf.read_bytes() == source_pdf
    assert unrelated_pdf.read_bytes() == b"another private file in this test vault"

    written_bytes = ai_path.read_bytes()
    repeated = runner.invoke(app, submit)
    assert repeated.exit_code == 0, repeated.output or repr(repeated.exception)
    assert json.loads(repeated.stdout)["analysis_reused"] is True
    assert ai_path.read_bytes() == written_bytes

    atomic_json(capture, {**envelope, "model": "different-model"})
    assert runner.invoke(app, submit).exit_code != 0
    assert ai_path.read_bytes() == written_bytes

    # A pre-upgrade installation stored a receipt before applying its reply and
    # used an analysis identity without the output digest.
    service = PaperApplicationService(vault)
    legacy_job = service.prepare_edge(uid, allow_pdf_upload=True)
    legacy_body = analysis.model_copy(update={"ai_summary_short": "A pre-upgrade reading."})
    legacy = {**envelope, "job_id": legacy_job["job_id"], "response": legacy_body.model_dump_json()}
    legacy_file = tmp_path / "legacy-reply.json"
    atomic_json(legacy_file, legacy)
    captured, _, directory = load_edge_reply(vault, uid, legacy_file)
    atomic_json(
        directory / "receipt.json",
        {
            "conversation_url": legacy["conversation_url"],
            "model": actual_model,
            "response_sha256": sha256_bytes(legacy["response"].encode()),
        },
    )
    old = analyze_uid(
        service.config,
        uid,
        "chatgpt-web",
        analysis_model=actual_model,
        captured_web_analysis=replace(captured, result_sha256=""),
    )
    old_path = vault / old["record"]["layer_paths"]["ai"]
    assert "result_sha256" not in json.loads(old_path.read_bytes())["identity"]
    assert service.complete_edge(uid, legacy_file).artifacts["analysis_reused"] is True
    assert service.inspect(uid)["ai"]["path"] == old["record"]["layer_paths"]["ai"]

    second_job = service.prepare_edge(uid, allow_pdf_upload=True)
    revised = analysis.model_copy(
        update={"ai_summary_short": "A fresh result from the same model."}
    )
    second = {**envelope, "job_id": second_job["job_id"], "response": revised.model_dump_json()}
    second_file = tmp_path / "second-reply.json"
    atomic_json(second_file, second)
    accepted = service.complete_edge(uid, second_file).artifacts
    assert accepted["analysis_reused"] is False
    assert accepted["record"]["ai_summary_short"] == revised.ai_summary_short
    assert accepted["record"]["ai_analysis_profile"] == written["identity"]["profile"]
    second_path = vault / accepted["record"]["layer_paths"]["ai"]
    assert second_path not in (old_path, ai_path)
    assert ai_path.read_bytes() == written_bytes

    # Both new and legacy completed jobs replay without replacing a newer reading.
    atomic_json(capture, envelope)
    history = {p: p.read_bytes() for p in ai_path.parent.glob("*.json")}
    current_bytes = record_path.read_bytes()
    for previous in (legacy_file, capture, second_file):
        assert service.complete_edge(uid, previous).artifacts["analysis_reused"] is True
        assert record_path.read_bytes() == current_bytes
    assert {p: p.read_bytes() for p in ai_path.parent.glob("*.json")} == history
