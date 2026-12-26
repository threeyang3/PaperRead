"""Research pages use local snapshots only and never generate new AI records."""

import hashlib

import pytest

from paperflow.obsidian.artifacts import artifact_path
from paperflow.obsidian.frontmatter import read_note, write_note
from paperflow.obsidian.note_renderer import render_paper
from paperflow.paths.service import vault_paper_record_path
from paperflow.reading import archive_snapshot
from paperflow.research_archive import repair_research_archive
from paperflow.utils import atomic_json, sha256_file
from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings
from paperflow.zotero.markdown import build_ai_markdown

UID = "arxiv:2503.03726"


@pytest.fixture
def older_vault(tmp_path):
    root = tmp_path / "vault"
    init_workspace(root)
    _, cfg = load_workspace_settings(root)
    install_workspace_resources(root, cfg)
    src = tmp_path / "paper"
    note = src / "notes/explainer.zh-CN.md"
    note.parent.mkdir(parents=True)
    note.write_text(
        "# 归档\n\n历史分析由 Example / test 生成于 2026-07-18T15:25:39+08:00。\n\n"
        "## 研究问题\n\n已有的正文\n\n## 主要贡献\n\n![[private]]\n\n"
        "## 方法\n\n<iframe src='other'>\n\n## 实验\n\n![track](https://example.org/a.png)\n\n"
        "## 结果\n\n```dataviewjs\n\n## 局限性\n\n结果仍需核实\n",
        encoding="utf-8",
    )
    path = "80 Attachments/Papers/2025/example/v2.pdf"
    pdf = root / path
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"%PDF-1.7\n")
    image = pdf.with_name("figure.png")
    image.write_bytes(b"png")
    record = {
        "paper_uid": UID,
        "paper_arxiv_id": UID.split(":")[1],
        "paper_arxiv_version": 2,
        "paper_year": 2025,
        "paper_title": "Example",
        "system_content_hash": sha256_file(pdf),
        "paper_pdf_path": path,
        "note_path": "10 Papers/2025/example.md",
        "ai_analysis_status": "pending",
        "ai_summary_short": "尚未执行 AI 分析。",
        "ai_recommendation": "待分析",
        "extraction": {
            "visual_assets": [
                {
                    "page": 2,
                    "kind": "architecture",
                    "path": image.relative_to(root).as_posix(),
                    "figure_number": "1",
                    "caption": "Original caption",
                }
            ]
        },
    }
    archive_snapshot(root, pdf, sha256_file(pdf), src / "source.pdf", src, [note])
    atomic_json(vault_paper_record_path(root, UID), record)
    hub = root / record["note_path"]
    fields = dict(record, type="paper", user_priority=2, tags=["paper", "local"])
    write_note(
        hub,
        fields,
        "# Local title\n\n> [!abstract] 一句话概述\n> 尚未执行 AI 分析。\n\n## 阅读建议\n\n待分析\n\n"
        "<!-- USER_NOTES_START -->\n> 尚未执行 AI 分析。\nprivate\n<!-- USER_NOTES_END -->\n",
    )
    return root, record, hub, artifact_path(root, cfg, record, "ai_analysis_note")


def test_repair_is_safe_idempotent_and_preserves_user_notes(older_vault):
    root, record, hub, analysis = older_vault
    before = hub.read_bytes()
    dry = repair_research_archive(root)
    assert dry["dry_run"] and dry["ok"] and dry["changed"] == 1
    assert not dry["backup"] and not analysis.exists() and before == hub.read_bytes()
    result = repair_research_archive(root, UID, apply=True)
    assert result["ok"] and result["changed"] == 1
    assert (root / result["backup"] / record["note_path"]).read_bytes() == before
    assert (
        hub.read_bytes().partition(b"<!-- USER_NOTES_START -->")[2]
        == before.partition(b"<!-- USER_NOTES_START -->")[2]
    )
    meta, body = read_note(hub)
    assert meta["user_priority"] == 2 and "local" in meta["tags"]
    assert "20 AI Analyses" in body and "figure.png" in body
    assert body.count("尚未执行 AI 分析") == 1
    assert body.count("[!abstract]") == 1 and "[!abstract] 研究档案" in body
    a_meta, a_body = read_note(analysis)
    assert "ai_overall_score" not in a_meta
    assert a_meta["analysis_content_hash"] == hashlib.sha256(a_body.encode()).hexdigest()
    for text in (a_body, build_ai_markdown(record, root=root)):
        for phrase in [
            "ReadPaper 历史分析",
            "Example / test",
            "2026-07-18",
            "已有的正文",
            "结果仍需核实",
            "figure.png",
            "Original caption",
            "https://arxiv.org/pdf/2503.03726v2",
        ]:
            assert phrase in text
        for unsafe in (
            "![[private]]",
            "<iframe",
            "![track]",
            "```dataviewjs",
            "尚未执行 AI 分析",
            "完整精读",
        ):
            assert unsafe not in text
    old = [p.read_bytes() for p in [hub, analysis]]
    replay = repair_research_archive(root, apply=True)
    assert replay["ok"] and replay["changed"] == 0 and not replay["backup"]
    assert [p.read_bytes() for p in [hub, analysis]] == old
    assert not list((root / ".paperflow/data/ai").rglob("*.json"))


