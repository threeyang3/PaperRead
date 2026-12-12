from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from typer.testing import CliRunner

from paperflow.ai.mock_adapter import MockAdapter
from paperflow.ai.web_exchange import prepare_zotero_prompt
from paperflow.application import PaperApplicationService
from paperflow.cli import app
from paperflow.data.records import AnalysisIdentity
from paperflow.data.user_store import merge_and_save_user_record
from paperflow.models import PaperMetadata
from paperflow.obsidian.artifacts import hub_links
from paperflow.obsidian.frontmatter import read_note, write_note
from paperflow.reading import nested_discussion_answer
from paperflow.template_sets import TemplateSetManager
from paperflow.utils import atomic_json, sha256_bytes
from paperflow.validation import validate_all
from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings
from paperflow.zotero.core_service import PaperFlowCoreService


def _vault(root: Path, metadata: PaperMetadata, data: bytes) -> PaperFlowCoreService:
    init_workspace(root)
    install_workspace_resources(root, load_workspace_settings(root)[1])
    core = PaperFlowCoreService(root, port=0)
    core.import_paper(metadata.model_dump(mode="json"))
    core.stage_pdf_chunk(
        metadata.paper_uid,
        data,
        offset="0",
        total=str(len(data)),
        expected_sha256=sha256_bytes(data),
        filename="selected.pdf",
    )
    return core


