from __future__ import annotations

from pathlib import Path

import pytest
from jinja2 import FileSystemLoader, StrictUndefined
from jinja2.exceptions import SecurityError
from jinja2.sandbox import SandboxedEnvironment

from paperflow.data.user_store import load_user_record, merge_and_save_user_record
from paperflow.obsidian.artifacts import (
    apply_user_note_migration,
    ensure_ai_analysis_note,
    hub_links,
    plan_user_note_migration,
)
from paperflow.obsidian.view_model import (
    PAPER_VIEW_MODEL_CONTEXT_VERSION,
    build_paper_view_model,
    reading_view,
)
from paperflow.template_sets import TemplateSetManager
from paperflow.text_quality import short_title, title_aliases
from paperflow.utils import atomic_json
from paperflow.workspace import init_workspace, load_workspace_settings
from paperflow.workspace import install_workspace_resources
from paperflow.obsidian.note_renderer import render_paper
from paperflow.obsidian.frontmatter import read_note, write_note
from paperflow.validation import validate_all


def _record() -> dict:
    return {
        "paper_uid": "arxiv:2504.16054",
        "paper_arxiv_id": "2504.16054",
        "paper_title": r"$\pi_{0.5}$: a Vision-Language-Action Model",
        "paper_authors": ["Ada Lovelace"],
        "paper_pdf_path": "80 Attachments/Papers/2025/2504.16054/v1.pdf",
        "ai_summary_short": "摘要",
        "ai_recommendation": "建议",
        "ai_novelty_score": 4,
        "ai_novelty_reason": "证据",
        "ai_completeness_score": 4,
        "ai_completeness_reason": "证据",
        "ai_reproducibility_score": 3,
        "ai_reproducibility_reason": "证据",
        "ai_analysis_provider": "mock",
        "ai_analysis_model": "mock",
        "ai_analyzed_at": "2026-07-22T00:00:00+08:00",
        "sections": {},
        "version_change_note": "v1",
        "ai_analysis_prompt_version": "paper-analysis-v3",
    }


def test_short_title_and_aliases_preserve_source_and_user_override():
    record = {**_record(), "paper_display_title": "用户自定义标题", "user_display_title": "用户自定义标题", "aliases": ["我的别名"]}
    assert short_title(record["paper_title"]) == "π₀.₅"
    aliases = title_aliases(record)
    assert record["paper_title"] in aliases
    assert "arXiv 2504.16054" in aliases
    assert "用户自定义标题" in aliases
    assert "我的别名" in aliases


def test_view_model_is_versioned_and_nested(tmp_path: Path):
    init_workspace(tmp_path)
    _, settings = load_workspace_settings(tmp_path)
    model = build_paper_view_model(tmp_path, settings, _record())
    assert model["context_version"] == PAPER_VIEW_MODEL_CONTEXT_VERSION
    assert model["paper"]["display_title"].startswith("π₀.₅")
    assert model["analysis"]["summary_short"] == "摘要"
    assert model["links"]["user_note"].endswith(".notes.md")


