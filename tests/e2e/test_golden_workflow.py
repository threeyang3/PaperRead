from __future__ import annotations

import hashlib
import importlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event

import httpx
import pytest
import pymupdf
import respx
from typer.testing import CliRunner

from paperflow.cli import app
from paperflow.config import load_config
from paperflow.data.user_store import load_user_record, merge_and_save_user_record
from paperflow.database import Database
from paperflow.models import PaperMetadata
from paperflow.obsidian.frontmatter import read_note, write_note
from paperflow.paths.service import preview_record_paths, vault_paper_record_path
from paperflow.pdf_resolver import resolve_current_pdf, resolve_pdf_version
from paperflow.pipeline.daily import run_daily
from paperflow.pipeline.inbox import process_inbox
from paperflow.scheduler.core import BEIJING
from paperflow.workspace import (
    default_workspace_dict,
    dump_yaml,
    init_workspace,
    install_workspace_resources,
    load_workspace_settings,
)
from paperflow.workspace_v3 import verify_workspace_v3
from paperflow.zotero.core_service import PaperFlowCoreService


PDF_BYTES = b"%PDF-1.4\n% PaperFlow deterministic golden workflow fixture\n%%EOF\n"
USER_NOTE_TEXT = "Golden workflow user note"


def _json(result) -> dict:
    assert result.exit_code == 0, result.stdout or repr(result.exception)
    return json.loads(result.stdout)


def _uid(source: str) -> str:
    match = re.search(r"(\d{4}\.\d{5})", source)
    assert match
    return f"arxiv:{match.group(1)}"


def test_zotero_new_doi_reaches_vault_reading_workflow(tmp_path: Path) -> None:
    uid = "doi:10.1000/full-workflow"
    init_workspace(tmp_path, overrides={
        "ai": {
            "providers": {"mock": {"model": "provider-default"}},
            "profiles": {"reanalysis": {"provider": "mock", "model": "zotero-profile"}},
        },
        "obsidian": {"enable_daily_automation": False},
    })
    install_workspace_resources(tmp_path, load_workspace_settings(tmp_path)[1])
    with pymupdf.open() as document:
        document.new_page().insert_text((60, 72), "A synthetic paper for the Zotero and Vault test.")
        pdf = document.tobytes()
    digest = hashlib.sha256(pdf).hexdigest()
    service = PaperFlowCoreService(tmp_path, port=0)
    service.start()
    try:
        imported = service.import_paper({"paper": {
            "paper_uid": uid, "paper_doi": "10.1000/full-workflow", "paper_source": "doi",
            "paper_title": "Zotero integration test paper", "paper_year": 2026,
        }})
        assert imported["path"] == ".paperflow/data/papers/doi_10.1000_full-workflow.json"
        hub = tmp_path / service.paper(uid)["paper"]["note_path"]
        metadata, body = read_note(hub)
        assert metadata["paper_uid"] == uid and metadata["system_import_method"] == "zotero"
        assert "Zotero integration test paper" in body and "[[]]" not in body
        assert not metadata.get("paper_pdf_path")
        assert not service.list_jobs()["jobs"]
        metadata["user_rating"] = 5
        metadata["tags"].append("reading-group")
        write_note(hub, metadata, body.replace("<!-- USER_NOTES_START -->", "<!-- USER_NOTES_START -->\nMy notes"))
        uploaded = service.stage_pdf_chunk(
            uid, pdf, offset="0", total=str(len(pdf)), expected_sha256=digest,
            filename="source.pdf", item_key="PAPER123",
        )
        pdf_path = Path(uploaded["path"])
        assert pdf_path.is_relative_to("80 Attachments/Papers") and pdf_path.name == "v1.pdf"
        assert (tmp_path / pdf_path).read_bytes() == pdf
        metadata, body = read_note(hub)
        assert metadata["paper_pdf_path"] == pdf_path.as_posix() and pdf_path.as_posix() in body
        assert metadata["user_rating"] == 5 and "reading-group" in metadata["tags"] and "My notes" in body
        before = hub.read_bytes()
        assert service.import_paper({"paper_uid": uid, "paper_title": "Zotero integration test paper",
                                     "paper_source": "doi"})["status"] == "reused"
        assert hub.read_bytes() == before
        assert not service.list_jobs()["jobs"]

        queued = service.enqueue_job("analysis", {
            "paper_uid": uid, "analysis_profile": "reanalysis", "model": "override-model",
            "zotero_item_key": "PAPER123", "target": "zotero", "source_content_hash": digest,
        })
        service.jobs.join()
        job = service.job(queued["job_id"])
        assert job["status"] == "completed", job.get("error")
        record = service.paper(uid)["paper"]
        assert record["ai_analysis_profile"] == "reanalysis"
        assert record["ai_analysis_model"] == "override-model"
        assert json.loads((tmp_path / record["layer_paths"]["ai"]).read_text(encoding="utf-8"))["identity"]["model"] == "override-model"
        assert service.paper_pdf(uid).sha256 == digest
        assert service.ai_markdown(uid, item_key="PAPER123")["content"]
        assert (tmp_path / record["note_path"]).is_file()

        mirrored = service.mirror_annotation({
            "paper_uid": uid, "annotation_id": "QUOTE123", "parent_item_key": "PAPER123",
            "annotation_type": "highlight", "text": "A synthetic paper", "page": 1,
            "comment": "Private Zotero note",
        })
        assert mirrored["status"] == "mirrored"
        index = list(tmp_path.rglob("doi_10.1000_full-workflow/index.md"))
        assert len(index) == 1 and "Private Zotero note" in index[0].read_text(encoding="utf-8")
        assert index[0].relative_to(tmp_path).with_suffix("").as_posix() in read_note(hub)[1]
        inspected = _json(CliRunner().invoke(app, ["paper", "inspect", uid, "--vault", str(tmp_path)]))
        assert inspected["annotations"]["count"] == read_note(index[0])[0]["annotation_count"] == 1
        review = _json(CliRunner().invoke(app, ["review", "create", uid, "--apply", "--vault", str(tmp_path)]))
        assert (tmp_path / review["path"]).is_file()
        assert verify_workspace_v3(tmp_path)["ok"]
    finally:
        service.stop()


