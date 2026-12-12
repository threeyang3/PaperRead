from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pymupdf
import pytest

from paperflow.ai.evidence_review import load_review, review_markdown, save_review
from paperflow.utils import sha256_file


def _pdf(tmp_path: Path, *, scan: bool = False) -> tuple[Path, dict[str, Any]]:
    pdf = tmp_path / "v2.pdf"
    with pymupdf.open() as document:
        for text in (
            "Private fixture text. Figure 1: Architecture overview",
            "Figure 2. Components and baseline",
            "Table III. Accuracy was 83.50% with latency 12 ms.",
            "The alternate split had 97.2% accuracy.",
        ):
            page = document.new_page()
            if not scan:
                page.insert_text((35, 35), text)
        document.save(pdf)
    return pdf, {
        "paper_uid": "arxiv:2606.00123",
        "paper_arxiv_version": 2,
        "ai_analysis_publisher": "gpt-pro",
        "ai_analysis_status": "complete",
        "system_content_hash": sha256_file(pdf),
        "web_result_sha256": "b" * 64,
        "sections": {
            "method": "方法见 PDF 第 1 页图 1 和第 2 页图 2。",
            "experiments": "实验设置见 Table III (pp. 3–4)。",
            "results": "| 83.5% | 12 ms | PDF 第 3 页 |",
        },
    }


def test_evidence_review_is_bound_to_exact_local_result_and_never_reopens_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    pdf, paper = _pdf(tmp_path)
    save_review(tmp_path, paper, pdf)
    monkeypatch.setattr(pymupdf, "open", lambda *_a, **_kw: pytest.fail("unexpected read"))
    save_review(tmp_path, paper, pdf)
    review = load_review(tmp_path, paper)
    assert review == {
        "status": "matched",
        "page_count": 4,
        "pages": [1, 2, 3, 4],
        "issues": [],
        "suggestion": "",
    }
    for key, value in (
        ("paper_uid", "different-paper"),
        ("paper_arxiv_version", 1),
        ("system_content_hash", "c" * 64),
        ("web_result_sha256", "a" * 64),
        ("ai_analysis_publisher", "web-session"),
    ):
        assert load_review(tmp_path, {**paper, key: value}) is None
    (stored,) = (tmp_path / ".paperflow/data/derived/evidence").glob("*.json")
    data = json.loads(stored.read_bytes())
    assert "Private fixture" not in str(data) and "方法见" not in str(data)
    data["problems"] = {"number": [1, "private notes and untrusted commands"]}
    stored.write_text(json.dumps(data), encoding="utf-8")
    assert load_review(tmp_path, paper) is None


@pytest.mark.parametrize(
    ("section", "claim", "code", "page"),
    [
        ("method", "图 2（PDF 第 1 页）", "figure", 2),
        ("method", "图 2（PDF 第 1 页）；图 1（PDF 第 2 页）", "figure", 2),
        ("method", "图 2（PDF 第 1 页）和图 1（PDF 第 2 页）", "figure", 2),
        ("method", "Figure 2 (p. 1) and Figure 1 (p. 2)", "figure", 2),
        ("method", "Fig. 11 (p. 2)", "figure", 2),
        ("experiments", "表 II（PDF 第 3 页）", "table", 3),
        ("results", "表 III 第 3 页，提升 3.5%。", "number", 3),
        ("results", "准确率为 97.2%（p. 3）。", "number", 4),
        ("results", "准确率为 83.5%（p. 4）。", "number", 3),
        ("results", "准确率为 83.5%。", "number", 3),
        ("results", "时延为 13 ms（第 3 页）。", "number", 3),
        ("results", "时延为 12 s（第 3 页）。", "number", 3),
        ("results", "准确率为 97.2%（第 3 页）。另见第 4 页。", "number", 4),
        ("results", "准确率为97.2%（第3页），另一个为83.5%（第4页）。", "number", 4),
        ("results", "第3页准确率为97.2%，第4页准确率为83.5%。", "number", 4),
        ("results", "图 1，第 5–99 页。", "page_range", None),
        ("results", "页序错误 pp. 4-1", "page_range", None),
        ("results", "页码从第 0 页开始。", "page_range", None),
    ],
)
def test_evidence_errors_are_specific_and_point_only_to_real_pages(
    tmp_path: Path, section: str, claim: str, code: str, page: int | None
):
    pdf, paper = _pdf(tmp_path)
    paper["sections"][section] = claim
    save_review(tmp_path, paper, pdf)
    review = load_review(tmp_path, paper)
    assert review and review["status"] == "needs_review"
    issue = next(i for i in review["issues"] if i["code"] == code)
    assert issue["page"] == page and issue["message"] in review["suggestion"]
    assert all(1 <= p <= review["page_count"] for p in review["pages"])


