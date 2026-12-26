from __future__ import annotations

import json
import socket

import pymupdf
import pytest

from paperflow.application import PaperApplicationService
from paperflow.data.user_store import merge_and_save_user_record
from paperflow.paths.service import vault_paper_record_path
from paperflow.readpaper_import import add_archived_paper
from paperflow.utils import atomic_json, sha256_bytes
from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings

UID = "arxiv:2503.03726"


@pytest.fixture
def archived(tmp_path, monkeypatch):
    def prohibit_network(*args, **kwargs):
        pytest.fail("Archived PDF import must work offline")

    monkeypatch.setattr(socket.socket, "connect", prohibit_network)
    repository, vault = tmp_path / "ReadPaper", tmp_path / "Vault"
    folder = repository / "papers" / "archived"
    folder.mkdir(parents=True)
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Archived import fixture")
        content = pdf.tobytes()
    (folder / "paper.pdf").write_bytes(content)
    common = {
        "title": "Archived paper",
        "authors": ["A. Turing"],
        "year": 2025,
        "arxiv_version": "v2",
        "source_url": "https://arxiv.org/abs/2503.03726",
        "source_pdf": "https://arxiv.org/pdf/2503.03726v2",
    }
    atomic_json(
        folder / "metadata.json",
        {"id": UID, "arxiv": "2503.03726", "paper_file": "paper.pdf", **common},
    )
    entry = {
        "paper_uid": UID,
        "metadata_path": "papers/archived/metadata.json",
        **common,
        "pdf_path": "papers/archived/paper.pdf",
        "pdf_sha256": sha256_bytes(content),
        "pdf_state": "archived",
    }
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    init_workspace(vault)
    install_workspace_resources(vault, load_workspace_settings(vault)[1])
    return repository, vault, entry


def test_archived_import_reuses_existing_analysis_and_personal_notes(archived):
    repository, vault, entry = archived
    first = add_archived_paper(repository, vault, UID)
    assert first["status"] == "imported" and first["source_version"] == 2
    assert first["pdf_sha256"] == entry["pdf_sha256"]
    assert first["pdf_path"].endswith("/v2.pdf")
    service = PaperApplicationService(vault)
    service.analyze(UID, provider="mock")
    report = service.inspect(UID)
    assert report["ai"]["status"] == "complete" and report["ai"]["model"]
    record_path = vault_paper_record_path(vault, UID)
    record = json.loads(record_path.read_text(encoding="utf-8"))
    merge_and_save_user_record(vault, record, {"user_added_tags": ["my-tag"], "user_priority": 5})
    (vault / report["user_note"]["path"]).write_text("My private note.", encoding="utf-8")
    paths = [
        record_path,
        *(vault / p for p in record["layer_paths"].values()),
        vault / report["user_note"]["path"],
        vault / report["ai"]["markdown_path"],
        vault / first["pdf_path"],
        vault / first["note_path"],
    ]
    before = {p: p.read_bytes() for p in paths}
    assert add_archived_paper(repository, vault, UID) == {**first, "status": "reused"}
    assert {p: p.read_bytes() for p in paths} == before


def test_reimport_verifies_legacy_pdf_without_replacing_user_fields(archived):
    repository, vault, entry = archived
    first = add_archived_paper(repository, vault, UID)
    path = vault_paper_record_path(vault, UID)
    record = json.loads(path.read_bytes())
    del record["system_content_hash"]
    record["user_priority"] = 5
    atomic_json(path, record)
    assert add_archived_paper(repository, vault, UID) == {**first, "status": "reused"}
    assert json.loads(path.read_bytes()) == {**record, "system_content_hash": entry["pdf_sha256"]}


@pytest.mark.parametrize(
    "problem", ["link-only", "hash", "magic", "size", "identity", "version", "title", "url"]
)
def test_invalid_archived_source_creates_no_paper(archived, monkeypatch, problem):
    repository, vault, entry = archived
    metadata_path = repository / entry["metadata_path"]
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if problem == "link-only":
        entry["pdf_state"] = "link-only"
    elif problem == "hash":
        entry["pdf_sha256"] = "0" * 64
    elif problem == "magic":
        data = b"not a PDF"
        (repository / entry["pdf_path"]).write_bytes(data)
        entry["pdf_sha256"] = sha256_bytes(data)
    elif problem == "size":
        monkeypatch.setattr("paperflow.readpaper_import.MAX_PDF_BYTES", 5)
    elif problem == "identity":
        metadata["arxiv"] = "2503.00000"
    elif problem == "version":
        metadata["arxiv_version"] = "v3"
    elif problem == "url":
        metadata["source_pdf"] = entry["source_pdf"] = "https://arxiv.org/pdf/2503.03726v1"
    else:
        metadata["title"] = entry["title"] = ""
    atomic_json(metadata_path, metadata)
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    with pytest.raises(ValueError):
        add_archived_paper(repository, vault, UID)
    assert not vault_paper_record_path(vault, UID).exists()
    assert not list(vault.rglob("*.pdf"))