def test_zotero_retry_repairs_legacy_snapshot_without_claiming_another_note(tmp_path: Path) -> None:
    init_workspace(tmp_path)
    settings = load_workspace_settings(tmp_path)[1]
    install_workspace_resources(tmp_path, settings)
    snapshot = {"paper_uid": "zotero:ITEM1234", "paper_title": "A local paper"}
    service = PaperFlowCoreService(tmp_path, port=0)
    record = vault_paper_record_path(tmp_path, snapshot["paper_uid"])
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(snapshot), encoding="utf-8")
    note = tmp_path / preview_record_paths(tmp_path, settings, snapshot)["note"]["new_path"]
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("# My unrelated note\n", encoding="utf-8")
    with pytest.raises(ValueError, match="different paper"):
        service.import_paper(snapshot)
    assert note.read_text(encoding="utf-8") == "# My unrelated note\n"
    assert json.loads(record.read_text(encoding="utf-8")) == snapshot
    note.rename(note.with_name("My unrelated note.md"))
    service.import_paper(snapshot)
    assert read_note(note)[0]["paper_uid"] == snapshot["paper_uid"]
    assert json.loads(record.read_text(encoding="utf-8"))["note_path"] == note.relative_to(tmp_path).as_posix()


def test_zotero_reconciles_legacy_pdf_only_with_matching_attachment(tmp_path: Path) -> None:
    init_workspace(tmp_path)
    install_workspace_resources(tmp_path, load_workspace_settings(tmp_path)[1])
    service = PaperFlowCoreService(tmp_path)
    uid = "arxiv:2503.03726"
    snapshot = {"paper_uid": uid, "paper_title": "Previously imported paper"}
    imported = service.import_paper(snapshot)
    record_path = tmp_path / imported["path"]
    record = json.loads(record_path.read_bytes())
    pdf_path = tmp_path / "old-papers/v1.pdf"
    pdf_path.parent.mkdir()
    original = b"%PDF-1.7\noriginal attachment\n%%EOF"
    changed = b"%PDF-1.7\nother attachment\n%%EOF"
    pdf_path.write_bytes(original)
    record.update(paper_pdf_path="old-papers/v1.pdf", user_priority=5)
    record_path.write_text(json.dumps(record), encoding="utf-8")

    def upload(content):
        return service.stage_pdf_chunk(
            uid, content, offset="0", total=str(len(content)),
            expected_sha256=hashlib.sha256(content).hexdigest(), filename="paper.pdf",
        )

    def cached_hash():
        return service.import_paper({"paper": snapshot, "check_pdf": True})["pdf_sha256"]

    assert not cached_hash()
    assert upload(changed)["status"] == "manual-review"
    assert pdf_path.read_bytes() == original
    assert not json.loads(record_path.read_bytes()).get("system_content_hash")
    assert upload(original)["status"] == "reused"
    digest = hashlib.sha256(original).hexdigest()
    assert cached_hash() == digest
    pinned = record_path.read_bytes()
    assert json.loads(pinned)["user_priority"] == 5
    pdf_path.write_bytes(changed)
    with pytest.raises(ValueError, match="recorded SHA-256"):
        service.paper_pdf(uid)
    assert not cached_hash()
    for missing in (False, True):
        if missing:
            pdf_path.unlink()
        conflict = upload(changed)
        assert conflict["status"] == "manual-review"
        assert (tmp_path / conflict["path"]).read_bytes() == changed
        assert pdf_path.exists() != missing
        assert record_path.read_bytes() == pinned
    assert upload(original)["status"] == "stored"
    assert cached_hash() == digest


def test_arxiv_fetch_respects_explicit_versions_and_checks_the_response():
    from paperflow.sources.arxiv import ArxivSource

    queries = []

    def respond(request):
        queries.append(request.url.params["id_list"])
        return httpx.Response(200, text="""<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><id>https://arxiv.org/abs/2610.00042v2</id>
            <published>2026-10-11T10:00:00Z</published><updated>2026-10-12T10:00:00Z</updated>
            <title>Test release</title><summary>Test abstract</summary>
            <author><name>Test Author</name></author><category term="cs.RO" />
            <link href="http://arxiv.org/pdf/2610.00042" type="application/pdf" />
          </entry>
        </feed>""")

    source = ArxivSource(transport=httpx.MockTransport(respond), retries=1)
    current = source.fetch("2610.00042")
    assert current.paper_pdf_url == "https://arxiv.org/pdf/2610.00042v2"
    assert source.fetch("https://arxiv.org/pdf/2610.00042v2.pdf") == current
    with pytest.raises(ValueError, match="version"):
        source.fetch("arxiv:2610.00042v1")
    with pytest.raises(ValueError, match="identity"):
        source.fetch("2610.00043")
    assert queries == ["2610.00042", "2610.00042v2", "2610.00042v1", "2610.00043"]