def test_portable_web_result_crosses_workspaces_without_any_browser(tmp_path: Path) -> None:
    uid = "arxiv:2606.00123"
    metadata = PaperMetadata(
        paper_uid=uid,
        paper_arxiv_id="2606.00123",
        paper_year=2026,
        paper_title="Selected PDF for the portable analysis protocol",
        paper_abs_url="https://arxiv.org/abs/2606.00123v1",
        paper_pdf_url="https://arxiv.org/pdf/2606.00123v1",
    )
    with pymupdf.open() as document:
        document.new_page().insert_text((42, 52), "A public test fixture")
        pdf = document.tobytes()
    producer = tmp_path / "producer"
    consumer = tmp_path / "consumer"
    _vault(producer, metadata, pdf)
    reader = _vault(consumer, metadata, pdf)
    service = PaperApplicationService(consumer)
    prior = service.analyze(uid, provider="mock").artifacts["record"]
    previous_ai = consumer / prior["layer_paths"]["ai"]
    previous_ai_bytes = previous_ai.read_bytes()
    raw = consumer / prior["layer_paths"]["raw"]
    raw_bytes = raw.read_bytes()
    merge_and_save_user_record(consumer, prior, {"user_added_tags": ["mine"]})
    hub = consumer / prior["note_path"]
    fields, body = read_note(hub)
    fields["user_rating"] = 4
    private_note = r"Keep this equation $\pi(a|s)$, a literal \1 and C:\Users\me."
    body = body.replace("<!-- USER_NOTES_START -->", f"<!-- USER_NOTES_START -->\n{private_note}")
    write_note(hub, fields, body)

    runner = CliRunner()
    command = ["paper", "analyze", uid]
    prepared = runner.invoke(
        app, [*command, "--web-prepare", "gemini-web", "--vault", str(producer)]
    )
    assert prepared.exit_code != 0
    assert not list((producer / ".paperflow/runtime/staging").rglob("prompt.txt"))

    native = prepare_zotero_prompt(producer, uid, "chatgpt-web", sha256_bytes(pdf))
    assert native["producer"] == "gpt-pro" and native["pdf_sha256"] in native["prompt"]
    for marker in (
        "web exchange instructions v7",
        "仅依据全文文本",
        "OCR 待核",
        "页码待核",
        "second half of the paper",
        "Never reconstruct a figure",
        "### 全文速览与核心定位",
        "### 方法核心分析",
        "### 核心配图导读",
        "未报告",
        "like-for-like",
        "Send the envelope in one fenced `json` code block.",
    ):
        assert marker in native["prompt"]
    assert not list((producer / ".paperflow/runtime/staging").rglob("paper.pdf"))
    with pytest.raises(ValueError, match="PDF"):
        prepare_zotero_prompt(producer, uid, "deepseek-web", "0" * 64)
    handoff = json.loads((producer / ".paperflow/runtime/gpt-pro-handoff.json").read_bytes())
    assert handoff == {key: value for key, value in native.items() if key != "prompt"}
    assert (
        handoff["pdf_sha256"] == sha256_bytes(pdf)
        and handoff["source_version"] == native["source_version"]
    )

    analysis = MockAdapter().analyze(metadata, tmp_path / "unused").model_dump(mode="json")
    checkout = tmp_path / "checkout"
    paper_dir = checkout / "papers" / "example"
    result_path = paper_dir / "notes" / "paperflow"
    atomic_json(paper_dir / "metadata.json", {"id": uid})
    atomic_json(
        checkout / "catalog.json",
        {
            "schema_version": 1,
            "papers": [{"paper_uid": uid, "metadata_path": "papers/example/metadata.json"}],
        },
    )
    submit = [*command, "--vault", str(consumer), "--web-result"]
    for provider, model in (
        ("gemini-web", "Gemini test model"),
        ("deepseek-web", "DeepSeek test model"),
        ("chatgpt-web", "GPT test model"),
    ):
        use_plugin = provider != "gemini-web"
        delivery_args = ["--gpt-pro"] if use_plugin else []
        prepared = runner.invoke(
            app,
            [
                *command,
                "--vault",
                str(producer),
                "--web-prepare",
                provider,
                "--allow-pdf-upload",
                *delivery_args,
            ],
        )
        assert prepared.exit_code == 0, prepared.output or repr(prepared.exception)
        request = json.loads(prepared.stdout)
        assert Path(request["pdf_path"]).read_bytes() == pdf
        prompt = Path(request["prompt_path"]).read_text(encoding="utf-8")
        fixed = json.loads(prompt.split("Fixed envelope fields:\n", 1)[1].split("\n\n", 1)[0])
        assert fixed.get("producer") == ("gpt-pro" if use_plugin else None)
        assert "fenced `json` code block" in prompt
        assert provider in prompt and request["pdf_sha256"] in prompt and uid in prompt
        assert private_note not in prompt and str(producer) not in prompt
        assert "paper-analysis.schema.json" not in prompt  # schema inlined
        envelope = {
            key: request[key]
            for key in (
                "protocol",
                "paper_uid",
                "source_version",
                "pdf_sha256",
                "prompt_version",
                "provider",
            )
        } | {
            "model": model,
            "producer": "gpt-pro",
            "analyzed_at": "2026-11-30T11:12:13+08:00",
            "analysis": analysis,
        }
        path = result_path / f"{provider}.json"
        atomic_json(path, envelope)
        direct = runner.invoke(
            app, ["paper", "import-web-result", "--vault", str(consumer), "--", str(path)]
        )
        assert direct.exit_code == 0, direct.output or repr(direct.exception)
        assert json.loads(direct.stdout)["paper_uid"] == uid
        assert json.loads(direct.stdout)["model"] == model
        result = runner.invoke(
            app,
            [
                "readpaper",
                "import-analysis",
                uid,
                "--provider",
                provider,
                "--repository",
                str(checkout),
                "--vault",
                str(consumer),
            ],
        )
        assert result.exit_code == 0, result.output or repr(result.exception)
        assert json.loads(result.stdout)["analysis_reused"] is True
        record = json.loads(result.stdout)["record"]
        immutable = consumer / record["layer_paths"]["ai"]
        original = immutable.read_bytes()
        saved = json.loads(original)
        assert saved["identity"]["provider"] == provider
        assert saved["identity"]["model"] == model
        assert saved["identity"]["source_content_hash"] == sha256_bytes(pdf)
        assert saved["identity"]["result_sha256"] == record["web_result_sha256"]
        assert saved["analyzed_at"] == "2026-11-30T03:12:13+00:00"
        assert (
            saved["publisher"] == "gpt-pro"
            and saved["analysis"]["sections"] == analysis["sections"]
        )
        assert record["user_rating"] == 4 and "mine" in record["user_added_tags"]
        assert model in reader.ai_markdown(uid)["content"]
        assert read_note(hub)[0]["ai_analysis_model"] == model and private_note in read_note(hub)[1]
        assert previous_ai.read_bytes() == previous_ai_bytes and raw.read_bytes() == raw_bytes

        # Reformatting a checked-out JSON file must not create an AI revision.
        path.write_text(json.dumps(envelope, sort_keys=True), encoding="utf-8")
        repeated = runner.invoke(app, [*submit, str(path)])
        assert repeated.exit_code == 0, repeated.output or repr(repeated.exception)
        assert json.loads(repeated.stdout)["analysis_reused"] is True
        assert immutable.read_bytes() == original
        changed = {**analysis, "ai_summary_short": "A corrected reading from the same model."}
        atomic_json(path, {**envelope, "analysis": changed})
        revised = service.import_web_result(uid, path).artifacts["record"]
        assert revised["ai_summary_short"] == changed["ai_summary_short"]
        assert revised["layer_paths"]["ai"] != record["layer_paths"]["ai"]
        assert immutable.read_bytes() == original

    assert not list((consumer / ".paperflow/runtime/staging").rglob("prompt.txt"))
    untouched = {p: p.read_bytes() for p in (hub, consumer / record["json_path"], previous_ai)}
    with pytest.raises(ValueError, match="provider"):
        service.import_web_result(uid, path, expected_provider="gemini-web")
    invalid_packets: list[dict[str, Any]] = [
        {"pdf_sha256": "a" * 64},
        {"paper_uid": "arxiv:2504.16054"},
        {"source_version": 3},
        {"model": "未知"},
        {"provider": "mock"},
        {"protocol": "paperflow.web-analysis.v2"},
        {"analyzed_at": "2026-11-30T11:12:13"},
        {"analysis": {"summary": "partial"}},
        {"analysis": {**analysis, "ai_analysis_status": "pending"}},
        {"user_rating": 1},
    ]
    for change in invalid_packets:
        atomic_json(path, {**envelope, **change})
        with pytest.raises(ValueError):
            service.import_web_result(uid, path)
        rejected = runner.invoke(
            app, ["paper", "import-web-result", "--vault", str(consumer), str(path)]
        )
        assert rejected.exit_code != 0
        assert all(p.read_bytes() == data for p, data in untouched.items())

    # A producer cannot bypass an additional local requirement by passing the wire schema.
    local_schema_path = consumer / ".paperflow/schemas/paper-analysis.schema.json"
    local_schema = json.loads(local_schema_path.read_bytes())
    local_schema["properties"]["ai_summary_short"]["maxLength"] = 1
    atomic_json(local_schema_path, local_schema)
    atomic_json(path, envelope)
    with pytest.raises(ValueError, match="Local Workspace analysis schema"):
        service.import_web_result(uid, path)
    assert all(p.read_bytes() == data for p, data in untouched.items())