def test_interrupted_import_retries_and_conflicting_version_preserves_existing(
    archived, monkeypatch
):
    repository, vault, entry = archived
    with monkeypatch.context() as patch:

        def interrupted(*args, **kwargs):
            raise RuntimeError("interrupted after PDF promotion")

        patch.setattr("paperflow.readpaper_import.import_paper", interrupted)
        with pytest.raises(RuntimeError, match="interrupted"):
            add_archived_paper(repository, vault, UID)
    record_path = vault_paper_record_path(vault, UID)
    partial = json.loads(record_path.read_text(encoding="utf-8"))
    partial["user_priority"] = 5
    partial["user_added_tags"] = ["legacy-note"]
    atomic_json(record_path, partial)
    first = add_archived_paper(repository, vault, UID)
    assert first["status"] == "imported"
    before = record_path.read_bytes()
    assert json.loads(before)["user_priority"] == 5
    assert "legacy-note" in json.loads(before)["user_added_tags"]
    metadata_path = repository / entry["metadata_path"]
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    entry["arxiv_version"] = metadata["arxiv_version"] = "v3"
    entry["source_pdf"] = metadata["source_pdf"] = "https://arxiv.org/pdf/2503.03726v3"
    atomic_json(metadata_path, metadata)
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    with pytest.raises(ValueError, match="conflicts"):
        add_archived_paper(repository, vault, UID)
    assert record_path.read_bytes() == before
    assert not list(vault.rglob("v3.pdf"))


def test_doi_archive_validates_resolver_and_defaults_to_first_pdf_version(archived):
    repository, vault, entry = archived
    metadata_path = repository / entry["metadata_path"]
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    uid = "doi:10.5555/example"
    metadata.update(id=uid, doi="10.5555/EXAMPLE")
    entry["paper_uid"] = uid
    for data in (entry, metadata):
        data.pop("arxiv_version")
        data["source_pdf"] = "https://publisher.example/paper.pdf"
        data["source_url"] = "https://dx.doi.org/10.5555/other"
    atomic_json(metadata_path, metadata)
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    with pytest.raises(ValueError, match="DOI URL conflicts"):
        add_archived_paper(repository, vault, uid)
    metadata["source_url"] = entry["source_url"] = "https://doi.org/10.5555%2FEXAMPLE"
    atomic_json(metadata_path, metadata)
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    assert add_archived_paper(repository, vault, uid)["source_version"] == 1


def test_reading_archive_and_followup_survive_rerender_and_explicit_writeback(
    archived, monkeypatch
):
    from typer.testing import CliRunner
    from paperflow.cli import app
    from paperflow.zotero.core_service import PaperFlowCoreService
    from paperflow.pipeline.render import render_uid

    repo, vault, entry = archived
    folder = (repo / entry["metadata_path"]).parent
    notes = folder / "notes"
    notes.mkdir()
    explainer = notes / "explainer.zh-CN.md"
    log = notes / "dialogue.md"
    explainer.write_text(
        "# 精读\n\n## 训练与评估\n\n![示意](../assets/result.svg) [PDF](../paper.pdf#page=1)\n\n## 其他\n\n作者原文\n"
    )
    log.write_text("# 已有讨论\n\n保留手写讨论\n")
    (folder / "assets").mkdir()
    (folder / "assets/result.svg").write_text("<svg/>")
    entry["notes"] = [p.relative_to(repo).as_posix() for p in (explainer, log)]
    atomic_json(repo / "catalog.json", {"schema_version": 1, "papers": [entry]})
    atomic_json(repo / "analysis-index.json", {"schema_version": 1, "entries": []})
    added = add_archived_paper(repo, vault, UID)
    reading = (vault / added["pdf_path"]).with_suffix(".reading")
    snapshot = next(reading.glob("archive-*/notes/explainer.zh-CN.md"))
    assert (snapshot.parent / "../assets/result.svg").is_file()
    assert "v2.pdf#page=1" in snapshot.read_text()
    service = PaperApplicationService(vault)
    analyzed = service.analyze(UID, provider="mock").artifacts["record"]
    archive_before = {p: p.read_bytes() for p in (explainer, log)}
    immutable = {
        vault / analyzed["layer_paths"][k]: (vault / analyzed["layer_paths"][k]).read_bytes()
        for k in ("raw", "ai")
    }
    user_note = vault / service.inspect(UID)["user_note"]["path"]
    user_note.write_text("我的独立笔记")
    packet = {
        "protocol": "paperflow.discussion.v1",
        "paper_uid": UID,
        "source_version": 2,
        "pdf_sha256": added["pdf_sha256"],
        "discussed_at": "2026-11-17T19:20:00Z",
        "section": "experiments",
        "question": "如何评估？",
        "answer": "用留出的多视角数据。\n\n|组|视角|\n|---|---|\n|A|2|",
        "provider": "gemini-web",
        "producer": "gpt-pro",
        "model": "Fixture model",
        "archive_heading": "训练与评估",
        "answer_note": "文章未报告样本数。",
    }
    source = vault.parent / "reply.json"
    runner = CliRunner()
    command = ["paper", "import-web-result", "--vault", str(vault)]
    atomic_json(source, {**packet, "pdf_sha256": "0" * 64})
    assert runner.invoke(app, [*command, str(source)]).exit_code != 0
    assert not (reading / "dialogue.md").exists()
    atomic_json(source, packet)
    result = runner.invoke(app, [*command, str(source)])
    assert result.exit_code == 0, result.output or repr(result.exception)
    assert archive_before == {p: p.read_bytes() for p in archive_before}
    private_log = vault / json.loads(result.stdout)["dialogue_path"]
    assert "2026-11-18" in private_log.read_text()
    retry = ["readpaper", "retry-writebacks", "--repository", str(repo), "--vault", str(vault)]
    source.write_text("下面是回复。\n\n```json\n" + json.dumps(packet) + "\n```")
    service.prepare_web_exchange(UID, "chatgpt-web", allow_pdf_upload=True, gpt_pro=True)
    core = PaperFlowCoreService(vault)
    clipboard = source.read_bytes()
    assert core.import_gpt_pro_reply(UID, clipboard, [])["expected_provider"] == "chatgpt-web"
    assert core.import_gpt_pro_reply(UID, clipboard, ["gemini-web"])["discussion_reused"]
    with pytest.raises(ValueError, match="当前论文"):
        core.import_gpt_pro_reply("doi:other", clipboard, ["gemini-web"])
    wrong = runner.invoke(app, [*command, "--check-handoff", str(source)])
    assert wrong.exit_code == 2 and json.loads(wrong.stdout)["status"] == "handoff-mismatch"

    # Lose the checkout entirely, then lose it again between the two note writes.
    offline = repo.with_name("offline")
    repo.rename(offline)
    partial = runner.invoke(app, [*command, "--write-to-readpaper", str(repo), str(source)])
    assert partial.exit_code == 1 and json.loads(partial.stdout)["status"] == "writeback-pending"
    assert not repo.exists()
    summary = runner.invoke(app, [*retry, "--summary"])
    assert summary.exit_code == 1
    assert json.loads(summary.stdout)["pending_count"] == 1
    assert json.loads(summary.stdout)["pending"][0]["paper_uid"] == UID
    source.unlink()
    assert (
        json.loads(runner.invoke(app, [*retry[:3], str(offline), *retry[4:]]).stdout)["completed"]
        == 0
    )
    offline.rename(repo)
    from paperflow import readpaper_discussion

    write = readpaper_discussion.atomic_write

    def fail_log(path, value):
        if path == log:
            raise OSError("simulated interrupted log write")
        write(path, value)

    with monkeypatch.context() as failures:
        failures.setattr(readpaper_discussion, "atomic_write", fail_log)
        failed = runner.invoke(app, retry)
        assert failed.exit_code == 1 and len(json.loads(failed.stdout)["pending"]) == 1
        assert (
            packet["answer_note"] in explainer.read_text()
            and packet["answer_note"] not in log.read_text()
        )
    resumed = runner.invoke(app, retry)
    assert resumed.exit_code == 0 and json.loads(resumed.stdout) == {"completed": 1, "pending": []}
    assert json.loads(runner.invoke(app, retry).stdout) == {"completed": 0, "pending": []}
    atomic_json(source, packet)
    for _ in range(2):
        result = runner.invoke(app, [*command, "--write-to-readpaper", str(repo), str(source)])
        assert result.exit_code == 0, result.output or repr(result.exception)
        assert json.loads(result.stdout)["discussion_reused"]
    assert (
        log.read_text().count(packet["question"])
        == private_log.read_text().count(packet["question"])
        == 1
    )
    assert "保留手写讨论" in log.read_text()
    assert explainer.read_text().index(packet["answer"]) < explainer.read_text().index("## 其他")
    index = json.loads((repo / "analysis-index.json").read_bytes())
    for row in index["entries"]:
        assert row["sha256"] == sha256_bytes((repo / row["path"]).read_bytes())
    render_uid(service.config, UID)
    ai = (vault / service.inspect(UID)["ai"]["markdown_path"]).read_text()
    assert "![[" in ai and "explainer.zh-CN" in ai
    assert ai.index("## 实验设计") < ai.index(packet["answer"]) < ai.index("## 关键结果")
    zotero = PaperFlowCoreService(vault).ai_markdown(UID)["content"]
    assert packet["answer"] in zotero and "explainer.zh-CN" in zotero
    assert all(
        body.count(packet["answer_note"]) == 1
        for body in (zotero, ai, log.read_text(), explainer.read_text(), private_log.read_text())
    )
    assert user_note.read_text() == "我的独立笔记"
    assert immutable == {p: p.read_bytes() for p in immutable}


