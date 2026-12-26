"""Summarize grounded citations, without inferring how much text the model saw."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

_LABELS = {
    "method": "方法",
    "results": "实验结果",
    "limitations": "局限",
    "appendix": "附录",
    "figures": "原图",
}
_DETAILS = {
    "evidence": "在所引页找到了可对照的文字线索。",
    "missing": "未找到可核对的引用。",
    "unverified": "引用或数值归属仍需核对。",
    "unknown": "文字层不足或超出抽查范围，无法判断。",
}
_QUESTIONS = {
    "method": "请从方法部分选一个具体例子，补充输入、关键步骤和输出，列出对应小节、图号或公式号。",
    "results": "请按同一实验设置核对原表，逐行列出方法、基线、数据集、指标、单位、方向及数值，并纠正归属错误。",
    "limitations": "请找出作者明确说明的局限、失败条件或反例，并把你的推断单独列出。",
    "appendix": "请检查附录中的补充实验、消融与失败案例，指出它们是否改变正文结论。",
    "figures": "请对照原始图像核实子图、坐标轴、图例和关键趋势，说明仅凭图注无法确认的细节。",
}
_PROMPT_VERSION = "paperflow-coverage-followup-v1"
_REFERENCES = re.compile(
    r"^(?:(?:\d+|[ivxlcdm]+)[.)、]?\s*)?(?:references|bibliography|参考文献)\s*[:：.]?$", re.I
)
_APPENDIX = re.compile(
    r"^(?:(?:[a-z]|\d+)[.)、]?\s+)?(?:appendix|appendices|supplementary (?:material|information)|附录|补充材料)"
    r"(?:$|[ :：.\-]|[A-Z0-9](?:$|[ :：.]))",
    re.I,
)
_MENTIONS_APPENDIX = re.compile(r"附录|补充材料|appendix|appendices|supplementary", re.I)
_QUOTE = re.compile(r'[“「『"]([^”」』"\n]{6,180})[”」』"]')


class CitationCoverage:
    def __init__(self) -> None:
        self.in_references = False
        self.in_appendix = False
        self.appendix: set[int] = set()
        self.text: dict[int, str] = {}
        self.hints: dict[str, set[int]] = defaultdict(set)
        self.evidence: dict[str, set[int]] = defaultdict(set)
        self.uncertain: set[str] = set()

    def body(self, page: int, text: str) -> str:
        """Keep material before a bibliography and after a subsequent appendix heading."""
        kept = []
        for line in text.splitlines():
            stripped = line.strip()
            if _REFERENCES.fullmatch(stripped):
                self.in_references, self.in_appendix = True, False
            elif _APPENDIX.match(stripped):
                self.in_references, self.in_appendix = False, True
            if self.in_references:
                continue
            if self.in_appendix:
                self.appendix.add(page)
            kept.append(line)
        body = "\n".join(kept)
        self.text[page] = " ".join(body.casefold().split())
        return body

    def quotations(self, line: str, refs: set[int]) -> set[int]:
        """Allow brief exact quotations in textual sections without numbered figures."""
        found: set[int] = set()
        for match in _QUOTE.finditer(line):
            phrase = " ".join(match[1].casefold().split())
            if len(re.findall(r"[a-z]", phrase)) < 12 and len(re.findall(r"[一-鿿]", phrase)) < 6:
                continue
            found.update(page for page in refs if phrase in self.text[page])
        return found

    def observe(
        self, section: str, line: str, refs: set[int], matched: set[int], disputed: bool
    ) -> None:
        categories = []
        if section in ("results", "method", "limitations"):
            categories.append(section)
        if _MENTIONS_APPENDIX.search(line) or matched & self.appendix:
            categories.append("appendix")
        for key in categories:
            eligible = {p for p in refs if self.text[p]}
            self.hints[key].update(eligible)
            if disputed or (refs and not eligible):
                self.uncertain.add(key)
            else:
                self.evidence[key].update(matched & self.appendix if key == "appendix" else matched)

    def report(self, figures: set[int], *, unavailable: bool) -> dict[str, list[Any]]:
        # Store only category codes, states and bounded page numbers. Human-facing
        # labels and prompts are always projected from the trusted constants above.
        report: dict[str, list[Any]] = {}
        for key in _LABELS:
            evidence, hints = self.evidence[key], self.hints[key]
            if unavailable:
                state = "unknown"
            elif key == "figures":
                hints = figures
                state = "unverified" if figures else "unknown"
            elif key in self.uncertain:
                state = "unverified"
            elif evidence:
                state = "evidence"
            elif hints:
                state = "unverified"
            elif key == "appendix" and not self.appendix:
                state = "unknown"
            else:
                state = "missing"
                if key == "appendix":
                    hints = self.appendix
            report[key] = [state, sorted(evidence if state == "evidence" else hints)[:5]]
        return report


def project_coverage(data: dict[str, Any], count: int, *, visual_gap: bool) -> list[dict[str, Any]]:
    if not isinstance(data, dict) or data.keys() != _LABELS.keys():
        raise ValueError("Invalid coverage categories")
    rows = []
    for key, label in _LABELS.items():
        status, pages = data[key]
        if (
            status not in _DETAILS
            or not isinstance(pages, list)
            or len(pages) > 5
            or any(type(p) is not int or not 1 <= p <= count for p in pages)
            or (status == "evidence" and (not pages or key == "figures"))
        ):
            raise ValueError("Invalid coverage evidence")
        detail = _DETAILS[status]
        if status == "unknown" and key in ("figures", "appendix"):
            detail = "未能定位原图。" if key == "figures" else "未能定位附录。"
        if status == "unverified" and key == "figures":
            detail = "已定位图号，原图内容仍需核实。"
        question = ""
        if status in ("missing", "unverified") and (key != "figures" or visual_gap):
            location = f"可先查看 PDF 第 {pages[0]} 页。" if pages else ""
            question = (
                f"{location}{_QUESTIONS[key]}请标注实际 PDF 页码。材料不足时请明确说明，勿猜测。"
            )
        rows.append(
            {
                "section": key,
                "label": label,
                "status": status,
                "detail": detail,
                "pages": pages,
                "question": question,
                "prompt_version": _PROMPT_VERSION,
            }
        )
    return rows