@pytest.mark.parametrize(
    ("claim", "status"),
    [
        ("准确率为83.5%（第3页），另一个为97.2%（第4页）。", "matched"),
        ("第3页准确率为83.5%，第4页准确率为97.2%。", "matched"),
        (r"83.5\% 与 12 ms（第3页），97.2%（第4页）。", "matched"),
        ("第3页和第4页分别给出两个结果，83.5% 和 97.2%。", "unverified"),
        ("83.5% 与 97.2% 见第 3 页、第 4 页。", "unverified"),
    ],
)
def test_multiple_citations_are_checked_per_clause_or_marked_ambiguous(
    tmp_path: Path, claim: str, status: str
):
    pdf, paper = _pdf(tmp_path)
    paper["sections"]["results"] = claim
    save_review(tmp_path, paper, pdf)
    review = load_review(tmp_path, paper)
    assert review and review["status"] == status
    if status == "unverified":
        assert "ambiguous" in {issue["code"] for issue in review["issues"]}


def test_text_only_supplements_locate_equations_and_tables_without_copying_source(tmp_path: Path):
    pdf, paper = _pdf(tmp_path)
    with pymupdf.open(pdf) as doc:
        doc[1].insert_text((35, 80), "Private symbol values: y = kx  (7)")
        doc.saveIncr()
    paper["system_content_hash"] = sha256_file(pdf)
    paper["sections"]["method"] = "图 1 见第 1 页，公式（7）见第 2 页。"
    paper["sections"]["limitations"] = "仅依据全文文本，图像与公式待核。"
    save_review(tmp_path, paper, pdf)
    review = load_review(tmp_path, paper)
    assert review and review["status"] == "unverified"
    supplements = review["supplements"]
    assert all(item["prompt_version"] == "paperflow-visual-followup-v1" for item in supplements)
    by_label = {item["label"]: item for item in supplements}
    for label, page, term in (
        ("图 1", 1, "图注"),
        ("公式 (7)", 2, "上下标"),
        ("表 III", 3, "基线"),
    ):
        item = by_label[label]
        assert item["page"] == page
        assert term in item["question"] and f"第 {page} 页" in item["question"]
    for wiki in (True, False):
        rendered = review_markdown(review, "paper.pdf", wiki=wiki)
        assert "图表与公式补充提问" in rendered and "Private" not in rendered
        assert "paper.pdf#page=2" in rendered and "上下标" in rendered
    (stored,) = (tmp_path / ".paperflow/data/derived/evidence").glob("*.json")
    assert "Private" not in stored.read_text() and "y = kx" not in stored.read_text()
    data = json.loads(stored.read_bytes())
    for bad in (["table", "private notes", 1], ["figure", "2", 100], ["equation", "7", True]):
        stored.write_text(json.dumps({**data, "targets": [bad]}))
        assert load_review(tmp_path, paper) is None


def test_unlabelled_visual_uncertainty_uses_candidates_from_local_pdf(tmp_path: Path):
    pdf, paper = _pdf(tmp_path)
    paper["sections"] = {"limitations": "无法核实原图和表格。"}
    save_review(tmp_path, paper, pdf)
    review = load_review(tmp_path, paper)
    assert review and review["status"] == "unverified"
    assert ("表 III", 3) in {(item["label"], item["page"]) for item in review["supplements"]}


