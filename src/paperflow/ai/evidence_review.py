"""Local, bounded checks of GPT Pro citations. A text match cannot verify a claim."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any

from paperflow.ai.citation_coverage import CitationCoverage, project_coverage
from paperflow.ai.measurement_context import (
    Measurement,
    PageMeasurements,
    measurement_label,
    measurements,
)
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json

# PDF page numbers are one-based, independent of printed page labels.
_PAGE = re.compile(
    r"(?:第\s*(?=\d{1,6}(?:\s*[-–—~至到]\s*\d{1,6})?\s*页)|"
    r"(?<![a-z])(?:pdf(?:\s*第)?|pages?(?:\s*=)?|pp?\.?)\s*)"
    r"(\d{1,6})(?:\s*[-–—~至到]\s*(\d{1,6}))?(?!\d|\.\d)",
    re.I,
)
_INDEX = r"(?:S?[0-9]{1,5}|[IVXLCDM]{1,7})"
_LABEL = re.compile(
    r"(图|表|公式|式(?=\s*\()|(?<![a-z])(?:fig(?:ure)?|tab(?:le)?|eq(?:uation)?)\.?)\s*"
    rf"\(?({_INDEX})(?![a-zA-Z0-9])\)?",
    re.I,
)
_DISPLAY_EQUATION = re.compile(r"\(([0-9]{1,3})\)[ \t]*$", re.M)
_OPERATOR = re.compile("[=≈≡∝≤≥∑∫±→∈∇×]")
_CLAUSE = re.compile(
    r"(?=\|)|以及|和|与|而|及|对比|另见|\b(?:and|but|while|whereas|versus|vs)\b", re.I
)
_UNIT = r"(?:%|ms|s|mm|cm|m|hz|fps|db|kg|倍|个百分点|次|个样本|小时)"
_NUMBER = re.compile(
    rf"(?<![\da-z.])([-−+]?\d{{1,9}}(?:\.\d{{1,9}})?)(?!\d|\.\d)"
    rf"(?:[ \t]*({_UNIT})(?![a-z]))?",
    re.I,
)
_TEXT_ONLY = re.compile(
    r"仅依据全文文本|仅(?:提供|收到|使用|有)(?:了)?(?:纯|全文)?文本|text.only input", re.I
)
_OCR_UNCERTAIN = re.compile(
    r"OCR\s*(?:(?:识别|结果|文字|质量)\s*)?(?:待核|不清|不确定|不可靠|存疑)", re.I
)
_VISUAL_UNCERTAIN = re.compile(
    r"无法(?:确认|辨认|核实|核对|读取|识别|验证)|待核|未核实|不可见|未见原图|未提供原图|看不清|模糊"
)
_MESSAGES = {
    "text_only": "本次仅提供全文文本，图像和原始排版仍需对照 PDF。",
    "unreadable": "PDF 文字层不足或无法提取，请核对扫描页，必要时先做 OCR。",
    "ocr": "分析提示 OCR 识别有疑点，请对照扫描页核实文字、数字和符号。",
    "limit": "文档或回复超过本地抽查范围，需要人工核对。",
    "page_range": "引用页码 {value} 超出 PDF 页数或页序有误。",
    "no_pages": "未找到有效的 PDF 页码引用。",
    "figure": "未在所引页定位到图 {value} 的文字标记，请核对原图。",
    "table": "未在所引页定位到表 {value} 的文字标记，请核对原表。",
    "equation": "未在所引页定位到公式 ({value}) 的文字标记，请核对原式。",
    "ambiguous": "同一句中的多处引文无法逐项对应，请为每个数值、图表或公式单独标注页码。",
    "visual": "分析中有尚未确认的图表或公式，请对照原始版面。",
    "number": "实验数值 {value} 缺少页码，或与所引页的数值和单位未能匹配。",
    "attribution": "数值 {value} 在所引页出现，但对应的方法或指标与原文不符。",
    "attribution_unclear": "数值 {value} 在所引页出现，但归属待核。请对照方法、实验条件和指标列。",
    "later_pages": "未在 PDF 后半部分定位到可核对的引用，请检查结果、局限和附录是否有遗漏。",
    "no_anchor": "只定位到页码，未找到可对照的图表编号或实验数字。",
}
_UNVERIFIED = {
    "text_only",
    "unreadable",
    "ocr",
    "limit",
    "no_anchor",
    "no_pages",
    "ambiguous",
    "attribution_unclear",
    "visual",
}
_MAX_PAGES = 300
_REVIEW_VERSION = 3
_SUPPLEMENT_VERSION = "paperflow-visual-followup-v1"
_MAX_SUPPLEMENTS = 6
_MAX_EXTRA_ISSUES = 8
_VISUALS = {"figure": "图 {}", "table": "表 {}", "equation": "公式 ({})"}
_Token = tuple[str, str]


def _label(match: re.Match[str]) -> _Token:
    marker = match[1].lower()
    if marker == "图" or marker.startswith("fig"):
        return "figure", match[2].upper()
    if marker == "表" or marker.startswith("tab"):
        return "table", match[2].upper()
    return "equation", match[2].upper()


def _numbers(line: str, claims: bool) -> Iterator[tuple[int, int, str, str]]:
    for match in _NUMBER.finditer(line):
        number, unit = match.groups()
        if claims and not (
            unit
            or "." in number
            or line[max(0, match.start() - 12) : match.start()].rstrip().endswith("|")
            or measurement_label(line[max(0, match.start() - 16) : match.start()])
        ):
            continue
        if "." in number:
            number = number.rstrip("0").rstrip(".")
        suffix = (unit or "").lower()
        yield match.start(), match.end(), number.lstrip("+").replace("−", "-") + suffix, suffix


def _values(line: str, *, claims: bool) -> list[Measurement]:
    line = _LABEL.sub(" ", _PAGE.sub(" ", line)).replace(r"\%", "%")
    return list(measurements(line, _numbers(line, claims)))


def _clauses(text: str) -> Iterator[tuple[str, bool]]:
    """Keep a shared single citation (e.g. a table row), never pool independent pages."""

    def sources(line: str) -> int:
        # A range explicitly describes one source.
        return len({m.groups() for m in _PAGE.finditer(line)})

    for sentence in re.split(r"[\n\r。;！？]", unicodedata.normalize("NFKC", text[:64_000])):
        if sources(sentence) <= 1:
            yield sentence, False
            continue
        refs = list(_PAGE.finditer(sentence))
        if any(
            re.fullmatch(r"\s*页?\s*(?:[,、和与及]|and)\s*", sentence[a.end() : b.start()], re.I)
            for a, b in pairwise(refs)
        ):
            # e.g. "83% and 97%, see p. 3 and p. 4" gives no explicit pairing.
            yield sentence, True
            continue
        # Split conjunctions only if punctuation hasn't already isolated a
        # citation. A group of metrics can share the reference after it.
        for group in re.split(r"[,、]", sentence):
            if sources(group) <= 1:
                yield group, not _PAGE.search(group)
                continue
            for part in _CLAUSE.split(group):
                yield part, sources(part) != 1


def _targets(candidates: dict[_Token, int | None]) -> list[tuple[str, str, int | None]]:
    """Reserve space for every available kind before adding further examples."""
    first: dict[str, _Token] = {}
    for token in candidates:
        first.setdefault(token[0], token)
    result = [(*token, candidates[token]) for token in first.values()]
    for token, page in candidates.items():
        if len(result) >= _MAX_SUPPLEMENTS:
            break
        if token != first[token[0]]:
            result.append((*token, page))
    return result


def _check(pages: list[str], sections: dict[str, Any]) -> dict[str, Any]:
    count = len(pages)
    cited: set[int] = set()
    problems: dict[str, tuple[int | None, str]] = {}
    extra: list[tuple[str, int | None, str]] = []
    locations: dict[_Token, set[int]] = defaultdict(set)
    # Candidates are only page pointers. No captured text, image or caption
    # crosses from the source PDF into the local report or follow-up prompt.
    headings: dict[_Token, int] = {}
    mentioned: dict[_Token, int | None] = {}
    targets: dict[_Token, int | None] = {}
    sparse = set()
    coverage = CitationCoverage()
    by_page: dict[int, PageMeasurements] = {}
    for page, text in enumerate(pages, 1):
        text = unicodedata.normalize("NFKC", text)
        if len(re.sub(r"\W", "", text)) < 10 or text.count("\ufffd") > len(text) // 20:
            sparse.add(page)
        text = coverage.body(page, text)
        by_page[page] = PageMeasurements()
        for match in _LABEL.finditer(text):
            locations[_label(match)].add(page)
        for line in text.splitlines():
            values = _values(line, claims=False)
            by_page[page].add(line, values)
            for measurement in values:
                locations[("number", measurement.value)].add(page)
            heading = _LABEL.match(line.lstrip())
            if heading:
                headings.setdefault(_label(heading), page)
        for equation in _DISPLAY_EQUATION.finditer(text):
            before = text[max(0, equation.start() - 256) : equation.start()].rstrip()
            if not _OPERATOR.search(before.rsplit("\n", 1)[-1]):
                continue
            token = ("equation", equation[1])
            locations[token].add(page)
            headings.setdefault(token, page)
    if len(sparse) == count:
        problems["unreadable"] = (1 if count else None, "")

    anchors: set[int] = set()
    for key, value in sections.items():
        text = "\n".join(value) if isinstance(value, list) else value
        if not isinstance(text, str):
            continue
        if _TEXT_ONLY.search(text):
            problems["text_only"] = (None, "")
        if _OCR_UNCERTAIN.search(text):
            problems["ocr"] = (None, "")
        if len(text) > 64_000:
            problems["limit"] = (None, "")
        for line, ambiguous in _clauses(text):
            refs: set[int] = set()
            for match in _PAGE.finditer(line):
                first, last = int(match[1]), int(match[2] or match[1])
                if not 1 <= first <= last <= count:
                    label = str(first) if first == last else f"{first}-{last}"
                    problems.setdefault("page_range", (None, label))
                    continue
                refs.update(range(first, last + 1))
            cited.update(refs)
            visuals = sorted({_label(match) for match in _LABEL.finditer(line)})
            tokens: list[tuple[str, str, Measurement | None]] = [
                (*token, None) for token in visuals
            ]
            tokens.extend(("number", value.value, value) for value in _values(line, claims=True))
            uncertain = _VISUAL_UNCERTAIN.search(line)
            located = coverage.quotations(line, refs) if refs and not ambiguous else set()
            disputed = ambiguous or bool(uncertain)
            if (
                uncertain
                and re.search("图表|图像|原图|表格|公式", line)
                and not _LABEL.search(line)
            ):
                problems.setdefault("visual", (min(refs, default=None), ""))
            numeric_problem = False
            for kind, label, claim in tokens:
                token = (kind, label)
                found = locations.get(token, set())
                if kind == "number" and key not in ("results", "experiments", "summary"):
                    # Numerical clues in prose can ground a citation but are not
                    # checked as reported experimental results.
                    if not ambiguous:
                        located.update(refs & found)
                    continue
                if key == "summary" and not refs and found and not ambiguous:
                    # A concise summary can rely on the detailed result's citation.
                    continue
                matched = refs.intersection(found) if not ambiguous else set()
                page_hint = min(matched or found or refs, default=None)
                if kind in _VISUALS:
                    candidate = headings.get(token, page_hint)
                    mentioned.setdefault(token, candidate)
                    if uncertain:
                        problems.setdefault("visual", (candidate, ""))
                        targets.setdefault(token, candidate)
                    if not matched:
                        targets.setdefault(token, candidate)
                if ambiguous:
                    problems.setdefault("ambiguous", (None, ""))
                    continue
                issue = kind if not matched else ""
                if claim and matched:
                    outcomes = {by_page[p].check(claim) for p in matched}
                    if len(outcomes) > 1:
                        issue = "attribution_unclear"
                    else:
                        issue = outcomes.pop()
                if not issue:
                    located.update(matched)
                else:
                    disputed = True
                    # Offer a real candidate page, never a broken link to an invented page.
                    first_issue = problems.setdefault(issue, (page_hint, label))
                    if first_issue != (page_hint, label) and len(extra) < _MAX_EXTRA_ISSUES:
                        detail = (issue, page_hint, label)
                        if detail not in extra:
                            extra.append(detail)
                    numeric_problem |= kind == "number"
            if numeric_problem:
                for table in visuals:
                    if table[0] == "table":
                        targets.setdefault(table, mentioned[table])
            located -= sparse
            if not disputed:
                anchors.update(located)
            coverage.observe(key, line, refs, located, disputed)
    if cited & sparse:
        problems["unreadable"] = (min(cited & sparse), "")
    if not cited:
        problems["no_pages"] = (None, "")
    elif count > 1 and max(anchors, default=0) <= count // 2:
        problems["later_pages"] = (count // 2 + 1, "")
    if (
        cited
        and not anchors
        and not {
            "figure",
            "table",
            "equation",
            "number",
            "ambiguous",
            "attribution",
            "attribution_unclear",
        }
        & problems.keys()
    ):
        problems["no_anchor"] = (None, "")
    if {"text_only", "ocr", "unreadable"} & problems.keys() or (
        "visual" in problems and not targets
    ):
        for token, hint in mentioned.items():
            targets.setdefault(token, hint)
        for token, page in headings.items():
            targets.setdefault(token, page)
    return {
        "page_count": count,
        "pages": sorted(cited),
        "problems": problems,
        "extra": extra,
        "targets": _targets(targets),
        "coverage": coverage.report(
            {
                headings.get(token, min(pp))
                for token, pp in locations.items()
                if token[0] == "figure"
            },
            unavailable=len(sparse) == count,
        ),
    }


def _inspect(pdf: Path, sections: dict[str, Any]) -> dict[str, Any]:
    import pymupdf

    with pymupdf.open(pdf, filetype="pdf") as document:
        count = document.page_count
        if count > _MAX_PAGES:
            return {"page_count": count, "pages": [], "problems": {"limit": (None, "")}}
        pages = []
        total = 0
        for page in document:
            text = page.get_text("text")
            total += len(text)
            if total > 2_000_000:
                return {"page_count": count, "pages": [], "problems": {"limit": (None, "")}}
            pages.append(text)
    return _check(pages, sections)


def _identity(record: dict[str, Any]) -> dict[str, Any] | None:
    if (
        record.get("ai_analysis_publisher") != "gpt-pro"
        or record.get("ai_analysis_status") != "complete"
    ):
        return None
    if not all(
        re.fullmatch("[0-9a-f]{64}", str(record.get(key) or ""))
        for key in ("system_content_hash", "web_result_sha256")
    ):
        return None
    return {
        key: record.get(key)
        for key in ("paper_uid", "paper_arxiv_version", "system_content_hash", "web_result_sha256")
    }


def _path(root: Path, digest: str) -> Path:
    parts = (".paperflow", "data", "derived", "evidence", digest + ".json")
    path = resolve_under(root, *parts)
    if path != root.resolve().joinpath(*parts):
        raise ValueError("Evidence review cannot use a linked path")
    return path


def save_review(root: Path, record: dict[str, Any], pdf: Path) -> None:
    """Run once per checker version after the envelope and PDF hash have matched."""
    identity = _identity(record)
    if not identity or load_review(root, record, require_current=True) is not None:
        return
    path = _path(root, identity["web_result_sha256"])
    try:
        report = _inspect(
            pdf, {**record["sections"], "summary": record.get("ai_summary_short", "")}
        )
    except Exception:
        # Parser failures cannot invalidate an otherwise valid archived reply.
        report = {"page_count": 0, "pages": [], "problems": {"unreadable": (None, "")}}
    if "coverage" not in report:
        report["coverage"] = CitationCoverage().report(set(), unavailable=True)
    atomic_json(path, {"identity": identity, "review_version": _REVIEW_VERSION, **report})


def _supplement(kind: str, index: str, page: int | None) -> dict[str, Any]:
    label = _VISUALS[kind].format(index)
    start = f"请从 PDF 第 {page} 页开始查找{label}。" if page else f"请在原始 PDF 中定位{label}。"
    task = {
        "figure": "按子图核对图注、坐标轴、图例和关键趋势，说明原图能支持哪些结论。",
        "table": "对照原表的列名、行名和脚注，列出同一设置下的基线、方法、数值、单位和指标方向。",
        "equation": "对照原式逐项核对上下标、运算符、变量定义和适用条件，指出转写或推导中的错误。",
    }[kind]
    return {
        "kind": kind,
        "label": label,
        "page": page,
        "question": f"{start}{task}请标注实际 PDF 页码，区分原文证据与推断。若看不到原件，请明确说明，勿猜测。",
        "prompt_version": _SUPPLEMENT_VERSION,
    }


def load_review(
    root: Path | None, record: dict[str, Any], *, require_current: bool = False
) -> dict[str, Any] | None:
    """Project a small local report without loading PDF text or trusting arbitrary prose."""
    identity = _identity(record)
    if root is None or not identity:
        return None
    try:
        path = _path(root, identity["web_result_sha256"])
        if not path.is_file() or path.stat().st_size > 16_384:
            return None
        data = json.loads(path.read_bytes())
        if data["identity"] != identity:
            return None
        version = data.get("review_version", 1)
        if type(version) is not int or (
            version != _REVIEW_VERSION and (require_current or version not in (1, 2))
        ):
            return None
        count, pages, problems = data["page_count"], data["pages"], data["problems"]
        if (
            type(count) is not int
            or count < 0
            or not isinstance(pages, list)
            or not isinstance(problems, dict)
        ):
            return None
        if any(type(p) is not int or not 1 <= p <= count for p in pages):
            return None
        if not problems and not pages:
            return None
        coverage = []
        if version == _REVIEW_VERSION:
            coverage = project_coverage(
                data["coverage"],
                count,
                visual_gap=bool({"figure", "text_only", "visual", "ocr"} & problems.keys()),
            )
        issues = []
        extra = data.get("extra", [])
        if not isinstance(extra, list) or len(extra) > _MAX_EXTRA_ISSUES:
            return None
        entries = list(problems.items())
        for code, page, value in extra:
            if code not in problems or code not in (
                *_VISUALS,
                "number",
                "attribution",
                "attribution_unclear",
            ):
                return None
            entries.append((code, (page, value)))
        for code, (page, value) in entries:
            if page is not None and (type(page) is not int or not 1 <= page <= count):
                return None
            if not re.fullmatch(rf"[0-9IVXLCDMS.+-]{{0,20}}{_UNIT}?", value):
                return None
            issues.append(
                {"code": code, "message": _MESSAGES[code].format(value=value), "page": page}
            )
        targets = data.get("targets", [])
        if not isinstance(targets, list) or len(targets) > _MAX_SUPPLEMENTS:
            return None
        supplements = []
        for target in targets:
            if not isinstance(target, list) or len(target) != 3:
                return None
            kind, index, page = target
            if kind not in _VISUALS or not re.fullmatch(_INDEX, index):
                return None
            if page is not None and (type(page) is not int or not 1 <= page <= count):
                return None
            supplements.append(_supplement(kind, index, page))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return None
    status = (
        "unverified" if problems.keys() & _UNVERIFIED else "needs_review" if problems else "matched"
    )
    suggestion = ""
    if issues:
        focus = " ".join(issue["message"] for issue in issues[:3])
        target = next((issue["page"] for issue in issues if issue["page"]), None)
        start = f"请从 PDF 第 {target} 页开始核对。" if target else "请对照论文原文复核。"
        suggestion = f"{start}{focus} 请给出页码和原文依据，核对实验设置、单位与结果。无法确认的内容请明确标注。"
    return {
        "status": status,
        "page_count": count,
        "pages": pages,
        "issues": issues,
        "suggestion": suggestion,
        **({"supplements": supplements} if supplements else {}),
        **({"coverage": coverage} if coverage else {}),
    }


def review_markdown(review: dict[str, Any], pdf: str, *, wiki: bool) -> str:
    """Link to candidate pages, keeping the model's original analysis intact."""

    def page_link(page: int) -> str:
        label = f"第 {page} 页"
        if not pdf:
            return label
        if wiki:
            return f"[[{pdf}#page={page}|{label}]]"
        return f"[{label}]({pdf}#page={page})"

    if review["status"] == "matched":
        pages = "、".join(page_link(p) for p in review["pages"][:5])
        lines = [f"> **PDF 文字抽查相符** · {pages}。图像、指标含义和结论仍需读者判断。"]
    else:
        lines = ["> **PDF 证据待复核**"]
        for issue in review["issues"]:
            location = f" · {page_link(issue['page'])}" if issue["page"] else ""
            lines.append(f"> - {issue['message']}{location}")
        lines.append("> **建议追问**　请逐项对照原文，列出证据页码、实验条件和修正后的结论。")
    if review.get("coverage"):
        count = f"共 {review['page_count']} 页" if review["page_count"] else "页数未知"
        lines.append(
            f"> **全文引用覆盖** · {count}。仅核对本机 PDF 与回复中的线索，无法判断模型读过哪些页。"
        )
        for row in review["coverage"]:
            pages = "、".join(page_link(p) for p in row["pages"])
            location = f" · {pages}" if pages else ""
            lines.append(f"> - **{row['label']}**　{row['detail']}{location}")
            if row["question"]:
                lines.append(f">   - 补问　{row['question']}")
    if review.get("supplements"):
        lines.append("> **图表与公式补充提问**　以下页码为候选位置，可对照原件后选择提问。")
        for item in review["supplements"]:
            location = f" · {page_link(item['page'])}" if item["page"] else ""
            lines.append(f"> - **{item['label']}**{location}　{item['question']}")
    return "\n".join(lines)