def test_old_version_queue_recovers_independently_of_a_bad_entry(archived):
    from paperflow.discussion import import_discussion, retry_writebacks
    from paperflow.pdf_resolver import pdf_index_path

    repo, vault, entry = archived
    added = add_archived_paper(repo, vault, UID)
    service = PaperApplicationService(vault)
    service.analyze(UID, provider="mock")
    packet = {
        "protocol": "paperflow.discussion.v1",
        "paper_uid": UID,
        "source_version": 2,
        "pdf_sha256": added["pdf_sha256"],
        "discussed_at": "2026-12-03T17:00:00+08:00",
        "section": "experiments",
        "question": "Which version?",
        "answer": "Only version two.",
        "provider": "deepseek-web",
        "producer": "gpt-pro",
        "model": "Test model",
    }
    result = import_discussion(service.config, packet, repo)
    assert result["status"] == "writeback-pending"  # The checkout has no analysis index yet.
    queue = next((vault / ".paperflow/state/readpaper-writebacks").iterdir())
    bad_entry = queue / ("0" * 64 + ".json")
    bad_entry.write_text("{")
    log = vault / result["dialogue_path"]
    old_log = log.read_bytes()

    record_path = vault_paper_record_path(vault, UID)
    record = json.loads(record_path.read_bytes())
    current_pdf = (vault / added["pdf_path"]).with_name("v3.pdf")
    current_pdf.write_bytes((vault / added["pdf_path"]).read_bytes() + b"\n% revised PDF\n")
    new = {
        "version": 3,
        "path": current_pdf.relative_to(vault).as_posix(),
        "size": current_pdf.stat().st_size,
        "sha256": sha256_bytes(current_pdf.read_bytes()),
    }
    index_path = pdf_index_path(vault, UID)
    index = json.loads(index_path.read_bytes())
    index["versions"].append(new)
    atomic_json(index_path, {**index, "current_version": 3})
    atomic_json(
        record_path,
        {
            **record,
            "paper_arxiv_version": 3,
            "paper_pdf_path": new["path"],
            "system_content_hash": new["sha256"],
        },
    )
    new_analysis = vault / service.inspect(UID)["ai"]["markdown_path"]
    before = new_analysis.read_bytes()
    atomic_json(repo / "analysis-index.json", {"schema_version": 1, "entries": []})
    with pytest.raises(ValueError, match="differs"):
        import_discussion(service.config, packet, repo)

    log.write_bytes(b"# missing marker")
    blocked = retry_writebacks(service.config, repo)
    assert blocked["completed"] == 0
    assert any(
        row.get("paper_uid") == UID and row.get("provider") == "deepseek-web"
        for row in blocked["pending"]
    )
    log.write_bytes(old_log)
    result = retry_writebacks(service.config, repo)
    assert result["completed"] == 1 and [row["id"] for row in result["pending"]] == [bad_entry.stem]
    assert new_analysis.read_bytes() == before and log.read_bytes() == old_log
    assert not current_pdf.with_suffix(".reading").exists()
    notes = (repo / entry["metadata_path"]).parent / "notes"
    assert all(
        (notes / file).read_text().count(packet["answer"]) == 1
        for file in ("explainer.zh-CN.md", "dialogue.md")
    )
    assert retry_writebacks(service.config, repo)["completed"] == 0