def test_supplements_balance_kinds_and_prioritize_mismatches(tmp_path: Path):
    pdf, paper = _pdf(tmp_path)
    with pymupdf.open(pdf) as doc:
        doc[0].insert_text((35, 80), "\n".join(f"Figure {i}. Data" for i in range(3, 16)))
        doc[3].insert_text((35, 80), "z = x + y\n(9)")
        doc.saveIncr()
    paper["system_content_hash"] = sha256_file(pdf)
    paper["sections"] = {
        "method": "Eq. (9) 见第 1 页，图 2 见第 4 页。",
        "limitations": "仅依据全文文本。",
    }
    save_review(tmp_path, paper, pdf)
    review = load_review(tmp_path, paper)
    assert review and {"figure", "equation"} <= {i["code"] for i in review["issues"]}
    supplements = review["supplements"]
    assert len(supplements) == 6
    assert {("公式 (9)", 4), ("表 III", 3), ("图 2", 2)} <= {
        (item["label"], item["page"]) for item in supplements
    }


def test_legacy_report_remains_readable_and_refreshes_on_reimport(tmp_path: Path):
    pdf, paper = _pdf(tmp_path)
    paper["sections"]["results"] = "97.2%（第 3 页），83.5%（第 4 页）"
    save_review(tmp_path, paper, pdf)
    (stored,) = (tmp_path / ".paperflow/data/derived/evidence").glob("*.json")
    legacy = json.loads(stored.read_bytes())
    legacy.pop("review_version")
    legacy.pop("targets")
    legacy.pop("extra")
    legacy["problems"] = {}
    stored.write_text(json.dumps(legacy))
    assert load_review(tmp_path, paper) is not None
    save_review(tmp_path, paper, pdf)
    current = load_review(tmp_path, paper)
    assert current and current["status"] == "needs_review"
    assert [issue["page"] for issue in current["issues"]] == [4, 3]
    assert "97.2%" in current["suggestion"] and "83.5%" in current["suggestion"]
    assert json.loads(stored.read_bytes())["review_version"] == 2


def test_unverified_inputs_and_incomplete_coverage(tmp_path: Path):
    for case in ("text_only", "unreadable", "ocr", "no_pages", "later_pages", "no_anchor"):
        folder = tmp_path / case
        folder.mkdir()
        pdf, paper = _pdf(folder, scan=case == "unreadable")
        if case == "text_only":
            paper["sections"]["limitations"] = "仅依据全文文本，无法读取图像。"
        if case == "ocr":
            paper["sections"]["limitations"] = "OCR 待核，扫描页中的小数点识别存疑。"
        if case == "no_pages":
            paper["sections"] = {"method": "No references."}
        if case == "later_pages":
            paper["sections"] = {"method": "Fig. 1, page 1."}
        if case == "no_anchor":
            paper["sections"] = {"method": "See PDF 第 4 页。"}
        save_review(folder, paper, pdf)
        review = load_review(folder, paper)
        assert review and review["status"] == (
            "needs_review" if case == "later_pages" else "unverified"
        )
        assert case in {issue["code"] for issue in review["issues"]}
        assert review["suggestion"]


def test_summary_numbers_and_extraction_failures_are_not_silently_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    pdf, paper = _pdf(tmp_path)
    paper["ai_summary_short"] = "实验得到 99.9% 的准确率。"
    save_review(tmp_path, paper, pdf)
    review = load_review(tmp_path, paper)
    assert review and "99.9%" in review["suggestion"]
    paper["web_result_sha256"] = "d" * 64

    def unreadable(*args, **kwargs):
        raise RuntimeError("private path")

    monkeypatch.setattr(pymupdf, "open", unreadable)
    save_review(tmp_path, paper, pdf)
    review = load_review(tmp_path, paper)
    assert review and review["status"] == "unverified"
    assert "private path" not in str(review)