@pytest.mark.parametrize("discovery_enabled", [True, False], ids=["discovery", "inbox-only"])
def test_core_runs_daily_once_across_same_day_restart(tmp_path, monkeypatch, discovery_enabled):
    scheduled_at = datetime(2026, 10, 12, 8, 30, tzinfo=BEIJING)
    day = scheduled_at.date().isoformat()
    arxiv_id = "2610.00042"
    inbox_id = "2610.00043"
    title = "Embodied Robot Learning for Manipulation"
    titles = {inbox_id: "Manual Request Paper"}
    if discovery_enabled:
        titles[arxiv_id] = title
    extraction_marker = "Offline daily workflow extraction proof."
    atom_template = """<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>https://arxiv.org/abs/{paper_id}v1</id>
        <published>2026-10-11T10:00:00Z</published><updated>2026-10-11T10:00:00Z</updated>
        <title>{title}</title>
        <summary>Embodied intelligence, robot learning, tactile sensing, manipulation,
          imitation and a world model for visuomotor control.</summary>
        <author><name>PaperFlow Test Author</name></author>
        <category term="cs.RO" />
        <link href="https://arxiv.org/pdf/{paper_id}v1" type="application/pdf" rel="related" />
      </entry>
    </feed>"""
    pdfs = {}
    for paper_id, paper_title in titles.items():
        with pymupdf.open() as document:
            document.new_page().insert_text((60, 72), f"Abstract\n{extraction_marker}\n{paper_title}")
            pdfs[paper_id] = document.tobytes()

    init_workspace(tmp_path, overrides={
        "ai": {"profiles": {
            "triage": {"provider": "mock", "model": "deterministic-v1"},
            "full_analysis": {"provider": "mock", "model": "deterministic-v1", "fallback_profile": ""},
        }},
        "discovery": {"enabled": discovery_enabled},
        "downloads": {"max_retries": 1, "request_interval_seconds": 0},
        "obsidian": {"scheduler_owner": "core", "daily_local_time": "08:00"},
    })
    install_workspace_resources(tmp_path, load_workspace_settings(tmp_path)[1])
    request = _write_form_flow_request(
        tmp_path, request_id="daily-inbox", source=f"https://arxiv.org/abs/{inbox_id}v1",
        note=USER_NOTE_TEXT,
    )
    monkeypatch.setattr("paperflow.utils.now_utc", lambda: scheduled_at.astimezone(timezone.utc))
    monkeypatch.setattr(
        "paperflow.clock.WorkspaceClock.now", lambda clock: scheduled_at.astimezone(clock.timezone),
    )

    def start_at(service: PaperFlowCoreService, now: datetime) -> None:
        first_tick = Event()
        original_tick = service.scheduler.tick

        def tick():
            state = original_tick(now)
            first_tick.set()
            return state

        monkeypatch.setattr(service.scheduler, "tick", tick)
        assert service.start()["started"]
        assert first_tick.wait(timeout=5), "Core scheduler did not run its initial tick"
        assert service.health()["scheduler"]["last_tick_at"] == now.isoformat()
        assert service.health()["scheduler"]["error"] is None

    calls = []

    def arxiv_query(request):
        params = request.url.params
        if "search_query" in params:
            assert "cat:cs.RO" in params["search_query"]
            paper_id = arxiv_id
            calls.append(("discovery", paper_id))
        else:
            assert params["id_list"].endswith("v1")
            paper_id = params["id_list"].removesuffix("v1")
            calls.append(("metadata", paper_id))
        return httpx.Response(
            200, text=atom_template.format(paper_id=paper_id, title=titles[paper_id]),
            headers={"content-type": "application/atom+xml"},
        )

    with respx.mock(assert_all_mocked=True, assert_all_called=True) as router:
        router.get("https://export.arxiv.org/api/query").mock(side_effect=arxiv_query)
        asset_routes = []
        for paper_id, pdf in pdfs.items():
            asset_routes.append(router.get(f"https://arxiv.org/pdf/{paper_id}v1").mock(
                return_value=httpx.Response(200, content=pdf, headers={"content-type": "application/pdf"}),
            ))
            asset_routes.append(router.get(f"https://arxiv.org/html/{paper_id}v1").mock(
                return_value=httpx.Response(404),
            ))
        service = PaperFlowCoreService(tmp_path, port=0)
        finished = Event()
        run_job = service._run_job

        def observe_job(job):
            run_job(job)
            finished.set()

        monkeypatch.setattr(service, "_run_job", observe_job)
        try:
            start_at(service, scheduled_at)
            assert finished.wait(timeout=10), "Core worker did not finish the daily job"
            [job] = service.list_jobs()["jobs"]
            assert job["kind"] == "daily"
            assert job["trigger"] == f"core-scheduler:daily:{day}"
            assert job["status"] == "completed", job.get("result")
            assert job["result"]["stats"]["imported"] == int(discovery_enabled)
            assert job["result"]["stats"]["manual"] == 1
            assert job["result"]["errors"] == []
            checked_id = arxiv_id if discovery_enabled else inbox_id
            record = service.paper(f"arxiv:{checked_id}")["paper"]
            assert record["system_import_method"] == ("daily" if discovery_enabled else "form-flow")
            assert record["ai_analysis_provider"] == "mock"
            assert record["ai_analysis_status"] == "complete"
            assert record["system_content_hash"] == hashlib.sha256(pdfs[checked_id]).hexdigest()
            assert record["extraction"]["page_count"] == 1
            assert extraction_marker in Path(record["extraction"]["text_path"]).read_text(encoding="utf-8")
            assert all((tmp_path / record["layer_paths"][layer]).is_file() for layer in ("raw", "ai"))
            assert (tmp_path / record["note_path"]).is_file()
            assert not request.exists()
            processed = load_config(tmp_path).path("processed_request_folder") / request.name
            assert read_note(processed)[0]["result_paper_uid"] == f"arxiv:{inbox_id}"
            inspected = _json(CliRunner().invoke(app, [
                "paper", "inspect", f"arxiv:{inbox_id}", "--vault", str(tmp_path),
            ]))
            assert USER_NOTE_TEXT in (tmp_path / inspected["user_note"]["path"]).read_text(encoding="utf-8")
            brief = Path(job["result"]["brief"])
            assert brief.name == f"{day}.md"
            brief_text = brief.read_text(encoding="utf-8")
            assert (title in brief_text) is discovery_enabled
            runtime = json.loads((tmp_path / ".paperflow/runtime/plugin-state.json").read_text(encoding="utf-8"))
            assert runtime["lastDailyExitCode"] == 0
            assert verify_workspace_v3(tmp_path)["ok"]
        finally:
            service.stop()

        restarted = PaperFlowCoreService(tmp_path, port=0)
        try:
            start_at(restarted, scheduled_at + timedelta(hours=1))
            assert [entry["job_id"] for entry in restarted.list_jobs()["jobs"]] == [job["job_id"]]
        finally:
            restarted.stop()
        expected_calls = [("metadata", inbox_id)]
        if discovery_enabled:
            expected_calls.extend([("discovery", arxiv_id), ("metadata", arxiv_id)])
        assert calls == expected_calls
        assert all(route.call_count == 1 for route in asset_routes)
        assert brief.read_text(encoding="utf-8") == brief_text