def test_large_archive_status_fits_control_center_without_losing_cli_detail(archived):
    from typer.testing import CliRunner

    from paperflow.cli import app
    from paperflow.readpaper_sync import _file

    _, vault, _ = archived
    atomic_json(_file(vault, "config.json"), {"enabled": True, "id": "archive"})
    papers = {f"local:{i}": {"pdf_sha256": "0" * 64} for i in range(250)}
    errors = {uid: "无法同步" for uid in list(papers)[:20]}
    atomic_json(
        _file(vault, "state.json"),
        {"id": "archive", "papers": papers, "errors": errors, "git": "local-changes"},
    )
    args = ["readpaper", "auto-sync", "status", "--vault", str(vault)]
    runner = CliRunner()
    full = runner.invoke(app, args)
    assert len(full.stdout) > 16000 and json.loads(full.stdout)["papers"] == papers
    brief = runner.invoke(app, [*args, "--summary"])
    assert brief.exit_code == 0, brief.output
    assert len(brief.stdout) < 16000
    summary = json.loads(brief.stdout)
    assert summary["paper_count"] == 250 and "papers" not in summary
    assert summary["error_count"] == 20 and summary["first_error"] == "local:0 · 无法同步"
    assert summary["git"] == "local-changes" and summary["enabled"]


def test_auto_sync_pulls_new_reading_preserves_edits_and_resumes(archived, tmp_path):
    import subprocess
    from paperflow.readpaper_sync import configure, refresh, status
    from paperflow.zotero.core_service import PaperFlowCoreService

    upstream, vault, entry = archived

    def git(repo, *args):
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "user.name=Fixture",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            capture_output=True,
            check=True,
        )

    folder = upstream / "papers/archived/notes"
    folder.mkdir()
    explainer = folder / "explainer.zh-CN.md"
    explainer.write_text("# Reading v1")
    entry["notes"] = [explainer.relative_to(upstream).as_posix()]
    atomic_json(upstream / "catalog.json", {"schema_version": 1, "papers": [entry]})
    git(upstream, "init", "-b", "main")
    git(upstream, "add", ".")
    git(upstream, "commit", "-m", "initial")
    checkout = tmp_path / "client"
    git(tmp_path, "clone", str(upstream), str(checkout))
    refresh(vault)
    assert status(vault) == {"enabled": False, "papers": {}}
    configure(vault, checkout, "chatgpt-web", enabled=True)
    refresh(vault)
    initial = status(vault)
    assert initial["git"] == "up-to-date" and initial["errors"] == {}
    assert initial["papers"][UID]["pdf_sha256"] == entry["pdf_sha256"]
    core = PaperFlowCoreService(vault)
    markdown = core.ai_markdown(UID)["content_sha256"]
    private = vault / PaperApplicationService(vault).inspect(UID)["user_note"]["path"]
    private.write_text("private annotation")
    explainer.write_text("# Reading v2")
    git(upstream, "commit", "-am", "update reading without changing catalog")
    refresh(vault)
    assert status(vault) == initial
    refresh(vault, force=True)
    assert status(vault)["revision"] != initial["revision"]
    assert core.ai_markdown(UID)["content_sha256"] != markdown
    assert private.read_text() == "private annotation"
    assert any(p.read_text() == "# Reading v2" for p in vault.rglob("explainer.zh-CN.md"))
    local_note = checkout / entry["notes"][0]
    local_note.write_text("# unpublished local discussion")
    refresh(vault, force=True)
    assert status(vault)["git"] == "local-changes"
    assert local_note.read_text() == "# unpublished local discussion"
    configure(vault, None, "", enabled=False)
    refresh(vault, force=True)
    assert not status(vault)["enabled"]
    git(checkout, "restore", ".")
    upstream.rename(tmp_path / "offline")
    configure(vault, checkout, "chatgpt-web", enabled=True)
    refresh(vault, force=True)
    assert status(vault)["git"].startswith("local-cache:")
    assert UID in status(vault)["papers"] and private.read_text() == "private annotation"