def test_chinese_hub_and_reading_show_only_available_v5_content(tmp_path: Path):
    init_workspace(tmp_path)
    _, settings = load_workspace_settings(tmp_path)
    install_workspace_resources(tmp_path, settings)
    record = {
        **_record(), "note_path": "10 Papers/2025/reading.md", "ai_analysis_status": "complete",
    }
    note = tmp_path / record["note_path"]
    pdf = tmp_path / record["paper_pdf_path"]
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"%PDF-1.7")
    diagram = "```mermaid\nflowchart LR\n  A --> B\n```"
    table = "| 方案 | 任务 |\n| --- | --- |\n| A | 抓取 |"
    record["sections"] = {
        "problem": "### 全文速览与核心定位\n\n从多视角推断接触位置。",
        "contributions": ["贡献甲", "贡献乙"],
        "method": "### 方法核心分析\n\n编码视觉信息。\n\n### 核心配图导读\n\n- Figure 1\n\n" + diagram,
        "experiments": "留出测试场景。", "results": table, "limitations": "未评估透明物体。",
    }
    assets = []
    for page, kind in enumerate(("architecture", "result"), 1):
        image = pdf.with_name(f"fig{page}.png")
        image.write_bytes(b"image fixture")
        assets.append({
            "path": image.relative_to(tmp_path).as_posix(), "page": page,
            "figure_number": str(page), "caption": f"Original caption {page}.\nSecond line.",
            "kind": kind, "source_type": "pdf-crop",
        })
    url = "https://arxiv.org/html/2504.16054v1/overview.png"
    assets[0].update(source_type="arxiv-html", source_url=url)
    record["extraction"] = {"visual_assets": [
        assets[1], assets[0], assets[1], {**assets[0], "path": "missing.png"},
    ]}
    render_paper(tmp_path, record, note)
    _, hub = read_note(note)
    ai = tmp_path / hub_links(tmp_path, settings, record)["ai_analysis"]
    fields, body = read_note(ai)
    for page in (hub, body):
        assert "完整精读" in page and page.count("摘要") == 1
        assert page.count("Original caption 1.\n> Second line.") == 1
        assert url in page and "v1.pdf#page=1" in page
        assert "missing.png" not in page and "\n\n\n" not in page
    assert "## 阅读建议" in hub and "## 阅读建议" not in body
    assert fields["ai_recommendation"] == "建议"
    assert "fig2.png" not in hub and body.count("fig2.png") == 1
    assert "PDF 裁剪" in body and "v1.pdf#page=2" in body and "Original caption 2." in body
    assert "## 相关论文" not in hub and "## 相关资料" not in body
    assert "10 Papers/2025/reading|论文主页" in body and "20 AI Analyses/" not in body
    order = [
        "## 全文速览与核心定位", "- 贡献甲\n- 贡献乙", "## 方法核心分析", "### 核心配图导读",
        diagram, "fig1.png", "## 实验设计", table, "fig2.png", "未评估透明物体。",
    ]
    assert [body.index(item) for item in order] == sorted(body.index(item) for item in order)
    assert body.count("方法核心分析") == body.count("全文速览与核心定位") == 1
    assert record["sections"]["method"].startswith("### 方法核心分析")
    preview = TemplateSetManager(tmp_path).preview(
        "academic-zh", "AI Analysis.md", {**record, "_settings": settings}
    )
    assert preview.split() == body.split()


def test_chinese_reading_distinguishes_discussion_from_full_analysis(tmp_path: Path):
    init_workspace(tmp_path)
    _, settings = load_workspace_settings(tmp_path)
    install_workspace_resources(tmp_path, settings)
    record = {
        **_record(), "note_path": "10 Papers/2025/reading.md", "ai_analysis_status": "pending",
        "ai_summary_short": "尚未执行 AI 分析。", "ai_recommendation": "待分析",
        "system_content_hash": "a" * 64,
    }
    note = tmp_path / record["note_path"]
    ai = tmp_path / hub_links(tmp_path, settings, record)["ai_analysis"]
    render_paper(tmp_path, record, note)
    _, hub = read_note(note)
    assert "未分析" in hub and "待分析" not in hub and "## 阅读建议" not in hub
    assert "打开精读" not in hub and not ai.exists()
    assert "v1.pdf" not in hub
    preview = TemplateSetManager(tmp_path).preview(
        "academic-zh", "Paper Hub.md", {**record, "_settings": settings}
    )
    assert "20 AI Analyses" not in preview
    directory = (tmp_path / record["paper_pdf_path"]).with_suffix(".reading")
    atomic_json(directory / "turns/question.json", {
        "id": "q1", "paper_uid": record["paper_uid"], "pdf_sha256": record["system_content_hash"],
        "discussed_at": "2026-12-13T11:30:00+08:00", "local_date": "2026-12-13",
        "model": "test-model", "provider": "chatgpt-web", "section": "contributions",
        "question": "创新在哪里？", "answer": "引入多视角约束。",
    })
    (directory / "dialogue.md").write_text("讨论", encoding="utf-8")
    for _ in range(2):
        render_paper(tmp_path, record, note)
        _, hub = read_note(note)
        fields, body = read_note(ai)
        for page in (hub, body):
            assert "仅追问" in page and "完整精读" not in page
            assert "尚未执行" not in page and "## 阅读建议" not in page
            assert "研究质量判断" not in page and "## 核心方法" not in page
        assert "查看追问" in hub and "ai_overall_score" not in fields
        assert body.count("创新在哪里？") == body.count("引入多视角约束。") == 1
        assert "- **创新在哪里？**" not in body

    record["ai_analysis_status"] = "failed"
    render_paper(tmp_path, record, note)
    _, hub = read_note(note)
    _, body = read_note(ai)
    assert "分析失败 · 已保留追问" in hub and "查看追问" in hub
    assert "分析失败 · 已保留追问" in body and "引入多视角约束。" in body
    assert "研究质量判断" not in body


