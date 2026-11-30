from __future__ import annotations

import json
from pathlib import Path

from paperflow.zotero.markdown import build_ai_markdown, render_ai_projection


def _record(tmp_path: Path) -> None:
    path = tmp_path / ".paperflow/data/papers/arxiv_2504.16054.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "paper_uid": "arxiv:2504.16054",
                "paper_title_display": "π₀.₅: readable title",
                "paper_authors": ["Author A", "Author B", "Author C"],
                "paper_abs_url": "https://arxiv.org/abs/2504.16054",
                "ai_analysis_status": "complete",
                "ai_summary_short": "A concise summary.",
                "ai_method_family": ["Diffusion Policy"],
                "ai_contributions": ["Contribution one"],
                "user_reading_status": "deep_read",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_ai_markdown_keeps_metadata_in_frontmatter_and_omits_repeated_bio() -> None:
    text = build_ai_markdown({"paper_uid": "arxiv:1", "paper_title": "Title", "paper_authors": ["A", "B", "C"], "ai_summary_short": "Summary"})
    assert "authors:" in text
    assert "## 一句话概述" in text
    assert "A\nB" not in text
    assert "Summary" in text


def test_projection_is_non_overwriting_and_hashable(tmp_path: Path) -> None:
    _record(tmp_path)
    first = render_ai_projection(tmp_path, "arxiv:2504.16054", apply_changes=True)
    assert first["status"] == "written"
    second = render_ai_projection(tmp_path, "arxiv:2504.16054", apply_changes=False)
    assert second["status"] == "up-to-date"
    target = Path(first["path"])
    target.write_text(target.read_text(encoding="utf-8") + "\n我的 Zotero 个人修改\n", encoding="utf-8")
    third = render_ai_projection(tmp_path, "arxiv:2504.16054", apply_changes=True)
    assert third["status"] == "manual-review-required"


def test_projection_supports_both_targets_with_render_state(tmp_path: Path) -> None:
    _record(tmp_path)
    result = render_ai_projection(tmp_path, "arxiv:2504.16054", target="both", apply_changes=True)
    assert result["status"] == "written"
    assert len(result["paths"]) == 2
    assert Path(result["render_state"]).is_file()
    assert Path(result["paths"][0]).is_file()
    assert Path(result["paths"][1]).is_file()


def test_new_model_refreshes_unchanged_projection_and_preserves_empty_user_edit(tmp_path: Path) -> None:
    _record(tmp_path)
    uid = "arxiv:2504.16054"
    original = render_ai_projection(tmp_path, uid, apply_changes=True)
    state_path = Path(original["render_state"])
    state = json.loads(state_path.read_text(encoding="utf-8"))
    relative = Path(original["path"]).relative_to(tmp_path).as_posix()
    assert state["targets"][relative] == original["content_sha256"]
    state["targets"] = {"/Volumes/Old Machine/Vault/" + relative: original["content_sha256"]}
    state_path.write_text(json.dumps(state), encoding="utf-8")
    path = tmp_path / ".paperflow/data/papers/arxiv_2504.16054.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record.update(ai_analysis_provider="gemini-web", ai_analysis_model="Observed model")
    path.write_text(json.dumps(record), encoding="utf-8")
    assert render_ai_projection(tmp_path, uid, apply_changes=True)["status"] == "written"
    target = Path(original["path"])
    assert "analysis_model: Observed model" in target.read_text(encoding="utf-8")
    target.write_bytes(b"")
    assert render_ai_projection(tmp_path, uid, apply_changes=True)["status"] == "manual-review-required"


def test_full_analysis_sections_keep_evidence_and_unknowns_without_fabrication():
    record = {"paper_uid": "arxiv:2504.16054", "paper_title": "Paper",
              "sections": {"problem": "Research question", "contributions": ["Contribution"],
                           "method": "Equation $a=b$\n\nImplementation details",
                           "experiments": "Figure 7, ten trials", "results": "Exact scores unavailable",
                           "limitations": "Only three homes tested"},
              "ai_reproducibility_reason": "Training data unavailable"}
    text = build_ai_markdown(record)
    assert "Equation $a=b$\n\nImplementation details" in text
    assert "Figure 7, ten trials" in text
    assert "Exact scores unavailable" in text
    assert "Training data unavailable" in text
    assert "## 费曼问题" not in text
    assert build_ai_markdown(record) == text