def test_auto_sync_keeps_the_last_good_revision_of_a_failed_paper(archived, monkeypatch):
    from paperflow import readpaper_sync as sync

    repo, vault, entry = archived
    previous = {"pdf_sha256": entry["pdf_sha256"], "analysis_sha256": "0" * 64}
    config = {
        "id": "test",
        "enabled": True,
        "repository": str(repo),
        "provider": "chatgpt-web",
        "branch": "main",
        "upstream": "origin/main",
    }
    atomic_json(sync._file(vault, "config.json"), config)
    atomic_json(sync._file(vault, "state.json"), {"id": "test", "papers": {UID: previous}})
    replies = iter(["main", "origin/main", "dirty", "main", "origin/main", "dirty"])
    monkeypatch.setattr(sync, "_git", lambda *args: next(replies))
    monkeypatch.setattr(sync, "sync_catalog", lambda *args: None)
    attempts = []

    def update(repo, vault, uid, provider, last):
        attempts.append(last)
        if len(attempts) == 1:
            raise ValueError("invalid analysis")
        return {**last, "analysis_sha256": "1" * 64}

    monkeypatch.setattr(sync, "_update_paper", update)
    sync.refresh(vault)
    assert sync.status(vault)["errors"] == {UID: "invalid analysis"}
    assert sync.status(vault)["papers"][UID] == previous
    sync.refresh(vault, force=True)
    assert attempts == [previous, previous]
    assert sync.status(vault)["papers"][UID]["analysis_sha256"] == "1" * 64
    assert sync.status(vault)["errors"] == {}


@pytest.mark.parametrize("kind", ["local", "url"])
def test_unpublished_identity_roundtrip(archived, kind):
    from paperflow.zotero.core_service import PaperFlowCoreService
    from paperflow.zotero.mapping import match_record

    repository, vault, entry = archived
    canonical = "https://example.org/paper"
    uid = (
        "local:ed9754c0-8116-4d14-89a3-911fb9da645e"
        if kind == "local"
        else "url:" + sha256_bytes(canonical.encode())[:16]
    )
    source = canonical + "?utm_source=fixture" if kind == "url" else ""
    common = {
        "title": "Working manuscript",
        "authors": [],
        "source_url": source,
        "source_pdf": "",
        "year": None,
        "arxiv_version": None,
    }
    entry.update(common, paper_uid=uid)
    # The archive index supplies an empty list for missing authors.
    metadata = {**common, "id": uid, "paper_file": "paper.pdf"}
    del metadata["authors"]
    atomic_json(repository / entry["metadata_path"], metadata)
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    imported = add_archived_paper(repository, vault, uid)
    assert imported["source_version"] == 1
    assert add_archived_paper(repository, vault, uid)["status"] == "reused"
    record_path = vault_paper_record_path(vault, uid)
    record = json.loads(record_path.read_text())
    assert record["paper_uid"] == uid and not record["paper_doi"]
    core = PaperFlowCoreService(vault)
    core.mirror_annotation(
        {
            "paper_uid": uid,
            "annotation_id": "ANN00001",
            "annotation_type": "highlight",
            "text": "manuscript annotation",
        }
    )
    core.import_paper(
        {"paper_uid": uid, "paper_title": common["title"], "paper_doi": "10.5555/later"}
    )
    assert json.loads(record_path.read_text())["paper_doi"] == "10.5555/later"
    assert core.annotation_list(uid)["active_count"] == 1
    assert len(list(record_path.parent.glob("*.json"))) == 1
    item = {"key": "ENTRY001", "extra": f"PaperFlow UID [ENTRY001]: {uid}"}
    assert match_record(record, item).status == "exact"
    assert match_record(record, {**item, "key": "ENTRY002"}).status != "exact"
    assert match_record({**record, "paper_uid": "doi:10.5555/later"}, item).status != "exact"


@pytest.mark.parametrize("uid", ["local:same-title", "url:0123456789abcdef"])
def test_malformed_or_unverified_portable_uid_creates_no_paper(archived, uid):
    repository, vault, entry = archived
    entry.update(paper_uid=uid, source_url="https://example.org/other", source_pdf="")
    metadata = {
        "id": uid,
        "paper_file": "paper.pdf",
        **{
            key: entry[key]
            for key in ("title", "authors", "year", "arxiv_version", "source_url", "source_pdf")
        },
    }
    atomic_json(repository / entry["metadata_path"], metadata)
    atomic_json(repository / "catalog.json", {"schema_version": 1, "papers": [entry]})
    with pytest.raises(ValueError):
        add_archived_paper(repository, vault, uid)
    assert not vault_paper_record_path(vault, uid).exists()


@pytest.fixture
def publishing(archived, tmp_path):
    import subprocess
    from paperflow.zotero.core_service import PaperFlowCoreService
    from paperflow.utils import iso_utc

    source, vault, entry = archived
    add_archived_paper(source, vault, UID)
    upstream = tmp_path / "upstream.git"
    checkout = tmp_path / "publishing"
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(upstream)], check=True, capture_output=True
    )
    subprocess.run(["git", "clone", str(upstream), str(checkout)], check=True, capture_output=True)

    def git(*args):
        return subprocess.check_output(["git", "-C", str(checkout), *args], text=True).strip()

    for name, key in [("catalog.json", "papers"), ("analysis-index.json", "entries")]:
        atomic_json(checkout / name, {"schema_version": 1, key: []})
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-m", "base")
    git("push", "origin", "main")
    (checkout / "personal.txt").write_text("user's staged changes must stay local")
    git("add", "personal.txt")
    core = PaperFlowCoreService(vault)

    def deliver(packet):
        return core.import_gpt_pro_reply(UID, json.dumps(packet).encode(), ["chatgpt-web"])

    packet = {
        "paper_uid": UID,
        "source_version": 2,
        "pdf_sha256": entry["pdf_sha256"],
        "producer": "gpt-pro",
        "protocol": "paperflow.discussion.v1",
        "section": "experiments",
        "model": "ChatGPT",
        "provider": "chatgpt-web",
        "discussed_at": iso_utc(),
        "question": "如何评测？",
        "answer": "分析报告了独立测试的结果。",
    }
    return vault, checkout, git, deliver, packet


