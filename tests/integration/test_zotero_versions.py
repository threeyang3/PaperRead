from __future__ import annotations

import json
from pathlib import Path

import pymupdf
import pytest

from paperflow.ai.mock_adapter import MockAdapter
from paperflow.ai.web_exchange import prepare_zotero_prompt
from paperflow.application import PaperApplicationService
from paperflow.models import PaperMetadata
from paperflow.obsidian.artifacts import hub_links
from paperflow.obsidian.frontmatter import read_note, write_note
from paperflow.pdf_resolver import resolve_current_pdf, resolve_indexed_versions
from paperflow.utils import sha256_bytes
from paperflow.validation import validate_all
from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings
from paperflow.zotero.core_service import PaperFlowCoreService

UID = "arxiv:2606.00123"
KEY = "ABCD1234"


def _pdf(version: int, *, no_headings: bool = False) -> bytes:
    with pymupdf.open() as doc:
        groups = [
            ("Method", f"The model has {version + 1} layers."),
            ("3. Results", f"The accuracy increased to {85 + version}.5%."),
            ("Conclusion", f"We support {version + 1} domains."),
        ]
        for index, (heading, text) in enumerate(groups):
            page = doc.new_page()
            if index == 0:
                page.insert_text((42, 52), f"arXiv:2606.00123v{version} [cs.AI] 12 Dec 2026")
            if not no_headings:
                page.insert_text((42, 102), heading)
            page.insert_text((42, 142), text)
            if index == 1:
                page.insert_text(
                    (42, 180),
                    "The training pipeline was hosted on 16 nodes."
                    if version == 1
                    else "We held out an additional split of 2,000 target examples.",
                )
        return doc.tobytes()


def _store(core, pdf, version):
    paper = PaperMetadata(
        paper_uid=UID,
        paper_arxiv_id=UID[6:],
        paper_arxiv_version=version,
        paper_title=f"Version evidence v{version}",
        paper_abstract="Updated abstract" if version > 1 else "",
    )
    assert core.import_paper(paper.model_dump(mode="json"))["status"] == (
        "imported" if version == 1 else "manual-review"
    )
    return core.stage_pdf_chunk(
        UID,
        pdf,
        offset="0",
        total=str(len(pdf)),
        expected_sha256=sha256_bytes(pdf),
        filename="paper.pdf",
        item_key=KEY,
    )


def _analyze(root, version, pdf):
    prompt = prepare_zotero_prompt(root, UID, "chatgpt-web", sha256_bytes(pdf))
    prompt.pop("prompt")
    assert prompt["source_version"] == version
    analysis = (
        MockAdapter()
        .analyze(PaperMetadata(paper_uid=UID, paper_title="Evidence"), root / "unused")
        .model_dump(mode="json")
    )
    analysis["sections"]["method"] = f"这是方法 v{version} 的精读。"
    packet = {
        **prompt,
        "model": "Fixture",
        "analyzed_at": "2026-12-13T12:00:00+08:00",
        "analysis": analysis,
    }
    return PaperApplicationService(root).import_web_result(UID, packet).artifacts["record"]


def _vault(root):
    init_workspace(root)
    install_workspace_resources(root, load_workspace_settings(root)[1])
    core = PaperFlowCoreService(root, port=0)
    pdf = _pdf(1)
    assert _store(core, pdf, 1)["status"] == "stored"
    core.migration_results({"items": [{"paper_uid": UID, "item_key": KEY, "library_id": 1}]})
    return core, pdf


def _request(pdf1, pdf2):
    return {
        "confirmed": True,
        "item_key": KEY,
        "library_id": 1,
        "paper_uid": UID,
        "previous_version": 1,
        "previous_sha256": sha256_bytes(pdf1),
        "source_version": 2,
        "pdf_sha256": sha256_bytes(pdf2),
    }