def _write_form_flow_request(
    vault: Path,
    *,
    request_id: str,
    source: str,
    note: str,
    run_ai: bool = True,
    topic_hint: str = "",
    priority: int = 3,
    queued: bool = True,
    favorite: bool = False,
    user_tags: list[str] | None = None,
) -> Path:
    request = load_config(vault).path("request_folder") / f"{request_id}.md"
    write_note(
        request,
        {
            "type": "paper-import-request",
            "schema_version": 1,
            "request_id": request_id,
            "paper_input": source,
            "topic_hint": topic_hint,
            "priority": priority,
            "add_to_reading_queue": queued,
            "favorite": favorite,
            "user_tags": user_tags or [],
            "run_ai": run_ai,
            "ui_locale": "en",
            "status": "pending",
            "created_at": "2026-08-10T10:00:00+08:00",
            "processed_at": None,
            "result_paper_uid": None,
            "result_note": None,
            "error": None,
        },
        f"# Paper import request\n\n## 用户备注\n\n{note}\n",
    )
    return request


class FailingProvider:
    config = type("Config", (), {"model": "deterministic-v1"})()

    def analyze(self, *_args, **_kwargs):
        raise RuntimeError("deterministic mock AI failure")


@pytest.fixture
def golden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    import paperflow.cli as cli

    runner = CliRunner()
    vault = tmp_path / "vault"
    monkeypatch.setattr(
        cli, "try_install_official_plugin", lambda _root: {"status": "offline-test"}
    )
    initialized = runner.invoke(
        app,
        ["init", "--vault", str(vault), "--non-interactive"],
    )
    assert initialized.exit_code == 0, initialized.stdout or repr(initialized.exception)

    workspace = default_workspace_dict()
    workspace["ai"]["profiles"]["full_analysis"]["provider"] = "mock"
    workspace["ai"]["profiles"]["full_analysis"]["fallback_profile"] = ""
    dump_yaml(vault / ".paperflow/workspace.yaml", workspace)

    importer = importlib.import_module("paperflow.pipeline.import_paper")
    counters = {"download": 0, "extract": 0}

    def metadata(_config, source: str) -> PaperMetadata:
        uid = _uid(source)
        paper_id = uid.split(":", 1)[1]
        return PaperMetadata(
            paper_uid=uid,
            paper_arxiv_id=paper_id,
            paper_title=f"Golden Embodied Intelligence Paper {paper_id}",
            paper_authors=["Test Author"],
            paper_first_author="Test Author",
            paper_year=2026,
            paper_abstract="Embodied intelligence robot learning fixture.",
            paper_pdf_url=f"https://fixtures.invalid/{paper_id}.pdf",
            paper_abs_url=source,
        )

    def download(_url: str, destination: Path, *_args) -> str:
        counters["download"] += 1
        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(PDF_BYTES)
        return hashlib.sha256(destination.read_bytes()).hexdigest()

    def extract(_pdf: Path, output: Path) -> dict:
        counters["extract"] += 1
        text = "Abstract\nGolden workflow extracted text.\n"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
        return {
            "text_path": str(output),
            "page_count": 1,
            "headings": ["Abstract"],
            "character_count": len(text),
        }

    monkeypatch.setattr(importer, "_metadata", metadata)
    monkeypatch.setattr(importer, "download_pdf", download)
    monkeypatch.setattr(importer, "extract_pdf", extract)
    monkeypatch.setattr(importer, "refresh_record_visuals", lambda *_args, **_kwargs: None)
    return {
        "runner": runner,
        "vault": vault,
        "importer": importer,
        "metadata": metadata,
        "counters": counters,
        "make_provider": importer.make_provider,
    }


def test_import_without_unmatched_topics_completes(golden: dict) -> None:
    source = "https://arxiv.org/abs/2601.00001"
    result = _json(
        golden["runner"].invoke(
            app,
            ["paper", "add", source, "--no-ai", "--vault", str(golden["vault"])],
        )
    )
    assert result["status"] == "imported"
    review = golden["vault"] / "50 Inbox/Manual Review/arxiv_2601.00001-topics.md"
    assert not review.exists()

    inspected = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", "arxiv:2601.00001", "--vault", str(golden["vault"])],
        )
    )
    assert inspected["raw"]["exists"] is True
    assert inspected["pdf"]["exists"] is True
    assert inspected["paper_hub"]["exists"] is True
    assert inspected["user_note"]["exists"] is True
    assert inspected["ai"]["exists"] is False
    assert inspected["ai"]["markdown_exists"] is False