def test_reading_view_recognizes_only_complete_legacy_sections_without_a_vault():
    record = {
        **_record(),
        "sections": {
            "problem": "问题", "contributions": ["贡献"], "method": "### 方法核心分析\n\n方法",
            "experiments": "实验", "results": "结果", "limitations": "局限",
        },
        "extraction": {"visual_assets": [{
            "path": "image.png", "page": 2, "figure_number": "1", "caption": "Paper figure.",
        }]},
    }
    view = reading_view(None, record, {"results": ["后续问答"]})
    assert view["state"] == "complete" and view["has_replies"]
    assert not view["pdf"] and view["cover"] is None
    assert len(view["chapters"]) == 6 and not any(c["figures"] for c in view["chapters"])
    assert view["chapters"][2]["heading"] == "方法核心分析"
    assert view["chapters"][4]["replies"] == ["后续问答"]
    record["sections"]["contributions"] = [" "]
    assert reading_view(None, record, {})["state"] == "pending"
    assert reading_view(None, record, {"method": ["回答"]})["state"] == "discussion"


def test_custom_vault_analysis_template_still_takes_precedence(tmp_path: Path):
    init_workspace(tmp_path)
    _, settings = load_workspace_settings(tmp_path)
    install_workspace_resources(tmp_path, settings)
    legacy = tmp_path / "90 System/Templates/Paper Note Template.md"
    source = "# 我的旧模板\n\n{{ ai_summary_short }}\n\n{{ sections.method }}\n"
    legacy.write_text(source, encoding="utf-8")
    record = {**_record(), "ai_analysis_status": "complete", "sections": {"method": "测试方法"}}
    render_paper(tmp_path, record, tmp_path / "10 Papers/legacy.md")
    ai = tmp_path / hub_links(tmp_path, settings, record)["ai_analysis"]
    assert read_note(ai)[1] == "# 我的旧模板\n\n摘要\n\n测试方法\n"
    assert legacy.read_text(encoding="utf-8") == source


def test_user_note_migration_is_dry_run_then_reversible_without_source_loss(tmp_path: Path):
    init_workspace(tmp_path)
    note = tmp_path / "10 Papers/2025/2504.16054.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    original = "---\npaper_uid: arxiv:2504.16054\npaper_arxiv_id: 2504.16054\npaper_title: Test\n---\n\n# Test\n\n<!-- USER_NOTES_START -->\n我的实验想法\n<!-- USER_NOTES_END -->\n"
    note.write_text(original, encoding="utf-8")
    root, settings = load_workspace_settings(tmp_path)
    plan = plan_user_note_migration(root, settings)
    assert plan["count"] == 1
    assert not (tmp_path / "60 User Notes/2025/2504.16054.notes.md").exists()
    result = apply_user_note_migration(root, settings)
    assert result["changed"] == 1
    target = tmp_path / "60 User Notes/2025/2504.16054.notes.md"
    assert target.exists()
    assert "我的实验想法" in target.read_text(encoding="utf-8")
    assert "paperflow-user-note-migrated" in note.read_text(encoding="utf-8")

    # A repeated run may see a previously created target; it must reconcile
    # the Hub marker without replacing the user's target prose.
    note.write_text(original, encoding="utf-8")
    before = target.read_text(encoding="utf-8")
    repeated = apply_user_note_migration(root, settings)
    assert repeated["changed"] == 1
    assert repeated["conflicts"] == []
    assert target.read_text(encoding="utf-8") == before


def test_template_set_listing_and_sandbox(tmp_path: Path):
    init_workspace(tmp_path)
    manager = TemplateSetManager(tmp_path)
    assert {item["id"] for item in manager.list()} == {"academic-zh", "academic-en"}
    assert manager.validate()["ok"]
    env = SandboxedEnvironment(loader=FileSystemLoader(tmp_path), undefined=StrictUndefined)
    with pytest.raises(SecurityError):
        env.from_string("{{ ''.__class__.__mro__ }}").render()


