from __future__ import annotations

import hashlib

import pytest

from paperflow.mcp_analysis import mcp_markdown, sync_mcp_analysis
from paperflow.obsidian.artifacts import artifact_path, ensure_ai_analysis_note
from paperflow.obsidian.frontmatter import read_note, write_note
from paperflow.obsidian.note_renderer import render_paper
from paperflow.reading import archive_snapshot, load_reading
from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings
from paperflow.zotero.markdown import build_ai_markdown


def _entry(text, *, key="a", rev=1, title="泛化能力"):
    name = "paperflow-mcp-" + key * 32
    body = (
        f'<a name="{name}"></a>\n\n## {title}\n\n'
        f"PaperFlow · 2026-12-26 11:38:49（北京时间） · 第 {rev} 版\n\n{text}"
    )
    digest = hashlib.sha256(body.encode()).hexdigest()
    return f"<!-- {name} v{rev} {digest} -->\n{body}\n<!-- /{name} -->\n"


@pytest.fixture()
def workspace(tmp_path):
    root = tmp_path / "vault"
    init_workspace(root)
    _, settings = load_workspace_settings(root)
    install_workspace_resources(root, settings)
    record = {
        "paper_uid": "arxiv:2504.16054",
        "paper_arxiv_id": "2504.16054",
        "paper_title": "π0.5",
        "paper_year": 2025,
        "ai_analysis_status": "pending",
        "ai_summary_short": "尚未执行 AI 分析。",
        "ai_recommendation": "待分析",
        "note_path": "10 Papers/2025/pi05.md",
        "paper_pdf_path": "80 Attachments/Papers/2025/pi05/v1.pdf",
        "system_content_hash": "a" * 64,
    }
    source = tmp_path / "repository"
    (source / "notes").mkdir(parents=True)
    pdf = root / record["paper_pdf_path"]
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-1.7")

    def publish(**notes):
        for name, text in notes.items():
            (source / "notes" / f"{name}.md").write_text(text, encoding="utf-8")
        archive_snapshot(
            root,
            pdf,
            record["system_content_hash"],
            source / "main.pdf",
            source,
            sorted((source / "notes").glob("*.md")),
        )

    ai = artifact_path(root, settings, record, "ai_analysis_note")
    return root, settings, record, ai, publish


def test_create_revise_append_multiple_entries_in_current_pdf(workspace):
    root, settings, record, ai, publish = workspace
    hub = root / record["note_path"]
    publish(**{"paperflow-analysis": _entry("初始分析")})
    render_paper(root, record, hub)
    assert read_note(ai)[1].count("初始分析") == 1
    meta, summary = read_note(hub)
    assert "20 AI Analyses/" in summary and "已同步 MCP 分析与讨论" in summary
    assert "未分析" not in summary and "尚未执行 AI 分析" not in summary
    assert meta["ai_analysis_status"] == "pending"
    assert "ai_overall_score" not in read_note(ai)[0]
    publish(**{"paperflow-analysis": _entry("第二版内容", rev=2)})
    assert sync_mcp_analysis(root, settings, record)
    assert "初始分析" not in read_note(ai)[1]
    publish(
        **{
            "paperflow-analysis": _entry("第二版内容\n\n### 延伸讨论\n\n掉落原因", rev=3),
            "explainer.zh-CN": "已有精读内容\n\n" + _entry("另一篇分析", key="b"),
            "dialogue": _entry("**问题**\n\n语义理解？\n\n**讨论**\n\n排除偶然。", key="c"),
        }
    )
    assert sync_mcp_analysis(root, settings, record)
    original = ai.read_bytes()
    render_paper(root, record, hub)
    assert not sync_mcp_analysis(root, settings, record)
    assert ai.read_bytes() == original
    for text in (read_note(ai)[1], build_ai_markdown(record, root=root)):
        for expected in ("语义理解？", "另一篇分析", "第二版内容", "掉落原因", "第 3 版"):
            assert text.count(expected) == 1
        assert "已有精读内容" not in text and "初始分析" not in text
    assert not list((root / ".paperflow/data/ai").rglob("*.json"))


def test_publication_does_not_replace_structured_analysis_or_local_edits(workspace):
    root, settings, record, ai, publish = workspace
    record.update(
        ai_analysis_status="complete",
        ai_summary_short="本地摘要",
        ai_overall_score=4,
        sections={"problem": "本地结构化正文"},
    )
    hub = root / record["note_path"]
    render_paper(root, record, hub)
    fields, body = read_note(ai)
    fields.update(user_priority=2, tags=["自定义"])
    write_note(ai, fields, body)
    publish(dialogue=_entry("公开讨论"))
    assert sync_mcp_analysis(root, settings, record)
    render_paper(root, record, hub)
    assert "本地结构化正文" in read_note(ai)[1]
    with ai.open("a", encoding="utf-8") as fp:
        fp.write("\n<!-- USER_NOTES_START -->仅本机<!-- USER_NOTES_END -->\n")
    publish(dialogue=_entry("已修订讨论", rev=2))
    render_paper(root, record, hub)
    fields, body = read_note(ai)
    assert fields["user_priority"] == 2 and fields["tags"] == ["自定义"]
    assert fields["ai_overall_score"] == 4
    assert all(item in body for item in ("本地结构化正文", "仅本机", "已修订讨论"))
    assert "公开讨论" not in body
    assert not sync_mcp_analysis(root, settings, record)
    assert "仅本机" not in build_ai_markdown(record, root=root)
    assert all("仅本机" not in p.read_text() for p in load_reading(root, record)[0])