def test_pdf_update_selects_new_bytes_and_keeps_previous_version(golden: dict, monkeypatch) -> None:
    from paperflow.ai.chatgpt_web_adapter import ChatGPTWebAdapter
    from paperflow.ai.mock_adapter import MockAdapter
    from paperflow.pipeline.download import download_pdf

    vault = golden["vault"]
    cfg = load_config(vault)
    importer = golden["importer"]
    source = "https://arxiv.org/abs/2601.11111"
    original = golden["metadata"](cfg, source)
    uid = original.paper_uid
    monkeypatch.setattr(importer, "download_pdf", download_pdf)
    pdfs = {v: PDF_BYTES + f"% fixture v{v}\n".encode() for v in (1, 2)}
    observed = []

    def analyze(adapter, metadata, text_path):
        observed.append(adapter._paper_pdf(metadata).read_bytes())
        adapter.actual_model = "web-fixture"
        return MockAdapter().analyze(metadata, text_path)

    monkeypatch.setattr(ChatGPTWebAdapter, "analyze", analyze)
    with respx.mock(assert_all_mocked=True) as router:
        for v in (1, 2):
            url = f"https://fixtures.invalid/paper-v{v}.pdf"
            router.get(url).mock(return_value=httpx.Response(
                200, content=pdfs[v], headers={"content-type": "application/pdf"},
            ))
            metadata = original.model_copy(update={
                "paper_arxiv_version": v, "paper_pdf_url": url,
                "paper_title": f"Title for version {v}",
            })
            payload = importer.import_paper(
                cfg, source, metadata_override=metadata, provider="chatgpt-web",
            )
            if v == 1:
                hub = payload["note_path"]
                old_raw = vault / payload["record"]["layer_paths"]["raw"]
                initial = old_raw.read_bytes()
                first_text = Path(payload["record"]["extraction"]["text_path"])
                first_text.write_text("Version 1", encoding="utf-8")
            else:
                assert payload["status"] == "updated"
                assert payload["note_path"] == hub
                assert first_text.read_text(encoding="utf-8") == "Version 1"
                current_text = Path(payload["record"]["extraction"]["text_path"])
                assert current_text != first_text and current_text.is_file()
                info = _json(golden["runner"].invoke(
                    app, ["paper", "inspect", uid, "--vault", str(vault)]
                ))
                assert vault / info["text"]["path"] == current_text
            assert payload["record"]["paper_pdf_path"].endswith(f"/v{v}.pdf")
            assert payload["record"]["system_content_hash"] == hashlib.sha256(pdfs[v]).hexdigest()
            assert resolve_current_pdf(vault, uid).path.read_bytes() == pdfs[v]
        assert observed == [pdfs[1], pdfs[2]]
        assert old_raw.read_bytes() == initial
        assert resolve_pdf_version(vault, uid, 1).path.read_bytes() == pdfs[1]
        with pytest.raises(ValueError, match="older version"):
            importer.import_paper(cfg, source, force=True, metadata_override=original)
        with Database(vault / ".paperflow/state/paperflow.db") as db:
            db.conn.execute("DELETE FROM papers WHERE paper_uid=?", (uid,))
            db.conn.commit()
        with pytest.raises(ValueError, match="older version"):
            importer.import_paper(cfg, source, metadata_override=original)
        assert resolve_current_pdf(vault, uid).version == 2


@pytest.mark.parametrize("failed_pass", [0, 1])
def test_daily_records_manual_request_failure(golden: dict, monkeypatch, failed_pass: int):
    vault = golden["vault"]
    passes = iter([{"processed": 0, "failed": int(i == failed_pass)} for i in range(2)])
    monkeypatch.setattr(
        "paperflow.pipeline.daily.process_inbox", lambda *_args, **_kwargs: next(passes)
    )
    result = run_daily(load_config(vault), discover_enabled=False)
    assert result["stats"]["failed"] == 1
    with Database(vault / ".paperflow/state/paperflow.db") as db:
        row = db.conn.execute(
            "SELECT * FROM discovery_runs WHERE run_id=?", (result["run_id"],)
        ).fetchone()
    assert row["finished_at"]
    assert row["status"] == "completed_with_errors"
    assert result["errors"] and result["errors"][0] in Path(result["brief"]).read_text()


def test_import_with_unmatched_topics_creates_manual_review(golden: dict) -> None:
    source = "https://arxiv.org/abs/2601.00002"
    result = _json(
        golden["runner"].invoke(
            app,
            [
                "paper",
                "add",
                source,
                "--no-ai",
                "--topic",
                "new-topic",
                "--vault",
                str(golden["vault"]),
            ],
        )
    )
    review = golden["vault"] / "50 Inbox/Manual Review/arxiv_2601.00002-topics.md"
    assert result["status"] == "imported"
    assert review.exists()
    review_text = review.read_text(encoding="utf-8")
    assert "paper_uid: arxiv:2601.00002" in review_text
    assert "new-topic" in review_text
    assert "status: pending" in review_text

    rendered = golden["runner"].invoke(
        app,
        ["paper", "render", "arxiv:2601.00002", "--vault", str(golden["vault"])],
    )
    assert rendered.exit_code == 0, rendered.stdout or repr(rendered.exception)
    inspected = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", "arxiv:2601.00002", "--vault", str(golden["vault"])],
        )
    )
    assert inspected["manual_review"] == {
        "required": True,
        "reasons": ["unmatched-topic"],
    }
    hub_frontmatter, _ = read_note(golden["vault"] / result["note_path"])
    assert hub_frontmatter["system_requires_manual_review"] is True