def test_history_repair_does_not_follow_queue_links(tmp_path):
    from paperflow import readpaper_publication as publication

    pending = tmp_path / "pending"
    pending.mkdir()
    other = pending / ("0" * 64 + ".json")
    other.write_text("private")
    digest = "1" * 64
    try:
        (pending / f"{digest}.json").symlink_to(other)
    except OSError as exc:
        pytest.skip(f"File symlinks unavailable: {exc}")
    with pytest.raises(ValueError, match="regular publication queue file"):
        publication._enqueue(tmp_path, {"id": digest, "paper_uid": UID, "source_version": 2})
    assert other.read_text() == "private"


def test_history_rebuilds_damaged_pending_entry_without_publishing_other_files(publishing):
    from paperflow import readpaper_publication as publication

    vault, checkout, git, deliver, packet = publishing
    config = publication.configure_publication(vault, "enable", checkout)
    digest = deliver(packet)["discussion_id"]
    pending = publication._outbox(vault, config) / "pending"
    unknown = pending / ("0" * 64 + ".json")
    unknown.write_text("{")
    (pending / f"{digest}.json").write_text("{")
    publication.publish_pending(vault)
    assert [p.name for p in pending.glob("*.json")] == [unknown.name]
    assert unknown.read_text() == "{"
    git("fetch", "origin")
    first = git("rev-parse", "origin/main")
    assert git("show", "origin/main:analysis-index.json").count(digest) >= 2
    publication.publish_pending(vault, startup=True)
    assert git("ls-remote", "origin", "refs/heads/main").split()[0] == first


def test_reader_publication_creates_link_only_archive_retries_and_updates_same_paper(
    publishing, tmp_path, monkeypatch
):
    import subprocess
    from paperflow import readpaper_publication as publication

    vault, checkout, git, deliver, packet = publishing
    upstream = tmp_path / "upstream.git"
    config = publication.configure_publication(vault, "enable", checkout)
    deliver(packet)
    folder = publication._outbox(vault, config)
    (job,) = list((folder / "pending").glob("*.json"))

    normal_git = publication._git

    def reject_push(repo, *args, **options):
        if args[0] == "push":
            raise ValueError("remote rejected this push")
        return normal_git(repo, *args, **options)

    with monkeypatch.context() as context:
        context.setattr(publication, "_git", reject_push)
        publication.publish_pending(vault)
    saved = json.loads(job.read_bytes())
    assert "rejected" in saved["error"]
    # An independent maintainer can advance main between a rejected push and its retry.
    other = tmp_path / "maintainer"
    subprocess.run(["git", "clone", str(upstream), str(other)], check=True, capture_output=True)
    (other / "news.md").write_text("parallel archive update")
    for args in (
        ["add", "news.md"],
        [
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.test",
            "commit",
            "-m",
            "parallel update",
        ],
        ["push", "origin", "main"],
    ):
        subprocess.run(["git", "-C", str(other), *args], check=True, capture_output=True)
    atomic_json(job, {**saved, "retry_after": 0})
    publication.publish_pending(vault)
    assert not job.exists(), publication.configure_publication(vault, "status")
    git("fetch", "origin")
    first = git("rev-parse", "origin/main")
    assert git("show", "origin/main:news.md") == "parallel archive update"
    assert "[skip ci]" not in git("log", "-1", "--format=%s", first)
    assert (
        json.loads(git("show", "origin/main:catalog.json"))["papers"][0]["pdf_state"] == "link-only"
    )
    assert all(
        not p.endswith((".pdf", "personal.txt"))
        for p in git("ls-tree", "-r", "--name-only", first).splitlines()
    )
    deliver(packet)
    publication.publish_pending(vault)
    git("fetch", "origin")
    assert git("rev-parse", "origin/main") == first
    second = {**packet, "question": "训练和测试有什么区别？", "answer": "评估采用固定的测试集。"}
    deliver(second)
    publication.publish_pending(vault)
    git("fetch", "origin")
    records = json.loads(git("show", "origin/main:analysis-index.json"))["entries"]
    assert [r["kind"] for r in records] == ["reading-note", "discussion"]
    for r in records:
        text = r["sections"][0]["text"]
        assert text.count(packet["answer"]) == text.count(second["answer"]) == 1
    assert git("diff", "--cached", "--name-only") == "personal.txt"
    publication.configure_publication(vault, "pause")
    deliver({**packet, "question": "暂停后会发布吗？"})
    assert not list((folder / "pending").glob("*.json"))