@pytest.mark.parametrize("fault", ["hub", "pdf", "edited", "foreign", "missing-source"])
def test_conflict_leaves_all_projections_alone(older_vault, fault):
    root, record, hub, analysis = older_vault
    if fault == "hub":
        hub.write_bytes(hub.read_bytes().replace(b"USER_NOTES_END", b"INVALID_MARKER"))
    elif fault == "pdf":
        (root / record["paper_pdf_path"]).write_bytes(b"%PDF-modified")
    elif fault == "missing-source":
        next(
            (root / record["paper_pdf_path"]).with_suffix(".reading").rglob("explainer.zh-CN.md")
        ).unlink()
    else:
        repair_research_archive(root, apply=True)
        if fault == "foreign":
            write_note(analysis, {"type": "paper-ai-analysis", "paper_uid": "other"}, "keep")
        else:
            analysis.write_bytes(analysis.read_bytes() + b"\nmy notes\n")
    before = {p: p.read_bytes() for p in (hub, analysis) if p.exists()}
    report = repair_research_archive(root, apply=True)
    assert not report["ok"] and report["changed"] == 0 and not report["backup"]
    assert len(report["conflicts"]) == 1
    assert {p: p.read_bytes() for p in (hub, analysis) if p.exists()} == before


def test_regular_render_adds_archive_to_new_article(older_vault):
    root, record, hub, analysis = older_vault
    hub.unlink()
    render_paper(root, record, hub)
    assert "ReadPaper 历史分析" in read_note(hub)[1]
    assert "已有的正文" in read_note(analysis)[1]
    original = analysis.read_bytes()
    render_paper(root, record, hub)
    assert analysis.read_bytes() == original
    old_meta, text = read_note(analysis)
    write_note(analysis, {**old_meta, "user_added_tags": ["preserve"]}, text + "local edits\n")
    modified = analysis.read_bytes()
    with pytest.raises(ValueError, match="local edits"):
        render_paper(root, record, hub)
    assert analysis.read_bytes() == modified


def test_repair_retains_subsequent_mcp_updates(older_vault):
    from paperflow.mcp_analysis import write_mcp_projection

    root, record, _, analysis = older_vault
    assert repair_research_archive(root, apply=True)["changed"] == 1
    metadata, _ = read_note(analysis)
    for revision in ("first", "revised"):
        assert write_mcp_projection(
            root, analysis, record, metadata, "", f"## MCP\n\n{revision}", "en"
        )
        before = analysis.read_bytes()
        repeat = repair_research_archive(root, apply=True)
        assert repeat["ok"] and not repeat["changed"]
        assert analysis.read_bytes() == before
        body = read_note(analysis)[1]
        assert body.count("已有的正文") == 1
        assert body.count(revision) == 1 and body.count("## MCP") == 1


def test_on_demand_health_is_local_and_never_repairs_silently(older_vault, monkeypatch):
    from paperflow import stability

    root, record, hub, analysis = older_vault
    original = hub.read_bytes()
    state = {
        "enabled": True,
        "papers": {UID: {"pdf_sha256": record["system_content_hash"]}},
        "cloud_paused": {UID: "pending-review"},
        "pending_pdfs": ["arxiv:2401.01234"],
    }

    def unavailable(_):
        raise ValueError("offline")

    monkeypatch.setattr(stability, "check_core", unavailable)
    monkeypatch.setattr(stability, "status", lambda _: state)
    report = stability.inspect_archive(root, UID)
    assert report["core"] == "offline" and report["checked"] == report["issues"] == 1
    assert {"reading-page", "paused", "zotero-mapping"} <= set(report["first_issue"]["issues"])
    assert "private" not in str(report)
    assert hub.read_bytes() == original and not analysis.exists()
    with pytest.raises(ValueError, match="active sync"):
        stability.inspect_archive(root, "arxiv:2401.99999")
    assert repair_research_archive(root, UID, apply=True)["ok"]
    assert "reading-page" not in stability.inspect_archive(root, UID)["first_issue"]["issues"]
    (root / record["paper_pdf_path"]).write_bytes(b"bad")
    assert "pdf" in stability.inspect_archive(root, UID)["first_issue"]["issues"]
    summary = stability.inspect_archive(root, summary=True)
    assert summary["checked"] == summary["issues"] == 2 and "papers" not in summary
