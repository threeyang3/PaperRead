"""Materialize one public journal revision in a clean, disposable ReadPaper checkout."""

from datetime import datetime
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from zoneinfo import ZoneInfo

from library import Library

# Reviewed scripts/build_catalog.py in ReadPaper 255f333049. Never import from the checkout.
BUILDER_SHA256 = "ea32ea4f7396d92fa9a249ffcc84a1bab4d0ac4a3527fc888092707db28997d8"
INDEXES = ("catalog.json", "analysis-index.json")
TZ = ZoneInfo("Asia/Shanghai")


def _require(ok, message="Invalid publication record"):
    if not ok:
        raise ValueError(message)


def _trusted_builder(repo, builder):
    _require(
        not builder.is_symlink() and not builder.resolve().is_relative_to(repo) and builder.suffix == ".py",
        "Builder must be independent of checkout",
    )
    src = builder.read_bytes()
    upstream = repo / "scripts" / "build_catalog.py"
    _require(
        sha256(src).hexdigest() == BUILDER_SHA256
        and not upstream.parent.is_symlink()
        and not upstream.is_symlink()
        and upstream.read_bytes() == src,
        "Catalog builder needs review",
    )
    spec = spec_from_file_location("trusted_readpaper_catalog", builder)
    module = module_from_spec(spec)
    # Compile only the already-pinned local bytes. Avoid loading or writing a .pyc.
    code = spec.loader.source_to_code(src, str(builder))
    exec(code, module.__dict__)
    return module.build_indexes


def _safe_tree(repo):
    papers = repo / "papers"
    _require(papers.is_dir() and not papers.is_symlink(), "Unsafe papers directory")
    for p in [repo / name for name in INDEXES] + list(papers.rglob("*")):
        st = p.lstat()
        _require(
            stat.S_ISDIR(st.st_mode) or (stat.S_ISREG(st.st_mode) and st.st_nlink == 1),
            "Unsafe archive object",
        )