def test_history_enable_resume_retry_and_core_restart(publishing, monkeypatch):
    from paperflow import readpaper_publication as publication

    vault, checkout, git, deliver, packet = publishing
    historical = {**packet, "discussed_at": "2020-01-01T00:00:00+00:00"}
    first = deliver(historical)["discussion_id"]
    publication.configure_publication(vault, "enable", checkout)
    publication.publish_pending(vault)
    status = publication.configure_publication(vault, "status")
    assert (status["history"]["matched"], status["history"]["missing"]) == (0, 1)
    assert status["last_result"]["id"] == first
    publication.configure_publication(vault, "pause")
    second = deliver({**historical, "answer": "同一问题的另一条回复。"})["discussion_id"]
    assert publication.configure_publication(vault, "status")["pending"] == 0
    publication.configure_publication(vault, "resume")
    with publication.FileLock(publication._settings(vault).with_suffix(".lock")):
        assert publication.configure_publication(vault, "status")["history"]["state"] == "pending"

    def disconnected(*args, **kwargs):
        raise ValueError("remote unavailable")

    with monkeypatch.context() as ctx:
        ctx.setattr(publication, "_remote_main", disconnected)
        publication.publish_pending(vault)
    history = publication.configure_publication(vault, "status")["history"]
    assert history["state"] == "retry" and "unavailable" in history["error"]
    with monkeypatch.context() as ctx:
        ctx.setattr(publication.time, "time", lambda: history["retry_after"] + 1)
        publication.publish_pending(vault)
    state = publication.configure_publication(vault, "status")
    assert (state["history"]["matched"], state["history"]["missing"]) == (1, 1)
    assert state["last_result"]["id"] == second and not state["pending"]
    head = state["last_result"]["commit"]

    def no_publish(*args, **kwargs):
        pytest.fail("an existing turn reached the publisher")

    with monkeypatch.context() as ctx:
        ctx.setattr(publication, "_publish", no_publish)
        for startup in (True, False):
            if not startup:
                publication.configure_publication(vault, "resume")
            publication.publish_pending(vault, startup=startup)
            checked = publication.configure_publication(vault, "status")["history"]
            assert checked["checked_commit"] == head
            assert (checked["matched"], checked["missing"]) == (2, 0)
    assert git("ls-remote", "origin", "refs/heads/main").split()[0] == head


@pytest.mark.parametrize("remove", ["discussion", "index"])
def test_history_repairs_only_missing_projection(publishing, remove):
    from paperflow import readpaper_publication as publication

    vault, checkout, git, deliver, packet = publishing
    digest = deliver(packet)["discussion_id"]
    publication.configure_publication(vault, "enable", checkout)
    publication.publish_pending(vault)
    git("reset", "--quiet", "personal.txt")
    git("pull", "--ff-only", "origin", "main")
    notes = json.loads(git("show", "HEAD:analysis-index.json"))["entries"]
    reading, discussion = (n["path"] for n in notes)
    original = git("show", "HEAD:" + reading)
    if remove == "discussion":
        git("rm", discussion)
    else:
        index = json.loads((checkout / "analysis-index.json").read_bytes())
        index["entries"] = [r for r in index["entries"] if r["path"] != discussion]
        atomic_json(checkout / "analysis-index.json", index)
        git("add", "analysis-index.json")
    git("-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-m", "remove log")
    git("push", "origin", "main")
    publication.configure_publication(vault, "resume")
    publication.publish_pending(vault)
    git("fetch", "origin")
    assert git("show", "origin/main:" + reading) == original
    assert git("show", "origin/main:" + discussion).count(f"<!-- paperflow-turn:{digest} -->") == 1
    restored = json.loads(git("show", "origin/main:analysis-index.json"))["entries"]
    assert [r["path"] for r in restored] == [reading, discussion]


def _private_source(archived, monkeypatch, *, journal=False):
    """Turn the fixture into a public link-only record. Only the mock origin owns the bytes."""
    from contextlib import contextmanager

    import httpx
    from paperflow import readpaper_sync as sync

    repo, vault, entry = archived
    original = repo / entry["pdf_path"]
    payload = original.read_bytes()
    original.unlink()
    meta = repo / entry["metadata_path"]
    metadata = json.loads(meta.read_bytes())
    metadata.update(paper_file=None, source_pdf_sha256=entry["pdf_sha256"])
    atomic_json(meta, metadata)
    entry.update(pdf_state="link-only", pdf_sha256=None, pdf_path=None, notes=[])
    if journal:
        note = meta.parent / "notes/dialogue.md"
        note.parent.mkdir()
        marker = "paperflow-mcp-" + "f" * 32
        body = f'<a name="{marker}"></a>\n\n## Test\n\nPaperFlow · 第 1 版\n\n独立讨论'
        note.write_text(
            f"<!-- {marker} v1 {sha256_bytes(body.encode())} -->\n{body}\n<!-- /{marker} -->\n",
            encoding="utf-8",
        )
        entry["notes"] = [note.relative_to(repo).as_posix()]
    atomic_json(repo / "catalog.json", {"schema_version": 1, "papers": [entry]})
    calls = []

    @contextmanager
    def stream(method, url, *, timeout, follow_redirects):
        assert not follow_redirects and method == "GET"
        calls.append(url)
        yield httpx.Response(200, content=payload, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "stream", stream)
    config = {
        "id": "test",
        "enabled": True,
        "repository": str(repo),
        "provider": "chatgpt-web",
        "branch": "main",
        "upstream": "origin/main",
    }
    atomic_json(sync._file(vault, "config.json"), config)
    # Simulate upgrade with no new commits. Persisted state must still be reconciled.
    atomic_json(sync._file(vault, "state.json"), {"id": "test", "papers": {}, "revision": "abc"})

    def git(_repo, command, *args):
        if command == "symbolic-ref":
            return "main"
        if command == "rev-parse":
            return "abc" if "HEAD" in args else "origin/main"
        return ""

    monkeypatch.setattr(sync, "_git", git)
    return sync, calls, payload, metadata


def test_link_only_sync_is_private_and_idempotent(archived, monkeypatch):
    from paperflow.zotero.core_service import PaperFlowCoreService

    repo, vault, entry = archived
    sync, calls, payload, _ = _private_source(archived, monkeypatch, journal=True)
    sync.refresh(vault)
    state = sync.status(vault)
    assert state["errors"] == {}
    assert state["papers"][UID]["pdf_sha256"] == sha256_bytes(payload)
    assert calls == [entry["source_pdf"]] and not list(repo.rglob("*.pdf"))
    assert "[本机 PDF]" in next(vault.rglob("ReadPaper.md")).read_text(encoding="utf-8")
    ai = next(vault.rglob("*.analysis.md"))
    assert ai.read_text(encoding="utf-8").count("独立讨论") == 1
    assert "独立讨论" in str(PaperFlowCoreService(vault).ai_markdown(UID))
    pdf = next(vault.rglob("*.pdf"))
    before = pdf.stat().st_mtime_ns, ai.read_bytes()
    sync.refresh(vault, force=True)
    assert before == (pdf.stat().st_mtime_ns, ai.read_bytes()) and len(calls) == 1
    assert not list((vault / ".paperflow/runtime").rglob("*.pdf"))