def test_verified_revision_preserves_previous_assets_and_local_edits(tmp_path: Path):
    core, pdf1 = _vault(tmp_path)
    old = _analyze(tmp_path, 1, pdf1)
    links = hub_links(tmp_path, load_workspace_settings(tmp_path)[1], old)
    user = tmp_path / links["user_note"]
    user.write_text(user.read_text() + "\nprivate notes\n")
    hub = tmp_path / links["paper_hub"]
    properties, body = read_note(hub)
    properties.update(user_rating=4, user_added_tags=["personal"], tags=["paper", "extra"])
    write_note(
        hub,
        properties,
        body.replace("<!-- USER_NOTES_START -->", "<!-- USER_NOTES_START -->\ninline prose"),
    )
    paths = [
        tmp_path / old["paper_pdf_path"],
        user,
        *(tmp_path / old["layer_paths"][k] for k in ("ai", "raw")),
    ]
    original = [path.read_bytes() for path in paths]
    pdf2 = _pdf(2)
    assert _store(core, pdf2, 2)["status"] == "manual-review"
    assert core.paper(UID)["paper"]["paper_abstract"] == ""
    request = _request(pdf1, pdf2)
    assert core.confirm_version(request)["status"] == "upgraded"
    state = core.item_workspace(KEY)
    assert state["reading_status"]["analysis_status"] == "pending"
    assert state["paper"]["paper_abstract"] == "Updated abstract"
    assert state["paper"]["paper_title"].endswith("v2")
    report = state["reading_status"]["version_comparison"]
    assert report["previous_version"] == 1 and report["source_version"] == 2
    assert [row["status"] for row in report["changes"]] == ["changed"] * 3
    assert [row["after_page"] for row in report["changes"]] == [1, 2, 3]
    assert "86.5%" in report["changes"][1]["before"] and "87.5%" in report["changes"][1]["after"]
    previous = (tmp_path / report["previous_note_path"]).read_text()
    assert (
        "这是方法 v1 的精读" in previous
        and "inline prose" not in previous
        and "private notes" not in previous
    )
    assert "版本对比" in hub.read_text()
    assert validate_all(tmp_path) == []
    current = _analyze(tmp_path, 2, pdf2)
    assert current["user_rating"] == 4
    assert "personal" in current["user_added_tags"]
    assert "extra" in read_note(hub)[0]["tags"]
    assert "inline prose" in hub.read_text()
    assert core.item_workspace(KEY)["reading_status"]["version_comparison"] == report
    for projection in (
        hub.read_text(),
        (tmp_path / links["ai_analysis"]).read_text(),
        core.ai_markdown(UID)["content"],
    ):
        assert "版本对比 · v1 → v2" in projection and "87.5%" in projection
    assert [path.read_bytes() for path in paths] == original
    assert set(resolve_indexed_versions(tmp_path, UID)) == {1, 2}
    assert resolve_current_pdf(tmp_path, UID).path.read_bytes() == pdf2
    with pytest.raises(ValueError):
        core.confirm_version(request)
    assert validate_all(tmp_path) == []


def test_revision_confirmation_guards_and_missing_text(tmp_path: Path):
    core, pdf1 = _vault(tmp_path)
    _analyze(tmp_path, 1, pdf1)
    pdf2 = _pdf(2, no_headings=True)
    wrong = _pdf(3)
    _store(core, wrong, 2)
    with pytest.raises(ValueError, match="首页"):
        core.confirm_version(_request(pdf1, wrong))
    staged = _store(core, pdf2, 2)
    request = _request(pdf1, pdf2)
    for patch in (
        {"confirmed": 1},
        {"item_key": "UNKNOWN"},
        {"library_id": 2},
        {"source_version": 1},
        {"source_version": 3},
        {"previous_sha256": "0" * 64},
        {"pdf_sha256": sha256_bytes(pdf1)},
    ):
        with pytest.raises(ValueError):
            core.confirm_version({**request, **patch})
    assert resolve_current_pdf(tmp_path, UID).path.read_bytes() == pdf1
    (tmp_path / staged["path"]).write_bytes(wrong)
    with pytest.raises(RuntimeError, match="SHA-256"):
        core.confirm_version(request)
    _store(core, pdf2, 2)
    core.confirm_version(request)
    report = core.item_workspace(KEY)["reading_status"]["version_comparison"]
    assert all(row["status"] == "unverified" for row in report["changes"])
    _analyze(tmp_path, 2, pdf2)
    report = core.item_workspace(KEY)["reading_status"]["version_comparison"]
    assert (
        report["changes"][0]["source"] == "analysis" and "方法 v1" in report["changes"][0]["before"]
    )
    assert "仅对照两次解读" in core.ai_markdown(UID)["content"]
    (report_path,) = (tmp_path / ".paperflow/data/derived/revisions").glob("*.json")
    report_path.write_text(json.dumps({"untrusted": "text"}))
    assert not core.item_workspace(KEY)["reading_status"].get("version_comparison")