def test_golden_workflow_preserves_user_owned_artifacts(golden: dict) -> None:
    vault = golden["vault"]
    source = "https://arxiv.org/abs/2601.00003"
    uid = "arxiv:2601.00003"
    request = load_config(vault).path("request_folder") / "golden-request.md"
    write_note(
        request,
        {
            "type": "paper-import-request",
            "schema_version": 1,
            "request_id": "golden-request",
            "paper_input": source,
            "topic_hint": "",
            "priority": 3,
            "add_to_reading_queue": True,
            "favorite": False,
            "user_tags": [],
            "run_ai": True,
            "ui_locale": "en",
            "status": "pending",
            "created_at": "2026-08-09T10:00:00+08:00",
            "processed_at": None,
            "result_paper_uid": None,
            "result_note": None,
            "error": None,
        },
        f"# Paper import request\n\n## 用户备注\n\n{USER_NOTE_TEXT}\n",
    )
    assert process_inbox(load_config(vault)) == {"processed": 1, "failed": 0, "skipped": 0}

    inspected = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    assert inspected["raw"]["exists"] is True
    assert inspected["pdf"]["exists"] is True
    assert inspected["text"]["exists"] is True
    assert inspected["ai"]["exists"] is True
    assert inspected["ai"]["markdown_exists"] is True
    assert inspected["paper_hub"]["exists"] is True
    assert inspected["user_note"]["exists"] is True
    user_note = vault / inspected["user_note"]["path"]
    assert USER_NOTE_TEXT in user_note.read_text(encoding="utf-8")
    hub = vault / inspected["paper_hub"]["path"]
    assert inspected["user_note"]["path"].removesuffix(".md") in hub.read_text(encoding="utf-8")
    hub_frontmatter, hub_body = read_note(hub)
    hub_frontmatter["user_custom_golden"] = "preserve me"
    write_note(hub, hub_frontmatter, hub_body)

    created_review = _json(
        golden["runner"].invoke(
            app,
            ["review", "create", uid, "--vault", str(vault)],
        )
    )
    assert created_review["status"] == "created"
    review = vault / created_review["path"]
    review.write_text(
        review.read_text(encoding="utf-8") + "\n这是用户的重要 Review 内容\n",
        encoding="utf-8",
    )
    review_hash = hashlib.sha256(review.read_bytes()).hexdigest()
    review_id = created_review["review_id"]
    existing_review = _json(
        golden["runner"].invoke(
            app,
            ["review", "create", uid, "--vault", str(vault)],
        )
    )
    assert existing_review["status"] == "existing"
    assert existing_review["review_id"] == review_id
    assert hashlib.sha256(review.read_bytes()).hexdigest() == review_hash

    pdf_link = f"[[{inspected['pdf']['path']}#page=1]]"
    annotation = _json(
        golden["runner"].invoke(
            app,
            [
                "annotation",
                "create",
                uid,
                pdf_link,
                "--body",
                "Golden annotation",
                "--apply",
                "--vault",
                str(vault),
            ],
        )
    )
    annotation_path = vault / annotation["markdown"]
    annotation_hash = hashlib.sha256(annotation_path.read_bytes()).hexdigest()
    user_note_hash = hashlib.sha256(user_note.read_bytes()).hexdigest()

    def assert_user_owned_artifacts_unchanged() -> None:
        assert hashlib.sha256(user_note.read_bytes()).hexdigest() == user_note_hash
        assert hashlib.sha256(review.read_bytes()).hexdigest() == review_hash
        assert hashlib.sha256(annotation_path.read_bytes()).hexdigest() == annotation_hash
        current_frontmatter, _ = read_note(hub)
        assert current_frontmatter["user_custom_golden"] == "preserve me"

    analyzed = golden["runner"].invoke(
        app,
        ["paper", "analyze", uid, "--vault", str(vault)],
    )
    assert analyzed.exit_code == 0, analyzed.stdout or repr(analyzed.exception)
    assert_user_owned_artifacts_unchanged()
    rendered = golden["runner"].invoke(
        app,
        ["paper", "render", uid, "--vault", str(vault)],
    )
    assert rendered.exit_code == 0, rendered.stdout or repr(rendered.exception)
    assert_user_owned_artifacts_unchanged()
    refreshed = golden["runner"].invoke(
        app,
        ["paper", "refresh", uid, "--vault", str(vault)],
    )
    assert refreshed.exit_code == 0, refreshed.stdout or repr(refreshed.exception)
    assert_user_owned_artifacts_unchanged()
    duplicate = _json(
        golden["runner"].invoke(
            app,
            ["paper", "add", source, "--vault", str(vault)],
        )
    )
    assert duplicate["status"] == "skipped"
    assert duplicate["paper_uid"] == uid
    assert_user_owned_artifacts_unchanged()

    final = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    assert final["review"]["review_id"] == review_id
    assert final["annotations"]["count"] == 1


def test_ai_failure_is_inspectable_and_retry_reuses_local_artifacts(
    golden: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = "https://arxiv.org/abs/2601.00004"
    uid = "arxiv:2601.00004"

    monkeypatch.setattr(golden["importer"], "make_provider", lambda *_args: FailingProvider())
    failed = golden["runner"].invoke(
        app,
        ["paper", "add", source, "--vault", str(golden["vault"])],
    )
    assert failed.exit_code != 0

    inspected = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(golden["vault"])],
        )
    )
    assert inspected["exists"] is True
    assert inspected["pdf"]["exists"] is True
    assert inspected["text"]["exists"] is True
    assert inspected["ai"]["status"] == "failed"
    assert inspected["job"]["status"] == "failed_retryable"
    counts_before_retry = dict(golden["counters"])

    monkeypatch.setattr(golden["importer"], "make_provider", golden["make_provider"])
    retried = golden["runner"].invoke(
        app,
        ["paper", "analyze", uid, "--vault", str(golden["vault"])],
    )
    assert retried.exit_code == 0, retried.stdout or repr(retried.exception)
    assert golden["counters"] == counts_before_retry
    final = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(golden["vault"])],
        )
    )
    assert final["ai"]["status"] == "complete"
    assert final["job"]["status"] == "completed"


