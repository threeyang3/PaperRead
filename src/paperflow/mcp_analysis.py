"""ReadPaper MCP revisions projected into a local AI note, independent of AI Raw."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from paperflow.obsidian.frontmatter import read_note, write_note
from paperflow.security.paths import resolve_under
from paperflow.sync_safety import ExpectedFile
from paperflow.utils import iso_beijing, sha256_bytes

# Published by the ReadPaper journal. The hash detects damage, not authorship.
_FILES = {"explainer.zh-CN.md", "paperflow-analysis.md", "dialogue.md"}
_START = re.compile(
    r"^<!-- (paperflow-mcp-[0-9a-f]{32}) v([1-9][0-9]{0,3}) ([0-9a-f]{64}) -->\n",
    re.M,
)
_REGION = re.compile(
    r"^<!-- paperflow-readpaper-start ([a-f0-9]{64}) -->\n(.*?)\n<!-- paperflow-readpaper-end -->$",
    re.M | re.S,
)
_LINK = re.compile(r"(?<!!)\[([^\[\]\n]+)\]\((https?://[a-zA-Z0-9.-]+(?:/[^()<>\[\]\s\\\x60]*)?)\)")


def _digest(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def _public_text(text: str) -> str:
    """Allow ordinary prose, emphasis and HTTP citations, never active Vault markup."""

    def plain(part: str) -> str:
        # Disarm HTML, wikilinks, reference definitions, images, plugin code
        # fences and Dataview inline evaluation, including in the paper title.
        return (
            part.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace("[", "&#91;")
            .replace("]", "&#93;")
            .replace("`", "&#96;")
            .replace("~~~", "&#126;~~")
        )

    result = []
    start = 0
    for match in _LINK.finditer(text):
        result.extend((plain(text[start : match.start()]), f"[{plain(match[1])}]({match[2]})"))
        start = match.end()
    return "".join(result) + plain(text[start:])


def _entries(notes: list[Path]) -> dict[str, tuple[str, str, str]]:
    entries = {}
    for path in notes:
        if path.name not in _FILES or not path.is_file():
            continue
        # Ordinary historical explainers are not MCP publications.
        if path.stat().st_size > 2_000_000:
            continue
        text = path.read_text(encoding="utf-8-sig")
        blocks = list(_START.finditer(text))
        if text.count("<!-- paperflow-mcp-") != len(blocks) or text.count(
            "<!-- /paperflow-mcp-"
        ) != len(blocks):
            raise ValueError(f"Damaged ReadPaper journal markers in {path.name}")
        for match in blocks:
            key, rev, checksum = match.groups()
            end = text.find(f"\n<!-- /{key} -->", match.end())
            block = text[match.end() : end]
            anchor = f'<a name="{key}"></a>\n\n## '
            if (
                end < 0
                or key in entries
                or not block.startswith(anchor)
                or _digest(block) != checksum
                or "<!--" in block
            ):
                raise ValueError(f"Invalid or duplicate ReadPaper journal entry in {path.name}")
            title, provenance, content = block[len(anchor) :].split("\n\n", 2)
            if (
                not title.strip()
                or "\n" in title
                or not content.strip()
                or not provenance.startswith("PaperFlow · ")
                or f"第 {rev} 版" not in provenance
            ):
                raise ValueError(f"Invalid ReadPaper journal header in {path.name}")
            entries[key] = (title, provenance, content)
    return entries


def mcp_markdown(notes: list[Path], *, locale: str = "zh-CN") -> str:
    """Render revisions once, including journal entries in older Feed files."""
    entries = _entries(notes)
    if not entries:
        return ""
    title = (
        "ReadPaper · MCP analyses and discussions"
        if locale == "en"
        else "ReadPaper · MCP 分析与讨论"
    )
    parts = [f"## {title}"]
    for key, (name, provenance, content) in entries.items():
        parts.extend(
            [
                f"<!-- {key} -->",
                "### " + _public_text(name),
                _public_text(provenance),
                _public_text(content),
            ]
        )
    return "\n\n".join(parts)


def _managed(body: str) -> re.Match | None:
    match = _REGION.search(body)
    if (
        body.count("<!-- paperflow-readpaper-start") != int(bool(match))
        or body.count("<!-- paperflow-readpaper-end") != int(bool(match))
        or (match and _digest(match[2]) != match[1])
    ):
        raise ValueError(
            "The local MCP section has edits or damaged markers; review before syncing"
        )
    return match


def _portable_legacy_links(text: str) -> str:
    """Old Windows snapshots used native separators in generated wikilink targets."""
    return re.sub(r"\[\[[^|\[\]\r\n]+(?=\|)", lambda m: m[0].replace("\\", "/"), text)


def _legacy_links(root: Path, record: dict, body: str, section: str) -> str:
    """Adopt the earlier, unmarked ChatGPT copy only when its archived text matches."""
    parts = body.strip().split("\n\n", 3)
    if len(parts) != 4 or not parts[2].startswith("ChatGPT 网页端 · "):
        return ""
    header, navigation, links, text = parts
    links = _portable_legacy_links(links)
    anchor = re.search(r"#(paperflow-mcp-[0-9a-f]{32})\)", links)
    source = re.search(r"\[\[([^|\]]+)/paperflow-analysis\|本地归档原稿\]\]", links)
    pdf = record.get("paper_pdf_path")
    if not (anchor and source and pdf and anchor[1] in section):
        return ""
    path = resolve_under(root, *Path(source[1]).parts, "paperflow-analysis.md")
    if not path.is_relative_to((root / pdf).with_suffix(".reading").resolve()):
        return ""
    old = _entries([path]).get(anchor[1])
    if old and header == "# " + old[0] and text == re.sub(r"\n{3,}", "\n\n", old[2].strip()):
        return _portable_legacy_links(navigation) + "\n\n" + links + "\n\n"
    return ""


def _navigation(root: Path, record: dict, locale: str) -> str:
    links = []
    for field, label in (
        ("note_path", "Paper Hub" if locale == "en" else "论文主页"),
        ("paper_pdf_path", "PDF" if locale == "en" else "原文 PDF"),
    ):
        value = record.get(field)
        if (
            value
            and not re.search(r"[\[\]|\r\n]", value)
            and resolve_under(root, *Path(value).parts).is_file()
        ):
            links.append(f"[[{Path(value).as_posix().removesuffix('.md')}|{label}]]")
    return " · ".join(links)


def write_mcp_projection(
    root: Path,
    path: Path,
    record: dict,
    fields: dict,
    generated: str,
    section: str,
    locale: str,
) -> bool:
    """Update the managed region without replacing local prose or scored analysis."""
    path.relative_to(root.resolve())
    expected = ExpectedFile.capture(path)
    old, body = read_note(path) if path.exists() else ({}, "")
    if path.exists() and (
        old.get("type") != "paper-ai-analysis"
        or old.get("paper_uid") != record["paper_uid"]
        or old.get("system_generated") is not True
    ):
        raise ValueError("Existing AI note is not the generated note for this paper")
    managed = _managed(body)
    edited = bool(body and old.get("analysis_content_hash") != _digest(body))
    if generated and not edited:
        # A new local structural analysis supersedes the previous generated base.
        fields = {**old, **fields}
        base = generated.rstrip() + "\n\n"
        suffix = "\n"
    elif managed:
        fields = old.copy()
        base, suffix = body[: managed.start()], body[managed.end() :]
    else:
        base = ""
        if body:
            fields = old.copy()
            base = (
                not edited and _legacy_links(root, record, body, section)
            ) or body.rstrip() + "\n\n"
        else:
            fields.update(
                ai_analysis_provider="PaperFlow MCP", ai_recommendation="", ai_summary_short=""
            )
        suffix = "\n"
    if not base:
        nav = _navigation(root, record, locale)
        if nav and not section.startswith(nav + "\n\n"):
            section = nav + "\n\n" + section
    block = f"<!-- paperflow-readpaper-start {_digest(section)} -->\n{section}\n<!-- paperflow-readpaper-end -->"
    result = base + block + suffix
    if not edited:
        fields["analysis_content_hash"] = _digest(result)
    if result == body and {**fields, "updated_at": old.get("updated_at")} == old:
        return False
    fields["updated_at"] = iso_beijing()
    expected.assert_unchanged()
    write_note(path, fields, result)
    return True


def current_mcp_section(root: Path, settings: Any, record: dict, locale: str) -> str:
    from paperflow.obsidian.artifacts import artifact_path
    from paperflow.reading import load_reading

    section = mcp_markdown(load_reading(root, record)[0], locale=locale)
    if section or record.get("paper_pdf_path"):
        return section
    # An article may have a journal before its PDF can be retrieved.
    path = artifact_path(root, settings, record, "ai_analysis_note")
    if path.is_file():
        fields, body = read_note(path)
        if fields.get("paper_uid") == record.get("paper_uid") and (match := _managed(body)):
            return match[2].partition("\n\n")[2] if match[2].startswith("[[") else match[2]
    return ""


def sync_mcp_analysis(
    root: Path,
    settings: Any,
    record: dict,
    *,
    notes: list[Path] | None = None,
    locale: str = "zh-CN",
) -> bool:
    """Apply to existing and new records, including metadata-only papers."""
    from paperflow.obsidian.artifacts import ensure_ai_analysis_note
    from paperflow.reading import load_reading

    if notes is None:
        notes = load_reading(root, record)[0]
    section = mcp_markdown(notes, locale=locale)
    if not section:
        return False
    result = ensure_ai_analysis_note(
        root,
        settings,
        {**record, "ai_analysis_status": "pending"},
        "",
        locale=locale,
        mcp=section,
    )
    return result["status"] == "written"


def mcp_overview(markdown: str) -> str:
    """Replace only stock pending labels, never the underlying AI task status."""
    return (
        markdown.replace(
            "> [!abstract] 未分析\n",
            "> [!abstract] 已同步 MCP 分析与讨论，尚未完成本地结构化分析\n",
            1,
        )
        .replace("> 尚未执行 AI 分析。\n", "> 已同步 MCP 分析与讨论，尚未完成本地结构化分析。\n", 1)
        .replace("## 阅读建议\n\n待分析\n", "", 1)
    )