def test_user_display_title_is_projected_to_hub(tmp_path: Path):
    init_workspace(tmp_path)
    _, settings = load_workspace_settings(tmp_path)
    install_workspace_resources(tmp_path, settings)
    note = tmp_path / "10 Papers/2025/2504.16054.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("---\nuser_display_title: My chosen title\n---\n\n<!-- USER_NOTES_START -->\n<!-- USER_NOTES_END -->\n", encoding="utf-8")
    render_paper(tmp_path, _record(), note)
    frontmatter, body = read_note(note)
    assert frontmatter["title"] == "My chosen title"
    assert "My chosen title" in body


def test_render_reconciles_sidecar_tags_and_later_user_edits(tmp_path: Path):
    init_workspace(tmp_path)
    install_workspace_resources(tmp_path, load_workspace_settings(tmp_path)[1])
    record = _record()
    note = tmp_path / "10 Papers/2025/2504.16054.md"
    render_paper(tmp_path, record, note)
    metadata, body = read_note(note)
    metadata.update(tags="reading-group", user_added_tags=["from-hub"])
    write_note(note, metadata, body)
    merge_and_save_user_record(tmp_path, record, {"user_added_tags": ["from-sidecar"]})

    for expected in (["paper", "reading-group"], ["paper"]):
        for _ in range(2):
            render_paper(tmp_path, record, note)
            metadata, body = read_note(note)
            assert metadata["tags"] == expected
            assert metadata["user_added_tags"] == ["from-sidecar", "from-hub"]
            assert load_user_record(tmp_path, record).user["user_added_tags"] == metadata["user_added_tags"]
        metadata["tags"] = []
        write_note(note, metadata, body)


@pytest.mark.parametrize("trailing", [
    "<!-- USER_NOTES_START -->second<!-- USER_NOTES_END -->",
    "<!-- USER_NOTES_START -->unfinished",
    "<!-- USER_NOTES_END -->",
])
def test_ambiguous_user_notes_are_not_replaced_or_migrated(tmp_path: Path, trailing: str):
    init_workspace(tmp_path)
    settings = load_workspace_settings(tmp_path)[1]
    install_workspace_resources(tmp_path, settings)
    note = tmp_path / "10 Papers/2025/2504.16054.md"
    record = _record()
    write_note(note, record, "<!-- USER_NOTES_START -->first<!-- USER_NOTES_END -->\n" + trailing)
    before = note.read_bytes()
    assert any("ambiguous user note markers" in error for error in validate_all(tmp_path))
    with pytest.raises(RuntimeError, match="Unsafe merge"):
        render_paper(tmp_path, record, note)
    result = apply_user_note_migration(tmp_path, settings)
    assert not result["changed"] and result["conflicts"]
    assert note.read_bytes() == before


def test_migration_keeps_both_notes_when_their_text_differs(tmp_path: Path):
    init_workspace(tmp_path)
    settings = load_workspace_settings(tmp_path)[1]
    note = tmp_path / "10 Papers/2025/2504.16054.md"
    target = tmp_path / "60 User Notes/2025/2504.16054.notes.md"
    record = _record()
    write_note(note, record, "<!-- USER_NOTES_START -->private idea<!-- USER_NOTES_END -->")
    write_note(target, {"type": "paper-user-note", "paper_uid": record["paper_uid"]}, "different text")
    before = {path: path.read_bytes() for path in (note, target)}
    plan = plan_user_note_migration(tmp_path, settings)
    assert plan["count"] == 0 and plan["conflicts"][0]["reason"] == "target-content-differs"
    result = apply_user_note_migration(tmp_path, settings)
    assert result["changed"] == 0
    assert result["conflicts"][0]["reason"] == "target-content-differs"
    assert all(path.read_bytes() == original for path, original in before.items())