def test_duplicate_form_flow_request_preserves_new_user_note(golden: dict) -> None:
    vault = golden["vault"]
    source = "https://arxiv.org/abs/2601.00005"
    uid = "arxiv:2601.00005"
    initial = _json(
        golden["runner"].invoke(
            app,
            ["paper", "add", source, "--no-ai", "--vault", str(vault)],
        )
    )
    inspected = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    user_note = vault / inspected["user_note"]["path"]
    user_note.write_text(
        user_note.read_text(encoding="utf-8") + "\nORIGINAL USER NOTE\n",
        encoding="utf-8",
    )

    second = _write_form_flow_request(
        vault,
        request_id="second-request",
        source=source,
        note="SECOND USER NOTE",
        run_ai=False,
    )
    assert process_inbox(load_config(vault), second.name) == {
        "processed": 1,
        "failed": 0,
        "skipped": 0,
    }
    text = user_note.read_text(encoding="utf-8")
    assert "ORIGINAL USER NOTE" in text
    assert "SECOND USER NOTE" in text
    processed = load_config(vault).path("processed_request_folder") / second.name
    processed_frontmatter, _ = read_note(processed)
    assert processed_frontmatter["status"] == "completed"
    assert processed_frontmatter["result_paper_uid"] == uid
    after_second = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    assert after_second["job"]["stage"] == "deduplicate"
    assert initial["paper_uid"] == uid

    third = _write_form_flow_request(
        vault,
        request_id="third-request",
        source=source,
        note="THIRD USER NOTE",
        run_ai=False,
    )
    assert process_inbox(load_config(vault), third.name)["processed"] == 1
    final_text = user_note.read_text(encoding="utf-8")
    assert "SECOND USER NOTE" in final_text
    assert "THIRD USER NOTE" in final_text