def test_rejects_damaged_duplicate_or_foreign_notes(workspace):
    root, settings, record, ai, publish = workspace
    publish(dialogue=_entry("公开讨论"))
    assert sync_mcp_analysis(root, settings, record)
    ai.write_text(ai.read_text().replace("公开讨论", "本机修改"))
    original = ai.read_bytes()
    with pytest.raises(ValueError, match="local MCP section"):
        sync_mcp_analysis(root, settings, record)
    assert ai.read_bytes() == original
    write_note(
        ai,
        {"type": "paper-ai-analysis", "paper_uid": "other", "system_generated": True},
        "其他文章",
    )
    with pytest.raises(ValueError, match="generated note"):
        sync_mcp_analysis(root, settings, record)
    for broken in (
        _entry("损坏").replace("损坏", "改动"),
        _entry("重复") * 2,
        _entry("缺失").split("<!-- /")[0],
    ):
        publish(dialogue=broken)
        with pytest.raises(ValueError, match="journal"):
            sync_mcp_analysis(root, settings, record)
    assert read_note(ai)[1] == "其他文章"


def test_no_pdf_preserves_projection_then_adds_pdf_navigation(workspace, tmp_path):
    root, settings, record, ai, publish = workspace
    record.pop("paper_pdf_path")
    source = tmp_path / "dialogue.md"
    source.write_text(_entry("早于原文的记录"), encoding="utf-8")
    hub = root / record["note_path"]
    render_paper(root, record, hub)
    assert sync_mcp_analysis(root, settings, record, notes=[source])
    for _ in range(2):
        render_paper(root, record, hub)
        assert not sync_mcp_analysis(root, settings, record, notes=[source])
    assert read_note(ai)[1].count("论文主页") == 1
    assert "已同步 MCP" in read_note(hub)[1]
    record["paper_pdf_path"] = "80 Attachments/Papers/2025/pi05/v1.pdf"
    publish(dialogue=_entry("早于原文的记录"))
    render_paper(root, record, hub)
    assert read_note(ai)[1].count("原文 PDF") == 1


@pytest.mark.parametrize("separator", ["/", "\\"])
def test_legacy_copy_is_adopted_once_and_preserves_page_links(workspace, separator):
    root, settings, record, ai, publish = workspace
    publish(**{"paperflow-analysis": _entry("初版\n\n\n追加讨论")})
    source = load_reading(root, record)[0][0].relative_to(root).with_suffix("").as_posix()
    original = source.replace("/", separator)
    pdf = record["paper_pdf_path"].replace("/", separator)
    legacy = (
        f"# 泛化能力\n\n[[{pdf}#page=9|第 9 页]]\n\n"
        f"ChatGPT 网页端 · [[{original}|本地归档原稿]] · [第 1 版](https://example.org/#paperflow-mcp-{'a' * 32})\n\n"
        "初版\n\n追加讨论"
    )
    ensure_ai_analysis_note(root, settings, record, legacy)
    publish(**{"paperflow-analysis": _entry("新版\n\n后续讨论", rev=2)})
    assert sync_mcp_analysis(root, settings, record)
    assert not sync_mcp_analysis(root, settings, record)
    body = read_note(ai)[1]
    assert f"[[{record['paper_pdf_path']}#page=9|第 9 页]]" in body
    assert f"[[{source}|本地归档原稿]]" in body
    assert "新版" in body and "初版" not in body
    assert body.count("泛化能力") == 1


def test_legacy_windows_link_to_another_archive_does_not_replace_text(workspace):
    root, settings, record, ai, publish = workspace
    publish(**{"paperflow-analysis": _entry("原有分析")})
    other = root / "other.reading" / "paperflow-analysis.md"
    other.parent.mkdir()
    other.write_text(_entry("原有分析"), encoding="utf-8")
    legacy = (
        "# 泛化能力\n\n[[paper.pdf#page=9|第 9 页]]\n\n"
        "ChatGPT 网页端 · [[other.reading\\paperflow-analysis|本地归档原稿]] · "
        f"[第 1 版](https://example.org/#paperflow-mcp-{'a' * 32})\n\n原有分析"
    )
    ensure_ai_analysis_note(root, settings, record, legacy)
    publish(**{"paperflow-analysis": _entry("新版", rev=2)})
    assert sync_mcp_analysis(root, settings, record)
    body = read_note(ai)[1]
    assert legacy in body and "新版" in body


def test_embeds_and_plugins_are_inert_and_journal_bytes_stay_verifiable(workspace):
    root, settings, record, ai, publish = workspace
    payload = (
        "![tracking](https://example.org/1.png) ![[private]] [go](file:///secret) "
        "<img src=x> [[target]] [论文](https://example.org/a.pdf)\n"
        "```dataviewjs\ncode\n```\n~~~dataviewjs\ncode\n~~~\n`$= dv.foo()`\n[PDF](../main.pdf)"
    )
    journal = _entry(payload)
    publish(dialogue="[PDF](../main.pdf)\n\n" + journal)
    notes = load_reading(root, record)[0]
    assert journal in notes[0].read_text() and "v1.pdf" in notes[0].read_text()
    safe = mcp_markdown(notes)
    assert "[论文](https://example.org/a.pdf)" in safe
    for active in ("[[", "![", "<img", "`", "~~~", "](file:", "](../main"):
        assert active not in safe