def test_ai_snapshot_projects_recommendation_and_provenance_to_properties(
    tmp_path: Path,
):
    init_workspace(tmp_path)
    _, settings = load_workspace_settings(tmp_path)
    install_workspace_resources(tmp_path, settings)
    record = {
        **_record(),
        "note_path": "10 Papers/2025/π0.5-2504.16054.md",
        "ai_relevance_score": 5,
        "ai_analysis_profile": "full_analysis",
    }
    result = ensure_ai_analysis_note(
        tmp_path,
        settings,
        record,
        """# π₀.₅: a Vision-Language-Action Model

> [!abstract] 一句话概述
> 摘要

## 阅读建议

建议

## 论文解决的问题

问题说明

> [!info]- 版本与 AI 来源
> 当前版本 v1。
> 提供方：mock；模型：mock；Prompt：paper-analysis-v3；时间：2026-07-22T00:00:00+08:00。
""",
    )
    frontmatter, body = read_note(tmp_path / result["path"])
    assert frontmatter["ai_recommendation"] == "建议"
    assert frontmatter["ai_analysis_provider"] == "mock"
    assert "## 阅读建议" not in body
    assert "版本与 AI 来源" not in body
    assert "## 论文解决的问题" in body
    assert "\n\n\n" not in body


def test_successful_render_clears_stale_manual_review_state(tmp_path: Path):
    init_workspace(tmp_path)
    _, settings = load_workspace_settings(tmp_path)
    install_workspace_resources(tmp_path, settings)
    note = tmp_path / "10 Papers/2025/2504.16054.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(
        "---\n"
        "paper_uid: arxiv:2504.16054\n"
        "system_requires_manual_review: true\n"
        "system_error: stale merge review\n"
        "---\n\n"
        "# old hub\n\n"
        "<!-- paperflow-user-note-migrated source=legacy sha256=abc -->\n",
        encoding="utf-8",
    )
    render_paper(
        tmp_path,
        {
            **_record(),
            "system_requires_manual_review": True,
            "system_error": "stale merge review",
        },
        note,
    )
    frontmatter, _ = read_note(note)
    assert frontmatter["system_requires_manual_review"] is False
    assert frontmatter["system_error"] == ""


def test_validation_accepts_migrated_hub_marker(tmp_path: Path):
    init_workspace(tmp_path)
    note = tmp_path / "10 Papers/2025/2504.16054.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(
        "---\n"
        "type: paper\n"
        "paper_uid: arxiv:2504.16054\n"
        "user_reading_status: inbox\n"
        "user_learning_status: none\n"
        "user_reproduction_status: none\n"
        "user_added_tags: []\n"
        "paper_authors: []\n"
        "paper_categories: []\n"
        "ai_topics: []\n"
        "ai_method_family: []\n"
        "ai_task_types: []\n"
        "ai_robot_platforms: []\n"
        "ai_datasets: []\n"
        "ai_baselines: []\n"
        "ai_topic_links: []\n"
        "ai_method_links: []\n"
        "ai_dataset_links: []\n"
        "paper_cites: []\n"
        "paper_citation_ids: []\n"
        "ai_related_papers: []\n"
        "paper_has_code: false\n"
        "paper_has_project_page: false\n"
        "paper_has_dataset: false\n"
        "user_favorite: false\n"
        "system_requires_manual_review: false\n"
        "paper_arxiv_version: 1\n"
        "ai_relevance_score: 0\n"
        "ai_novelty_score: 0\n"
        "ai_completeness_score: 0\n"
        "ai_reproducibility_score: 0\n"
        "ai_overall_score: 0\n"
        "user_priority: 3\n"
        "user_rating: 0\n"
        "---\n\n"
        "# Hub\n\n"
        "<!-- paperflow-user-note-migrated source=legacy sha256=abc -->\n",
        encoding="utf-8",
    )
    assert not [error for error in validate_all(tmp_path) if "user note markers" in error]