def test_link_only_hash_failure_stops_retries_and_keeps_notes(archived, monkeypatch):
    repo, vault, entry = archived
    sync, calls, _, metadata = _private_source(archived, monkeypatch, journal=True)
    wrong = {**metadata, "source_pdf_sha256": "0" * 64}
    atomic_json(repo / entry["metadata_path"], wrong)
    for _ in range(3):
        sync.refresh(vault, force=True)
        state = sync.status(vault)
        assert UID in state["errors"] and UID not in state["papers"]
    assert len(calls) == 2 and not list(vault.rglob("*.pdf"))
    ai = next(vault.rglob("*.analysis.md"))
    assert "独立讨论" in ai.read_text(encoding="utf-8")
    atomic_json(repo / entry["metadata_path"], metadata)
    sync.refresh(vault, force=True)
    assert sync.status(vault)["errors"] == {} and len(calls) == 3
    assert "独立讨论" in ai.read_text(encoding="utf-8") and len(list(vault.rglob("*.pdf"))) == 1


def test_link_only_no_requests_to_untrusted_sources(archived, monkeypatch):
    repo, vault, entry = archived
    sync, calls, _, metadata = _private_source(archived, monkeypatch, journal=True)
    metadata["source_pdf"] = entry["source_pdf"] = "https://other.example/untrusted.pdf"
    atomic_json(repo / entry["metadata_path"], metadata)
    atomic_json(repo / "catalog.json", {"schema_version": 1, "papers": [entry]})
    sync.refresh(vault)
    assert not calls and not list(vault.rglob("*.pdf")) and UID not in sync.status(vault)["papers"]
    assert "独立讨论" in next(vault.rglob("*.analysis.md")).read_text(encoding="utf-8")


def test_link_only_priority_and_resumable_backfill(archived, monkeypatch):
    repo, vault, entry = archived
    sync, calls, _, metadata = _private_source(archived, monkeypatch, journal=True)
    other = json.loads(json.dumps(entry).replace("2503.03726", "2504.16054"))
    other["metadata_path"] = "papers/other/metadata.json"
    other["notes"] = []
    meta = json.loads(json.dumps(metadata).replace("2503.03726", "2504.16054"))
    meta.pop("source_pdf_sha256")
    atomic_json(repo / other["metadata_path"], meta)
    atomic_json(repo / "catalog.json", {"schema_version": 1, "papers": [other, entry]})
    sync.refresh(vault)
    assert calls == [entry["source_pdf"]]
    assert sync.status(vault)["pending_pdfs"] == [other["paper_uid"]]
    monkeypatch.setattr(sync, "INTERVAL", 0)
    state = json.loads(sync._file(vault, "state.json").read_bytes())
    atomic_json(sync._file(vault, "state.json"), {**state, "next_check": 0})
    sync.refresh(vault)
    assert sync.status(vault)["errors"] == {}
    assert calls == [entry["source_pdf"], other["source_pdf"]]
    assert sync.status(vault)["pending_pdfs"] == [] and len(sync.status(vault)["papers"]) == 2


def test_verified_manual_repair_restores_receipt_without_network(archived, monkeypatch):
    from paperflow import readpaper_sync as sync

    repo, vault, entry = archived
    atomic_json(repo / "catalog.json", {"schema_version": 1, "papers": [{**entry, "notes": []}]})
    prior = add_archived_paper(repo, vault, UID)
    config = dict(
        id="c",
        enabled=True,
        repository=str(repo),
        provider="chatgpt-web",
        branch="main",
        upstream="origin/main",
    )
    atomic_json(sync._file(vault, "config.json"), config)
    state = dict(
        id="c",
        revision="a" * 40,
        papers={},
        cloud_paused={UID: "b" * 64},
        cloud_retry={UID: {"attempts": 2}},
        errors={UID: "paused"},
        pending_pdfs=[UID],
        download_failures={UID: {"attempts": 2}},
    )
    atomic_json(sync._file(vault, "state.json"), state)
    monkeypatch.setattr(sync.cloud_bridge, "active", lambda v: True)
    monkeypatch.setattr(
        sync,
        "_git",
        lambda _, op, *args: {
            "remote": sync.cloud_bridge.ORIGIN,
            "symbolic-ref": "main",
            "rev-parse": "a" * 40,
            "status": "",
        }[op],
    )
    monkeypatch.setattr(
        sync.cloud_bridge, "request", lambda *_: pytest.fail("No SSH during local verification")
    )
    result = sync.recover_paper(vault, repo, UID)
    assert result["verified"] and result["pdf_sha256"] == prior["pdf_sha256"]
    recovered = sync.status(vault)
    assert recovered["papers"][UID]["pdf_sha256"] == entry["pdf_sha256"]
    for key in ("errors", "cloud_paused", "pending_pdfs", "download_failures", "cloud_retry"):
        assert UID not in recovered[key]
    (vault / prior["pdf_path"]).write_bytes(b"%PDF-damaged")
    atomic_json(sync._file(vault, "state.json"), state)
    with pytest.raises(ValueError):
        sync.recover_paper(vault, repo, UID)
    assert UID in sync.status(vault)["cloud_paused"]
