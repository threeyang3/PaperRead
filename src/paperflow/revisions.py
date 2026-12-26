"""Local comparison of verified PDF revisions. Never send the prior review to a model."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from paperflow.ai.measurement_context import metric_labels
from paperflow.pdf_resolver import ResolvedPdf, pdf_index_path
from paperflow.security.paths import resolve_under
from paperflow.sync_safety import file_sha256
from paperflow.utils import atomic_json, atomic_write, safe_slug, sha256_bytes

_SECTIONS = {"method": "方法", "results": "实验与结果", "conclusion": "结论"}
_HEADING = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*|[ivxlcdm]+)[.)、]?\s*)?"
    r"(?:(?P<method>(?:proposed )?(?:method(?:s|ology)?|approach|model|framework)|方法|研究方法|模型)"
    r"|(?P<results>(?:experimental |main )?(?:experiments?|results?|evaluation|ablation studies)|实验(?:结果)?|结果|评估)"
    r"|(?P<conclusion>conclusions?(?: and future work)?|结论|总结(?:与展望)?)"
    r"|(?P<other>abstract|introduction|related work|discussion|references|appendix|摘要|引言|相关工作|讨论|参考文献|附录))"
    r"(?:\s*[.:：]\s*|$)",
    re.I,
)
_HASH = re.compile(r"[0-9a-f]{64}")
_STAMP = re.compile(r"^arxiv:\s*([\w.-]+(?:/\d+)?)v(\d+)\b", re.I)
_Sections = dict[str, list[tuple[int, str]]]
_GENERIC = set(
    "a an is are was were our the to on in from and of for at by with this model method results "
    "proposed approach increased decreased reached achieved reported has".split()
) | set("我们了的是在中本方法模型结果提升至达到为和与")


def _terms(text: str) -> set[str]:
    words = set(re.findall(r"[a-z]+|[一-鿿]", text.casefold())) - _GENERIC
    return words | {"#" + key for key in metric_labels(text)}


def _similarity(a: set[str], b: set[str]) -> float:
    a_metrics, b_metrics = ({word for word in words if word.startswith("#")} for words in (a, b))
    if a_metrics and b_metrics and a_metrics.isdisjoint(b_metrics):
        return 0
    return 2 * len(a & b) / max(1, len(a) + len(b))


class RevisionCheckpoint:
    """Undo completed projection writes if publishing the new aggregate fails.

    Never restore over a concurrent edit. Versioned Raw/AI, snapshots and the
    independent user note are intentionally outside this rollback.
    """

    def __init__(self, root: Path, note: Path, record: dict[str, Any]) -> None:
        from paperflow.data.user_store import user_sidecar_path

        self.note = note
        self.user = user_sidecar_path(root, record)
        self.derived = root / ".paperflow/data/derived" / f"{self.user.stem}.json"
        self.index = pdf_index_path(root, record["paper_uid"])
        self._before: dict[Path, bytes | None] = {}
        self._written: dict[Path, str] = {}
        for path in (self.note, self.user, self.derived, self.index):
            if path.resolve() != path or not path.is_relative_to(root):
                raise ValueError("版本升级不能使用重定向路径。")
            self._before[path] = path.read_bytes() if path.exists() else None

    def written(self, *paths: Path) -> None:
        for path in paths:
            self._written[path] = file_sha256(path)

    def restore(self) -> None:
        for path, digest in reversed(self._written.items()):
            if not digest or path.resolve() != path or file_sha256(path) != digest:
                continue
            old = self._before[path]
            if old is None:
                path.unlink()
            elif sha256_bytes(old) != digest:
                atomic_write(path, old)


def _text(pdf: ResolvedPdf) -> _Sections:
    """Keep sentence candidates with their actual one-based PDF pages."""
    import pymupdf

    sections: _Sections = {k: [] for k in _SECTIONS}
    total = 0
    key = None
    with pymupdf.open(pdf.path, filetype="pdf") as doc:
        if doc.needs_pass or not doc.page_count:
            raise ValueError("请提供可读取的 PDF。")
        for number in range(min(doc.page_count, 300)):
            text = unicodedata.normalize("NFKC", doc[number].get_text("text"))
            total += len(text)
            if total > 2_000_000:
                break
            for line in text.splitlines():
                line = line.strip()
                stamp = _STAMP.match(line) if not number else None
                if stamp and pdf.paper_uid.startswith("arxiv:"):
                    if ("arxiv:" + stamp[1]).lower() != pdf.paper_uid.lower() or int(
                        stamp[2]
                    ) != pdf.version:
                        raise ValueError("PDF 首页的 arXiv 版本标记与待确认的论文不符。")
                    continue
                match = _HEADING.match(line)
                if match:
                    key = match.lastgroup
                    line = line[match.end() :].strip()
                if not key or key not in _SECTIONS or not line or line.isdecimal():
                    continue
                sentences = sections[key]
                if len(sentences) >= 1024:
                    continue
                if (
                    sentences
                    and sentences[-1][0] == number + 1
                    and not re.search(r"[。！？.!?]$", sentences[-1][1])
                ):
                    line = sentences.pop()[1] + " " + line
                for part in re.split(r"(?<=[。！？!?])\s*|(?<=\.)\s+(?=[A-Z])", line[:4096]):
                    if len(part.strip()) >= 2:
                        sentences.append((number + 1, part.strip()))
    return sections


def _summary(record: dict[str, Any], section: str) -> str:
    if record.get("ai_analysis_status") != "complete":
        return ""
    parts = record.get("sections") or {}
    if section == "conclusion":
        return str(record.get("ai_summary_short") or "")
    if section == "results":
        return str(parts.get("results") or parts.get("experiments") or "")
    return str(parts.get(section) or "")


def _short(value: str, focus: int = 0) -> str:
    line = " ".join(value.split())
    if len(line) <= 240:
        return line
    start = min(len(line) - 239, max(0, focus - 120))
    return (
        ("…" if start else "")
        + line[start : start + 239]
        + ("…" if len(line) > start + 239 else "")
    )


def _pair(
    section: str, old: list[tuple[int, str]], new: list[tuple[int, str]]
) -> tuple[tuple[int, str], tuple[int, str]]:
    """Prefer a matched sentence with a changed number over two unrelated excerpts."""

    def candidates(lines: list[tuple[int, str]]) -> list[tuple[tuple[int, str], bool, set[str]]]:
        ranked = sorted(
            lines,
            key=lambda x: (
                section == "results" and bool(re.search(r"\d", x[1])),
                min(len(x[1]), 100),
            ),
            reverse=True,
        )[:32]
        return [
            (
                item,
                bool(re.search(r"\d", item[1])),
                _terms(item[1]),
            )
            for item in ranked
        ]

    left, right = candidates(old), candidates(new)
    if not left or not right:
        blank = (0, "")
        return left[0][0] if left else blank, right[0][0] if right else blank
    return max(
        (
            (
                _similarity(a, b) + (0.15 if section == "results" and a_num and b_num else 0),
                (before, after),
            )
            for before, a_num, a in left
            for after, b_num, b in right
        ),
        key=lambda pair: pair[0],
    )[1]


def _sample(section: str, old: _Sections, new: _Sections) -> dict[str, Any]:
    row: dict[str, Any] = dict(
        section=section,
        label=_SECTIONS[section],
        source="pdf",
        status="unverified",
        before="",
        after="",
        before_page=None,
        after_page=None,
    )
    if not old[section] or not new[section]:
        return row

    def index(values: list[tuple[int, str]]) -> dict[str, tuple[int, str]]:
        return {" ".join(text.split()): (page, text) for page, text in values}

    left, right = index(old[section]), index(new[section])
    old_lines = [v for k, v in left.items() if k not in right]
    new_lines = [v for k, v in right.items() if k not in left]
    row["status"] = "changed" if old_lines or new_lines else "same"
    if row["status"] == "same":
        key = next(iter(left))
        before, after = left[key], right[key]
    else:
        before, after = _pair(section, old_lines, new_lines)
        if before[0] and after[0] and _similarity(_terms(before[1]), _terms(after[1])) < 0.5:
            row["status"] = "unverified"
    focus = 0
    for a, b in zip(before[1], after[1], strict=False):
        if a != b:
            break
        focus += 1
    for prefix, (page, text) in (("before", before), ("after", after)):
        if page:
            row[prefix], row[prefix + "_page"] = _short(text, focus), page
    return row


def _path(root: Path, uid: str, version: int, digest: str) -> Path:
    token = sha256_bytes(f"{uid}\n{version}\n{digest}".encode())
    path = root / ".paperflow/data/derived/revisions" / (token + ".json")
    if path.resolve() != path:
        raise ValueError("版本对比路径不允许重定向。")
    return path


def _archive_note(root: Path, old: dict[str, Any], previous: ResolvedPdf, folder: Path) -> str:
    """Snapshot only the old review, independently of the user-editable Hub and notes."""
    if old.get("ai_analysis_status") != "complete":
        return ""
    body = [
        f"# v{previous.version} 精读存档",
        "",
        previous.paper_uid,
        "",
        f"[[{previous.relative_path}|打开 v{previous.version} 原文]]",
        "",
    ]
    parts = old.get("sections") or {}
    for key, heading in (
        ("summary", "摘要"),
        ("problem", "研究问题"),
        ("contributions", "贡献"),
        ("method", "方法"),
        ("experiments", "实验"),
        ("results", "结果"),
        ("limitations", "局限"),
    ):
        value = old.get("ai_summary_short") if key == "summary" else parts.get(key)
        if value:
            text = "\n".join(map(str, value)) if isinstance(value, list) else str(value)
            body.extend([f"## {heading}", "", *("    " + line for line in text.splitlines()), ""])
    data = "\n".join(body).encode()
    path = (
        folder
        / "Versions"
        / f"{safe_slug(previous.paper_uid)}-v{previous.version}-{sha256_bytes(data)[:16]}.md"
    )
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError("版本快照路径无效。")
    if not path.exists():
        atomic_write(path, data, overwrite=False)
    elif path.read_bytes() != data:
        raise ValueError("前版快照已被修改，已保留原件。")
    return path.relative_to(root).as_posix()


def save_comparison(
    root: Path, old: dict[str, Any], previous: ResolvedPdf, current: ResolvedPdf, folder: Path
) -> None:
    try:
        old_text, new_text = _text(previous), _text(current)
    except RuntimeError as exc:
        raise ValueError("版本 PDF 无法解析，请核对原文。") from exc
    report = {
        "paper_uid": current.paper_uid,
        "source_version": current.version,
        "pdf_sha256": current.sha256,
        "previous_version": previous.version,
        "previous_sha256": previous.sha256,
        "previous_pdf_path": previous.relative_path,
        "previous_note_path": _archive_note(root, old, previous, folder),
        "changes": [_sample(section, old_text, new_text) for section in _SECTIONS],
        "prior": {section: _short(_summary(old, section)) for section in _SECTIONS},
    }
    atomic_json(_path(root, current.paper_uid, current.version, current.sha256), report)


def load_comparison(root: Path | None, record: dict[str, Any]) -> dict[str, Any] | None:
    """Optional derived data must never break the reader, even after a path migration."""
    uid, version, digest = (
        record.get(k) for k in ("paper_uid", "paper_arxiv_version", "system_content_hash")
    )
    if (
        root is None
        or not isinstance(uid, str)
        or type(version) is not int
        or version <= 1
        or not isinstance(digest, str)
        or not _HASH.fullmatch(digest)
    ):
        return None
    try:
        path = _path(root, uid, version, digest)
        if not path.is_file() or path.stat().st_size > 32_768:
            return None
        data = json.loads(path.read_bytes())
        if (
            not isinstance(data, dict)
            or data["paper_uid"] != uid
            or data["source_version"] != version
            or data["pdf_sha256"] != digest
        ):
            return None
        prior = data.pop("prior")
        if (
            type(data["previous_version"]) is not int
            or not 0 < data["previous_version"] < version
            or not _HASH.fullmatch(data["previous_sha256"])
        ):
            return None
        for key, suffix in (("previous_note_path", ".md"), ("previous_pdf_path", ".pdf")):
            value = data[key]
            if not isinstance(value, str):
                return None
            if value:
                file = resolve_under(root, *Path(value).parts)
                if (
                    file.suffix.lower() != suffix
                    or not file.is_file()
                    or file != root / value
                    or re.search(r"[\[\]|#\n\r]", value)
                    or suffix == ".md"
                    and (
                        file.parent.name != "Versions"
                        or not re.fullmatch(
                            rf"{re.escape(safe_slug(uid))}-v{data['previous_version']}-[0-9a-f]{{16}}\.md",
                            file.name,
                        )
                    )
                ):
                    data[key] = ""
        if [entry["section"] for entry in data["changes"]] != list(_SECTIONS):
            return None
        for entry in data["changes"]:
            section = entry["section"]
            entry["label"] = _SECTIONS[section]
            if entry["source"] != "pdf" or entry["status"] not in ("changed", "same", "unverified"):
                return None
            for side in ("before", "after"):
                number = entry[side + "_page"]
                if number is not None and (type(number) is not int or not 1 <= number <= 300):
                    return None
                if not isinstance(entry[side], str) or len(entry[side]) > 241:
                    return None
            if entry["status"] == "unverified" and not entry["before"] and not entry["after"]:
                before, after = prior[section], _short(_summary(record, section))
                if isinstance(before, str) and before and after:
                    entry.update(source="analysis", before=_short(before), after=after)
        return data
    except (OSError, KeyError, ValueError, TypeError, RuntimeError, AttributeError):
        return None


def comparison_markdown(root: Path, report: dict[str, Any], *, wiki: bool) -> str:
    old, new = report["previous_version"], report["source_version"]
    lines = [
        f"## 版本对比 · v{old} → v{new}",
        "",
        "各节各取一条不同的文字线索。两侧摘录可能来自不同实验，请回原文核对。",
    ]
    for key, label in (
        ("previous_pdf_path", f"v{old} 原文"),
        ("previous_note_path", f"v{old} 精读"),
    ):
        path = report[key]
        if path:
            lines.append(f"[[{path}|{label}]]" if wiki else f"[{label}]({(root / path).as_uri()})")
    for row in report["changes"]:
        lines.extend(["", f"**{row['label']}**"])
        if row["source"] == "analysis":
            lines.append("仅对照两次解读，尚未证实原文发生变化。")
        elif row["status"] == "same":
            lines.append("在已提取的段落中未发现文字差异。")
            continue
        elif row["status"] == "unverified":
            if not row["before"] and not row["after"]:
                lines.append("缺少可对照的原文段落，请人工核对。")
                continue
            lines.append("两侧摘录缺少共同语境，请分别核对，不宜直接比较。")
        for side, version in (("before", old), ("after", new)):
            number = row[side + "_page"]
            page = f" · 第 {number} 页" if number else ""
            text = row[side] or "未找到单独的变化片段"
            inert = re.sub(r"([\\\x60*_{}\[\]()<>#!|~])", r"\\\1", text)
            lines.append(f"- v{version}{page}　{inert}")
    return "\n".join(lines)