def test_validation_accepts_legacy_migrated_user_note_link(tmp_path: Path):
    init_workspace(tmp_path)
    user_note = tmp_path / "60 User Notes/2025/2504.16054.notes.md"
    user_note.parent.mkdir(parents=True, exist_ok=True)
    user_note.write_text(
        "---\n"
        "type: paper-user-note\n"
        "paper_uid: arxiv:2504.16054\n"
        "---\n\n# 我的笔记\n",
        encoding="utf-8",
    )
    note = tmp_path / "10 Papers/2025/2504.16054.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(
        "---\n"
        "type: paper\n"
        "paper_uid: arxiv:2504.16054\n"
        "user_reading_status: inbox\n"
        "user_learning_status: none\n"
        "user_reproduction_status: none\n"
        "user_added_tags: []\n"
        "paper_authors: []\n"
        "paper_categories: []\n"
        "ai_topics: []\n"
        "ai_method_family: []\n"
        "ai_task_types: []\n"
        "ai_robot_platforms: []\n"
        "ai_datasets: []\n"
        "ai_baselines: []\n"
        "ai_topic_links: []\n"
        "ai_method_links: []\n"
        "ai_dataset_links: []\n"
        "paper_cites: []\n"
        "paper_citation_ids: []\n"
        "ai_related_papers: []\n"
        "paper_has_code: false\n"
        "paper_has_project_page: false\n"
        "paper_has_dataset: false\n"
        "user_favorite: false\n"
        "system_requires_manual_review: false\n"
        "paper_arxiv_version: 1\n"
        "ai_relevance_score: 0\n"
        "ai_novelty_score: 0\n"
        "ai_completeness_score: 0\n"
        "ai_reproducibility_score: 0\n"
        "ai_overall_score: 0\n"
        "user_priority: 3\n"
        "user_rating: 0\n"
        "---\n\n"
        "# Hub\n\n"
        "> 已迁移到 [[60 User Notes/2025/2504.16054.notes]]。\n",
        encoding="utf-8",
    )
    assert not [error for error in validate_all(tmp_path) if "user note markers" in error]


def test_validation_accepts_current_my_notes_link(tmp_path: Path):
    init_workspace(tmp_path)
    user_note = tmp_path / "60 User Notes/2025/2504.16054.notes.md"
    user_note.parent.mkdir(parents=True, exist_ok=True)
    user_note.write_text(
        "---\n"
        "type: paper-user-note\n"
        "paper_uid: arxiv:2504.16054\n"
        "---\n\n# 我的笔记\n",
        encoding="utf-8",
    )
    note = tmp_path / "10 Papers/2025/2504.16054.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(
        "---\n"
        "type: paper\n"
        "paper_uid: arxiv:2504.16054\n"
        "user_reading_status: inbox\n"
        "user_learning_status: none\n"
        "user_reproduction_status: none\n"
        "user_added_tags: []\n"
        "paper_authors: []\n"
        "paper_categories: []\n"
        "ai_topics: []\n"
        "ai_method_family: []\n"
        "ai_task_types: []\n"
        "ai_robot_platforms: []\n"
        "ai_datasets: []\n"
        "ai_baselines: []\n"
        "ai_topic_links: []\n"
        "ai_method_links: []\n"
        "ai_dataset_links: []\n"
        "paper_cites: []\n"
        "paper_citation_ids: []\n"
        "ai_related_papers: []\n"
        "paper_has_code: false\n"
        "paper_has_project_page: false\n"
        "paper_has_dataset: false\n"
        "user_favorite: false\n"
        "system_requires_manual_review: false\n"
        "paper_arxiv_version: 1\n"
        "ai_relevance_score: 0\n"
        "ai_novelty_score: 0\n"
        "ai_completeness_score: 0\n"
        "ai_reproducibility_score: 0\n"
        "ai_overall_score: 0\n"
        "user_priority: 3\n"
        "user_rating: 0\n"
        "---\n\n# Hub\n\n- 我的笔记：[[60 User Notes/2025/2504.16054.notes]]\n",
        encoding="utf-8",
    )
    assert not [error for error in validate_all(tmp_path) if "user note markers" in error]


def test_validation_ignores_paper_redirects(tmp_path: Path):
    init_workspace(tmp_path)
    redirect = tmp_path / "10 Papers/2025/2504.16054.md"
    redirect.parent.mkdir(parents=True, exist_ok=True)
    redirect.write_text(
        "---\n"
        "type: paper-redirect\n"
        "paperflow_redirect: true\n"
        "paper_uid: arxiv:2504.16054\n"
        "---\n\n"
        "# Moved\n\n[[10 Papers/2025/π0.5-2504.16054]]\n",
        encoding="utf-8",
    )
    assert not [error for error in validate_all(tmp_path) if str(redirect) in error]


def test_validation_ignores_generated_paper_hub_readme(tmp_path: Path):
    init_workspace(tmp_path)
    readme = tmp_path / "10 Papers/README.md"
    readme.parent.mkdir(parents=True, exist_ok=True)
    readme.write_text(
        "---\n"
        "type: system-guide\n"
        "paperflow_generated: true\n"
        "---\n\n# 论文库导航\n",
        encoding="utf-8",
    )
    assert not [error for error in validate_all(tmp_path) if str(readme) in error]