@pytest.mark.parametrize("template_set", ["academic-zh", "academic-en"])
def test_first_discussions_render_before_full_analysis(tmp_path: Path, template_set: str) -> None:
    metadata = PaperMetadata(
        paper_uid="arxiv:2606.00123",
        paper_arxiv_id="2606.00123",
        paper_title="Follow-up before full analysis",
        paper_year=2026,
        paper_abs_url="https://arxiv.org/abs/2606.00123v1",
        paper_pdf_url="https://arxiv.org/pdf/2606.00123v1",
    )
    with pymupdf.open() as doc:
        doc.new_page().insert_text((50, 50), "Experimental setup")
        pdf = doc.tobytes()
    init_workspace(tmp_path)
    _, settings = load_workspace_settings(tmp_path)
    install_workspace_resources(tmp_path, settings)
    TemplateSetManager(tmp_path).use(template_set)
    core = PaperFlowCoreService(tmp_path, port=0)
    snapshot = metadata.model_dump(mode="json", exclude={"paper_categories"})
    imported = core.import_paper(snapshot)
    paper = core.paper(metadata.paper_uid)["paper"]
    hub = tmp_path / paper["note_path"]
    links = hub_links(tmp_path, settings, paper)
    user_note = tmp_path / links["user_note"]
    assert user_note.is_file()
    user_note.write_text(user_note.read_text() + "\nPrivate observations\n")

    def check_hub(*, has_analysis: bool) -> None:
        fields, body = read_note(hub)
        assert validate_all(tmp_path) == []
        assert fields["paper_categories"] == []
        assert links["user_note"].removesuffix(".md") in body
        assert "Private observations" in user_note.read_text()
        assert links["annotations"].removesuffix(".md") in body
        assert (tmp_path / links["ai_analysis"]).is_file() == has_analysis
        assert (links["ai_analysis"].removesuffix(".md") in body) == has_analysis
        assert "[[]]" not in body

    check_hub(has_analysis=False)
    assert paper["paper_categories"] == []
    # Installed 1.7.6 templates can retain an unconditional AI link.
    folder = tmp_path / "90 System/Templates/sets" / template_set
    template = folder / "Paper Hub.md"
    old = template.read_text(encoding="utf-8").splitlines(keepends=True)
    template.write_text(
        "".join(
            line.replace("{% if links.ai_analysis %}", "").replace("{% endif %}", "")
            if "{% if links.ai_analysis %}" in line
            else line
            for line in old
        ),
        encoding="utf-8",
    )
    # Legacy snapshots may be projected again without another metadata import.
    del paper["paper_categories"]
    atomic_json(tmp_path / imported["path"], paper)
    core.stage_pdf_chunk(
        metadata.paper_uid,
        pdf,
        offset="0",
        total=str(len(pdf)),
        expected_sha256=sha256_bytes(pdf),
        filename="selected.pdf",
    )
    check_hub(has_analysis=False)
    analyses = tmp_path / "20 AI Analyses"
    assert not list(analyses.rglob("*.md"))
    for provider in ("chatgpt-web", "gemini-web"):
        packet = {
            "protocol": "paperflow.discussion.v1",
            "paper_uid": metadata.paper_uid,
            "pdf_sha256": sha256_bytes(pdf),
            "source_version": 1,
            "provider": provider,
            "producer": "gpt-pro",
            "model": "Fixture model",
            "discussed_at": "2026-12-05T12:00:00+08:00",
            "section": "experiments",
            "question": "How was the experiment designed?\n",
            "answer": f"## Experimental setup\n\nFixture answer for {provider}.",
        }
        reply = json.dumps(packet).encode()
        result = core.import_gpt_pro_reply(metadata.paper_uid, reply, [])
        assert not result["discussion_reused"]
        check_hub(has_analysis=True)
        log = tmp_path / result["dialogue_path"]
        expected = log.read_text()
        assert f"#{packet['answer']}" in expected
        if provider == "chatgpt-web":
            legacy = expected.replace(f"#{packet['answer']}", packet["answer"])
            log.write_text(legacy.replace("designed?**", "designed?\n**"))
        assert core.import_gpt_pro_reply(metadata.paper_uid, reply, [])["discussion_reused"]
        assert log.read_text() == expected
        archived = [json.loads(p.read_bytes()) for p in (log.parent / "turns").glob("*.json")]
        assert any(
            t["answer"] == packet["answer"] and t["question"] == packet["question"]
            for t in archived
        )
    (analysis,) = analyses.rglob("*.md")
    properties, body = read_note(analysis)
    experiments = body.split("## 实验设计\n", 1)[1].split("\n## ", 1)[0]
    dialogue = (tmp_path / result["dialogue_path"]).read_text()
    for provider in ("chatgpt-web", "gemini-web"):
        answer = f"### Experimental setup\n\nFixture answer for {provider}."
        assert experiments.count(answer) == dialogue.count(answer) == 1
    assert "研究质量判断" not in body
    assert "ai_overall_score" not in properties