def test_upgrade_without_prior_analysis_guards_existing_paths_and_indexes(tmp_path: Path):
    from paperflow.annotations.pdf_versions import build_pdf_index
    from paperflow.pdf_resolver import pdf_index_path
    from paperflow.utils import safe_slug

    core, pdf1 = _vault(tmp_path)
    pdf2 = _pdf(2)
    _store(core, pdf2, 2)
    request = _request(pdf1, pdf2)
    record = core.paper(UID)["paper"]
    path = tmp_path / record["paper_pdf_path"]
    target = path.with_name("v2.pdf")
    target.write_bytes(pdf2)
    with pytest.raises(ValueError, match="目标路径"):
        core.confirm_version(request)
    assert target.read_bytes() == pdf2
    build_pdf_index(
        tmp_path,
        UID,
        [
            {"version": 1, "path": record["paper_pdf_path"]},
            {"version": 2, "path": target.relative_to(tmp_path).as_posix()},
        ],
        current_version=1,
    )
    with pytest.raises(ValueError, match="已有较新版本"):
        core.confirm_version(request)
    assert core.paper(UID)["paper"] == record
    assert target.read_bytes() == pdf2
    target.unlink()
    pdf_index_path(tmp_path, UID).unlink()

    snapshot = tmp_path / ".paperflow/data/papers/versions" / f"{safe_slug(UID)}-v1.json"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_bytes(b"private")
    with pytest.raises(ValueError, match="原有版本快照"):
        core.confirm_version(request)
    assert snapshot.read_bytes() == b"private" and not target.exists()
    assert core.paper(UID)["paper"] == record
    snapshot.unlink()

    assert core.confirm_version(request)["status"] == "upgraded"
    assert set(resolve_indexed_versions(tmp_path, UID)) == {1, 2}
    assert resolve_current_pdf(tmp_path, UID).path.read_bytes() == pdf2
    comparison = core.item_workspace(KEY)["reading_status"]["version_comparison"]
    assert comparison["previous_pdf_path"] == record["paper_pdf_path"]
    assert not comparison["previous_note_path"]
    assert json.loads(snapshot.read_bytes()) == record
    assert validate_all(tmp_path) == []


def test_upgrade_can_retry_after_failed_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import importlib

    from paperflow.pdf_resolver import pdf_index_path

    core, pdf1 = _vault(tmp_path)
    old = _analyze(tmp_path, 1, pdf1)
    pdf2 = _pdf(2)
    staged = _store(core, pdf2, 2)
    paths = [
        tmp_path / old["note_path"],
        tmp_path / old["json_path"],
        pdf_index_path(tmp_path, UID),
        *(tmp_path / old["layer_paths"][k] for k in ("user", "derived", "ai", "raw")),
    ]
    contents = [p.read_bytes() for p in paths]
    package = importlib.import_module("paperflow.pipeline.import_paper")
    write_json = package.atomic_json

    def fail(path, record):
        if path == paths[1] and record.get("paper_arxiv_version") == 2:
            raise OSError("failed to publish")
        return write_json(path, record)

    with monkeypatch.context() as patch:
        patch.setattr(package, "atomic_json", fail)
        with pytest.raises(OSError, match="failed to publish"):
            core.confirm_version(_request(pdf1, pdf2))
    assert [p.read_bytes() for p in paths] == contents
    assert resolve_current_pdf(tmp_path, UID).path.read_bytes() == pdf1
    assert (tmp_path / staged["path"]).read_bytes() == pdf2
    assert core.confirm_version(_request(pdf1, pdf2))["status"] == "upgraded"
    assert validate_all(tmp_path) == []


@pytest.mark.parametrize(
    ("before", "after", "status"),
    [
        ("Success 8 12", "Success 81 2", "changed"),
        ("Success 8 12", "Success   8    12", "same"),
        ("The model accuracy reached 91%.", "The model latency reached 10 ms.", "unverified"),
        ("Our accuracy on dataset X is 80%.", "Our recall on dataset X is 90%.", "unverified"),
        ("分类准确率达到 80%。", "平均时延达到 30 ms。", "unverified"),
    ],
)
def test_version_excerpts_preserve_numeric_boundaries_and_require_shared_context(
    before: str, after: str, status: str
):
    from paperflow.revisions import _sample

    sample = _sample("results", {"results": [(4, before)]}, {"results": [(5, after)]})
    assert sample["status"] == status
    assert sample["before_page"] == 4 and sample["after_page"] == 5
    assert sample["before"] == before and sample["after"] == " ".join(after.split())