def test_form_flow_note_survives_ai_failure_and_analyze_retry(
    golden: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = golden["vault"]
    source = "https://arxiv.org/abs/2601.00006"
    uid = "arxiv:2601.00006"
    request = _write_form_flow_request(
        vault,
        request_id="ai-failure-note",
        source=source,
        note="IMPORTANT NOTE",
    )
    monkeypatch.setattr(golden["importer"], "make_provider", lambda *_args: FailingProvider())
    assert process_inbox(load_config(vault), request.name) == {
        "processed": 0,
        "failed": 1,
        "skipped": 0,
    }
    failed = load_config(vault).path("failed_folder") / request.name
    assert failed.is_file()
    inspected = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    assert inspected["job"]["status"] == "failed_retryable"
    assert inspected["ai"]["status"] == "failed"
    assert inspected["pdf"]["exists"] is True
    assert inspected["text"]["exists"] is True
    assert inspected["user_note"]["exists"] is True
    user_note = vault / inspected["user_note"]["path"]
    assert "IMPORTANT NOTE" in user_note.read_text(encoding="utf-8")
    counts_before_retry = dict(golden["counters"])

    monkeypatch.setattr(golden["importer"], "make_provider", golden["make_provider"])
    retried = golden["runner"].invoke(
        app,
        ["paper", "analyze", uid, "--vault", str(vault)],
    )
    assert retried.exit_code == 0, retried.stdout or repr(retried.exception)
    assert golden["counters"] == counts_before_retry
    assert "IMPORTANT NOTE" in user_note.read_text(encoding="utf-8")
    final = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    assert final["ai"]["status"] == "complete"


def test_form_flow_request_retry_does_not_duplicate_user_note(
    golden: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = golden["vault"]
    source = "https://arxiv.org/abs/2601.00007"
    uid = "arxiv:2601.00007"
    request = _write_form_flow_request(
        vault,
        request_id="retry-idempotency",
        source=source,
        note="DO NOT DUPLICATE",
    )
    monkeypatch.setattr(golden["importer"], "make_provider", lambda *_args: FailingProvider())
    assert process_inbox(load_config(vault), request.name)["failed"] == 1
    config = load_config(vault)
    failed = config.path("failed_folder") / request.name
    retry = config.path("request_folder") / request.name
    failed.replace(retry)
    assert process_inbox(load_config(vault), retry.name)["failed"] == 1

    inspected = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    user_note = vault / inspected["user_note"]["path"]
    assert user_note.read_text(encoding="utf-8").count("DO NOT DUPLICATE") == 1


def test_render_failed_analysis_does_not_create_ai_markdown(
    golden: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = golden["vault"]
    source = "https://arxiv.org/abs/2601.00008"
    uid = "arxiv:2601.00008"
    request = _write_form_flow_request(
        vault,
        request_id="failed-render",
        source=source,
        note="PRESERVE BEFORE FAILED RENDER",
    )
    monkeypatch.setattr(golden["importer"], "make_provider", lambda *_args: FailingProvider())
    assert process_inbox(load_config(vault), request.name)["failed"] == 1
    before = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    assert before["ai"]["status"] == "failed"
    assert before["ai"]["markdown_exists"] is False
    user_note = vault / before["user_note"]["path"]
    user_note_hash = hashlib.sha256(user_note.read_bytes()).hexdigest()

    rendered = golden["runner"].invoke(
        app,
        ["paper", "render", uid, "--vault", str(vault)],
    )
    assert rendered.exit_code == 0, rendered.stdout or repr(rendered.exception)
    after = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    assert after["paper_hub"]["exists"] is True
    assert after["ai"]["status"] == "failed"
    assert after["ai"]["markdown_exists"] is False
    assert hashlib.sha256(user_note.read_bytes()).hexdigest() == user_note_hash


def test_form_flow_retry_preserves_import_intent(
    golden: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = golden["vault"]
    source = "https://arxiv.org/abs/2601.00009"
    uid = "arxiv:2601.00009"
    request = _write_form_flow_request(
        vault,
        request_id="preserve-import-intent",
        source=source,
        note="PRESERVE COMPLETE IMPORT INTENT",
        topic_hint="Tactile Sensing",
        priority=5,
        queued=True,
        favorite=True,
        user_tags=["golden-tag", "retry-intent"],
    )
    monkeypatch.setattr(
        golden["importer"], "make_provider", lambda *_args: FailingProvider()
    )
    assert process_inbox(load_config(vault), request.name)["failed"] == 1

    record_path = vault / ".paperflow/data/papers/arxiv_2601.00009.json"
    failed_record = json.loads(record_path.read_text(encoding="utf-8"))
    assert failed_record["system_retry_context"] == {
        "import_method": "form-flow",
        "topic_hint": "Tactile Sensing",
    }
    sidecar = load_user_record(vault, failed_record)
    assert sidecar is not None
    assert sidecar.user["user_priority"] == 5
    assert sidecar.user["user_favorite"] is True
    assert sidecar.user["user_reading_status"] == "queued"
    assert sidecar.user["user_added_tags"] == ["golden-tag", "retry-intent"]

    merge_and_save_user_record(vault, failed_record, {"user_rating": 5})
    pdf_path = vault / failed_record["paper_pdf_path"]
    text_path = vault / ".paperflow/cache/arxiv_2601.00009.txt"
    pdf_hash = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    text_hash = hashlib.sha256(text_path.read_bytes()).hexdigest()
    counts_before_retry = dict(golden["counters"])

    monkeypatch.setattr(golden["importer"], "make_provider", golden["make_provider"])
    retried = golden["runner"].invoke(
        app,
        ["paper", "analyze", uid, "--vault", str(vault)],
    )
    assert retried.exit_code == 0, retried.stdout or repr(retried.exception)
    assert golden["counters"] == counts_before_retry
    assert hashlib.sha256(pdf_path.read_bytes()).hexdigest() == pdf_hash
    assert hashlib.sha256(text_path.read_bytes()).hexdigest() == text_hash

    final_record = json.loads(record_path.read_text(encoding="utf-8"))
    assert final_record["user_priority"] == 5
    assert final_record["user_favorite"] is True
    assert final_record["user_reading_status"] == "queued"
    assert final_record["user_added_tags"] == ["golden-tag", "retry-intent"]
    assert final_record["user_rating"] == 5
    assert "Tactile Sensing" in final_record["ai_topics"]
    assert final_record["system_import_method"] == "form-flow"
    assert "system_retry_context" not in final_record

    inspected = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    assert inspected["ai"]["status"] == "complete"
    assert inspected["job"]["status"] == "completed"
    user_note = vault / inspected["user_note"]["path"]
    assert "PRESERVE COMPLETE IMPORT INTENT" in user_note.read_text(encoding="utf-8")


def test_duplicate_form_flow_updates_user_projection_without_system_reprocessing(
    golden: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = golden["vault"]
    source = "https://arxiv.org/abs/2601.00010"
    uid = "arxiv:2601.00010"
    ai_calls = {"count": 0}

    def counting_provider(*args, **kwargs):
        ai_calls["count"] += 1
        return golden["make_provider"](*args, **kwargs)

    monkeypatch.setattr(golden["importer"], "make_provider", counting_provider)
    imported = _json(
        golden["runner"].invoke(
            app,
            ["paper", "add", source, "--vault", str(vault)],
        )
    )
    assert imported["status"] == "imported"
    inspected = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    user_note = vault / inspected["user_note"]["path"]
    hub = vault / inspected["paper_hub"]["path"]
    review_result = _json(
        golden["runner"].invoke(
            app,
            ["review", "create", uid, "--vault", str(vault)],
        )
    )
    review = vault / review_result["path"]
    annotation_result = _json(
        golden["runner"].invoke(
            app,
            [
                "annotation",
                "create",
                uid,
                f"[[{inspected['pdf']['path']}#page=1]]",
                "--body",
                "Duplicate projection guard",
                "--apply",
                "--vault",
                str(vault),
            ],
        )
    )
    annotation = vault / annotation_result["markdown"]
    protected_hashes = {
        "user_note": hashlib.sha256(user_note.read_bytes()).hexdigest(),
        "review": hashlib.sha256(review.read_bytes()).hexdigest(),
        "annotation": hashlib.sha256(annotation.read_bytes()).hexdigest(),
    }
    counters_before = dict(golden["counters"])
    ai_before = ai_calls["count"]

    request = _write_form_flow_request(
        vault,
        request_id="duplicate-projection-refresh",
        source=source,
        note="",
        priority=5,
        queued=True,
        favorite=True,
        user_tags=["golden-tag", "projection-fresh"],
    )
    assert process_inbox(load_config(vault), request.name) == {
        "processed": 1,
        "failed": 0,
        "skipped": 0,
    }
    assert golden["counters"] == counters_before
    assert ai_calls["count"] == ai_before

    record_path = vault / ".paperflow/data/papers/arxiv_2601.00010.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    sidecar = load_user_record(vault, record)
    assert sidecar is not None
    for values in (record, sidecar.user, read_note(hub)[0]):
        assert values["user_priority"] == 5
        assert values["user_favorite"] is True
        assert values["user_reading_status"] == "queued"
        assert values["user_added_tags"] == ["golden-tag", "projection-fresh"]

    assert hashlib.sha256(user_note.read_bytes()).hexdigest() == protected_hashes["user_note"]
    assert hashlib.sha256(review.read_bytes()).hexdigest() == protected_hashes["review"]
    assert hashlib.sha256(annotation.read_bytes()).hexdigest() == protected_hashes["annotation"]
    final = _json(
        golden["runner"].invoke(
            app,
            ["paper", "inspect", uid, "--vault", str(vault)],
        )
    )
    assert final["job"]["stage"] == "deduplicate"
    assert final["review"]["exists"] is True
    assert final["annotations"]["count"] == 1