def test_discussion_subheadings_preserve_source_and_fenced_code() -> None:
    source = (
        "Platform\n========\n\n## Robot setup\n\n###### Detail\n"
        "\n```markdown\n# Literal example\n```\n\n> ## Quoted heading\n"
    )
    projected = (
        "### Platform\n\n#### Robot setup\n\n###### Detail\n"
        "\n```markdown\n# Literal example\n```\n\n> ## Quoted heading\n"
    )
    turn = {"answer": source}
    assert nested_discussion_answer(turn) == projected
    assert turn["answer"] == source


def test_gpt_pro_review_is_projected_without_altering_ai_or_user_data(tmp_path: Path):
    uid = "arxiv:2606.00123"
    metadata = PaperMetadata(paper_uid=uid, paper_arxiv_id="2606.00123", paper_title="Evidence")
    with pymupdf.open() as document:
        document.new_page().insert_text((42, 52), "Figure 1. Architecture")
        document.new_page().insert_text((42, 52), "Table 2. Accuracy reached 85.5%.")
        pdf = document.tobytes()
    core = _vault(tmp_path, metadata, pdf)
    key = "ABCD1234"
    core.migration_results({"items": [{"paper_uid": uid, "item_key": key}]})
    analysis = MockAdapter().analyze(metadata, tmp_path / "unused").model_dump(mode="json")
    analysis["sections"]["results"] = "表 2，第 2 页，准确率为 95.5%。"
    packet = {
        "protocol": "paperflow.web-analysis.v1",
        "paper_uid": uid,
        "source_version": 1,
        "pdf_sha256": sha256_bytes(pdf),
        "prompt_version": "paper-analysis-v3",
        "producer": "gpt-pro",
        "provider": "chatgpt-web",
        "model": "Fixture",
        "analyzed_at": "2026-12-05T12:00:00+08:00",
        "analysis": analysis,
    }
    service = PaperApplicationService(tmp_path)
    record = service.import_web_result(uid, packet).artifacts["record"]
    receipt = core.import_gpt_pro_reply(uid, json.dumps(packet).encode(), [])
    assert receipt["analysis_reused"] is True
    assert receipt["web_result_sha256"] == record["web_result_sha256"]
    for field in ("paper_uid", "provider", "producer", "source_version", "pdf_sha256"):
        assert receipt[field] == packet[field]
    report = core.item_workspace(key)["reading_status"]["review"]
    assert report["status"] == "needs_review"
    assert "95.5%" in report["suggestion"]
    (table_check,) = report["supplements"]
    assert table_check["label"] == "表 2" and table_check["page"] == 2
    links = hub_links(tmp_path, load_workspace_settings(tmp_path)[1], record)
    for projection in (
        read_note(tmp_path / record["note_path"])[1],
        read_note(tmp_path / links["ai_analysis"])[1],
        core.ai_markdown(uid)["content"],
    ):
        assert "PDF 证据待复核" in projection and "#page=2" in projection
        assert table_check["question"] in projection
    original = tmp_path / record["layer_paths"]["ai"]
    saved = original.read_bytes()
    assert json.loads(saved)["analysis"]["sections"] == analysis["sections"]
    assert "review" not in json.loads(saved)
    user_note = tmp_path / links["user_note"]
    user_note.write_text(user_note.read_text() + "\nprivate observation\n")
    analysis["sections"]["results"] = "表 2，第 2 页，准确率为 85.5%。"
    service.import_web_result(uid, packet)
    assert core.item_workspace(key)["reading_status"]["review"]["status"] == "matched"
    assert "PDF 文字抽查相符" in core.ai_markdown(uid)["content"]
    assert original.read_bytes() == saved
    assert "private observation" in user_note.read_text()


def test_pre_exchange_ai_identity_and_immutable_path_are_stable() -> None:
    previous_format = {
        "provider": "chatgpt-web",
        "model": "test",
        "profile": "web_analysis",
        "prompt_version": "paper-analysis-v3",
        "source_content_hash": "a" * 64,
        "analysis_schema_version": 1,
    }
    serialized = json.dumps(previous_format, sort_keys=True, separators=(",", ":")).encode()
    identity = AnalysisIdentity.model_validate(previous_format)
    assert identity.model_dump(mode="json") == previous_format
    assert identity.analysis_id == sha256_bytes(serialized)[:24]


def test_zotero_clipboard_wrappers_and_ambiguous_blocks():
    from paperflow.ai.web_exchange import parse_web_packet

    packet = {"protocol": "paperflow.discussion.v1", "answer": "结果"}
    raw = json.dumps(packet)
    fenced = f"```json\r\n{raw}\r\n```"
    for body in (raw, fenced, "JSON\n\n" + fenced, "补充说明\n" + fenced):
        assert parse_web_packet(body.encode()) == packet
    for body in ("plain text", "{broken", f"{fenced}\n{fenced}", "```json\n{}\n```"):
        with pytest.raises(ValueError):
            parse_web_packet(body.encode())