def _indexes(build, repo):
    catalog, analysis = build(repo)
    files = {
        name: (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
        for name, obj in zip(INDEXES, (catalog, analysis))
    }
    _require(
        len(files["catalog.json"]) <= 4 * 1024**2 and len(files["analysis-index.json"]) <= 16 * 1024**2,
        "Index too large",
    )
    # Reject a change that the public query service could not load.
    Library(catalog, analysis, "0" * 40)
    return files, catalog["papers"], analysis["entries"]


def _target(repo, papers, record):
    paper = next((p for p in papers if p["paper_uid"] == record["paper_uid"]), None)
    _require(paper, "Unknown paper_uid")
    metadata = repo / paper["metadata_path"]
    _require(
        metadata.is_relative_to(repo / "papers")
        and not any(
            part.startswith(".") or re.search(r"[\\%?#:\x00-\x1f\x7f]", part)
            for part in metadata.relative_to(repo).parts
        ),
        "Unsafe paper directory",
    )
    data = json.loads(metadata.read_text(encoding="utf-8-sig"))
    derived = set(data.get("feed_reading_notes", [])) | {data.get("feed_reading_note")}
    name = "notes/dialogue.md"
    if record["kind"] == "analysis":
        name = "notes/explainer.zh-CN.md"
        if name in derived:
            name = "notes/paperflow-analysis.md"
    _require(name not in derived, "Cannot edit a generated Feed file")
    path = metadata.parent / name
    if path.exists():
        _require(path.is_file() and not path.stat().st_mode & 0o111, "Unexpected note file")
    return path


def _field(value, size, single=False):
    _require(type(value) is str and len(value) <= size)
    _require(
        not re.search(
            r"<!--|-->|paperflow-mcp-|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|"
            r"\]\s*\(\s*(?:javascript|data):|<\s*(?:script|iframe|object|embed|form)\b",
            value,
            re.I,
        ),
        "Reserved note markup or control character",
    )
    _require(not single or value.isprintable() or value == "")
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _render(record):
    uid, rev = record["note_id"], record["revision"]
    _require(type(uid) is str and re.fullmatch("[a-f0-9]{32}", uid))
    _require(type(rev) is int and 1 <= rev <= 2000)
    _require(
        record["kind"] in ("analysis", "discussion")
        and type(record["paper_uid"]) is str
        and record["paper_uid"]
    )
    _require(record.get("offset", 0) == 0 and record.get("next_offset") is None, "Partial text")
    title = _field(record["title"], 240, True)
    text = _field(record["text"], 200_000)
    _require(
        title.strip() and text.strip() and record.get("chars", len(record["text"])) == len(record["text"])
    )
    question = _field(record.get("question", ""), 4000)
    stamp = datetime.fromisoformat(record["created_at"])
    _require(stamp.utcoffset() is not None, "Missing time zone")
    stamp = stamp.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S")
    details = [f"PaperFlow · {stamp}（北京时间）", f"第 {rev} 版"]
    if model := _field(record.get("model", ""), 128, True):
        details.append(model)
    for key, label in (("source_revision", "来源提交"), ("source_entry_id", "原始记录")):
        if value := _field(record.get(key, ""), 128, True):
            _require(re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", value), "Invalid provenance")
            details.append(f"{label} `{value}`")
    anchor = "paperflow-mcp-" + uid
    sections = [f'<a name="{anchor}"></a>', f"## {title}", " · ".join(details)]
    if question.strip():
        sections.append("**问题**\n\n" + question)
        sections.append("**讨论**" if record["kind"] == "discussion" else "**分析**")
    sections.append(text)
    body = "\n\n".join(sections)
    digest = sha256(body.encode()).hexdigest()
    return anchor, f"<!-- {anchor} v{rev} {digest} -->\n{body}\n<!-- /{anchor} -->"


def _merge(existing, anchor, block, rev):
    pattern = rf"^<!-- {anchor} v([1-9][0-9]{{0,3}}) ([a-f0-9]{{64}}) -->\n" rf"(.*?)\n<!-- /{anchor} -->$"
    m = re.search(pattern, existing, re.M | re.S)
    if not m:
        _require(rev == 1 and anchor not in existing, "Missing or damaged previous revision")
        separator = "" if not existing else "\n" * max(0, 2 - (len(existing) - len(existing.rstrip("\n"))))
        return existing + separator + block + "\n"
    _require(
        existing.count(anchor) == 3
        and m[3].startswith(f'<a name="{anchor}"></a>\n')
        and sha256(m[3].encode()).hexdigest() == m[2],
        "Manual edit or duplicate marker",
    )
    if m[0] == block:
        return existing
    _require(rev == int(m[1]) + 1, "Public revision conflict")
    return existing[: m.start()] + block + existing[m.end() :]


def _write(path, data):
    mode = stat.S_IMODE(path.stat().st_mode) & 0o666 if path.exists() else 0o644
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            f.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def apply_record(repo: Path, record: dict, builder: Path) -> dict:
    """Return a narrow list of paths for the publisher. Discard the checkout on error."""
    try:
        repo = Path(repo)
        _require(not repo.is_symlink() and isinstance(record, dict))
        repo = repo.resolve(strict=True)
        anchor, block = _render(record)
        _safe_tree(repo)
        build = _trusted_builder(repo, Path(builder))
        before, papers, _ = _indexes(build, repo)
        _require(
            all((repo / name).read_bytes() == data for name, data in before.items()),
            "Archive has stale indexes",
        )
        path = _target(repo, papers, record)
        relative = path.relative_to(repo).as_posix()
        result = {"paths": [], "path": relative, "anchor": anchor, "unchanged": True}
        for md in (repo / "papers").rglob("*.md"):
            _require(md == path or anchor.encode() not in md.read_bytes(), "Record belongs to another note")
        original = path.read_bytes() if path.exists() else None
        existing = (original or b"").decode("utf-8")
        merged = _merge(existing, anchor, block, record["revision"])
        if existing == merged:
            return result
        _require(len(merged) <= 2_000_000, "Published note too long")
        created = not path.parent.exists()
        path.parent.mkdir(exist_ok=True)
        changed = []
        try:
            _write(path, merged.encode())
            after, _, entries = _indexes(build, repo)
            kind = "discussion" if record["kind"] == "discussion" else "reading-note"
            _require(
                any(
                    e["paper_uid"] == record["paper_uid"]
                    and e["path"] == relative
                    and e["kind"] == kind
                    and block in e["sections"][0]["text"]
                    for e in entries
                ),
                "Published text not indexed",
            )
            for name, data in after.items():
                if data != before[name]:
                    _write(repo / name, data)
                    changed.append(name)
            _require("analysis-index.json" in changed, "Missing analysis update")
            _require(all((repo / key).read_bytes() == value for key, value in after.items()))
        except Exception:
            if original is None:
                path.unlink(missing_ok=True)
            else:
                _write(path, original)
            for name in changed:
                _write(repo / name, before[name])
            if created:
                path.parent.rmdir()
            raise
        return {**result, "paths": [relative, *changed], "unchanged": False}
    except (
        OSError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        ImportError,
        RecursionError,
        OverflowError,
    ) as exc:
        raise ValueError("Cannot materialize public record") from exc
