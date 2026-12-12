from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import pymupdf as fitz
import httpx

from paperflow.utils import atomic_json
from paperflow.utils import sha256_file


VISUAL_EXTRACTOR_VERSION = "visuals-v1"


def _cached_visual_assets(
    root: Path,
    cache_path: Path,
    identity: dict[str, Any],
) -> list[dict[str, Any]] | None:
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if cached.get("identity") != identity or not isinstance(cached.get("assets"), list):
        return None
    directory = root.resolve() / identity["asset_dir"]
    for asset in cached["assets"]:
        try:
            candidate = root.resolve() / str(asset["path"])
            if candidate.parent != directory or candidate.is_symlink():
                return None
        except (KeyError, TypeError, ValueError):
            return None
        if not candidate.is_file() or sha256_file(candidate) != asset.get("sha256"):
            return None
    return cached["assets"]


CAPTION_RE = re.compile(
    r"^\s*(?:(?:extended\s+data\s+)?(?:figure|fig\.?)|图)\s*"
    r"([0-9]+[a-z]?)\s*[\.:：]?\s*(.+)",
    re.IGNORECASE | re.DOTALL,
)
ARCHITECTURE_TERMS = {
    "architecture",
    "architectural",
    "block diagram",
    "framework",
    "hardware design",
    "method overview",
    "model overview",
    "overview",
    "pipeline",
    "schematic",
    "sensor design",
    "system design",
    "system overview",
    "training and inference",
    "workflow",
}
RESULT_TERMS = {
    "accuracy",
    "ablation",
    "benchmark",
    "comparison",
    "evaluation",
    "performance",
    "quantitative",
    "result",
    "success rate",
}
CONTEXT_TERMS = {
    "demonstration",
    "hardware",
    "manipulation task",
    "real robot",
    "robot setup",
    "sensor",
    "task overview",
}
REFERENCE_START_RE = re.compile(
    r"^(?:shows?|depicts?|illustrates?|presents?|provides?)\b",
    re.IGNORECASE,
)
ARXIV_ID_RE = re.compile(r"^(?:arxiv:)?([0-9]{4}\.[0-9]{4,5})(?:v([0-9]+))?$", re.I)
MAX_HTML_PAGE_BYTES = 16 * 1024 * 1024
MAX_HTML_IMAGE_BYTES = 25 * 1024 * 1024
HTML_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "source", "track", "wbr",
}


@dataclass(frozen=True)
class CaptionCandidate:
    page_index: int
    figure_number: str
    caption: str
    rectangle: fitz.Rect
    kind: str
    score: float


@dataclass(frozen=True)
class HtmlFigure:
    figure_number: str
    caption: str
    source_url: str


class _ArxivFigureParser(HTMLParser):
    """Extract single-image captioned figures from arXiv's LaTeXML HTML."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url.rstrip("/") + "/"
        self.depth = 0
        self.images: list[str] = []
        self.caption_parts: list[str] = []
        self.in_caption = False
        self.figures: list[HtmlFigure] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        classes = set(str(values.get("class") or "").split())
        if tag == "figure" and "ltx_figure" in classes and self.depth == 0:
            self.depth = 1
            self.images = []
            self.caption_parts = []
            return
        if not self.depth:
            return
        if tag == "img" and values.get("src"):
            self.images.append(urljoin(self.base_url, str(values["src"])))
        if tag in HTML_VOID_TAGS:
            return
        self.depth += 1
        if tag == "figcaption":
            self.in_caption = True

    def handle_data(self, data: str) -> None:
        if self.depth and self.in_caption:
            self.caption_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in HTML_VOID_TAGS:
            return
        if not self.depth:
            return
        if tag == "figcaption":
            self.in_caption = False
        self.depth -= 1
        if tag != "figure" or self.depth:
            return
        caption = _normalized_text(" ".join(self.caption_parts))
        match = CAPTION_RE.match(caption)
        if match and len(self.images) == 1:
            self.figures.append(
                HtmlFigure(
                    figure_number=match.group(1).lower(),
                    caption=_normalized_text(match.group(2)),
                    source_url=self.images[0],
                )
            )
        self.images = []
        self.caption_parts = []


def _safe_arxiv_image_url(url: str, paper_ref: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and parsed.netloc == "arxiv.org"
        and parsed.path.startswith(f"/html/{paper_ref}/")
    )


def _arxiv_html_figures(
    arxiv_id: str,
    version: int,
    *,
    transport: httpx.BaseTransport | None = None,
) -> tuple[dict[str, HtmlFigure], httpx.Client] | tuple[dict[str, HtmlFigure], None]:
    match = ARXIV_ID_RE.fullmatch(arxiv_id.strip())
    if not match:
        return {}, None
    paper_ref = f"{match.group(1)}v{version}"
    html_url = f"https://arxiv.org/html/{paper_ref}"
    client = httpx.Client(
        transport=transport,
        timeout=httpx.Timeout(12.0, connect=5.0),
        # A redirected page or image cannot establish version provenance.
        # Use the original PDF instead of contacting a different location.
        follow_redirects=False,
        headers={"User-Agent": "PaperFlow/1.5 (figure extraction)"},
    )
    try:
        with client.stream("GET", html_url) as response:
            response.raise_for_status()
            final_url = urlparse(str(response.url))
            if (
                final_url.scheme != "https"
                or final_url.hostname != "arxiv.org"
                or "text/html" not in response.headers.get("content-type", "")
            ):
                client.close()
                return {}, None
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > MAX_HTML_PAGE_BYTES:
                    client.close()
                    return {}, None
                chunks.append(chunk)
            html_text = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
        parser = _ArxivFigureParser(html_url)
        parser.feed(html_text)
        figures = {
            item.figure_number: item
            for item in parser.figures
            if _safe_arxiv_image_url(item.source_url, paper_ref)
        }
        return figures, client
    except (httpx.HTTPError, UnicodeError, ValueError, LookupError):
        client.close()
        return {}, None


def _fetch_html_png(
    client: httpx.Client,
    figure: HtmlFigure,
    paper_ref: str = "",
) -> tuple[bytes, int, int] | None:
    try:
        with client.stream("GET", figure.source_url) as response:
            response.raise_for_status()
            final_url = urlparse(str(response.url))
            if final_url.scheme != "https" or final_url.hostname != "arxiv.org":
                return None
            if paper_ref and not _safe_arxiv_image_url(str(response.url), paper_ref):
                return None
            content_type = response.headers.get("content-type", "").split(";", 1)[0]
            if content_type != "image/png":
                return None
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > MAX_HTML_IMAGE_BYTES:
                    return None
                chunks.append(chunk)
            payload = b"".join(chunks)
        if not payload:
            return None
        pixmap = fitz.Pixmap(payload)
        if pixmap.width < 80 or pixmap.height < 60:
            return None
        return payload, pixmap.width, pixmap.height
    except (httpx.HTTPError, RuntimeError, ValueError):
        return None


def _normalized_text(value: str) -> str:
    return " ".join(value.replace("\u00ad", "").split())


def _classify(caption: str) -> tuple[str, float]:
    lowered = caption.casefold()
    architecture_hits = sum(term in lowered for term in ARCHITECTURE_TERMS)
    result_hits = sum(term in lowered for term in RESULT_TERMS)
    result_led = re.match(
        r"^(?:ablation|benchmark|comparison|evaluation|performance|"
        r"quantitative|results?)\b",
        lowered,
    )
    if result_led or (result_hits >= 2 and result_hits > architecture_hits):
        return "result", 62.0 + result_hits * 4
    if architecture_hits:
        return "architecture", 100.0 + architecture_hits * 8
    if result_hits:
        return "result", 62.0 + result_hits * 4
    context_hits = sum(term in lowered for term in CONTEXT_TERMS)
    if context_hits:
        return "figure", 52.0 + context_hits * 3
    return "figure", 40.0


def _caption_candidates(document: fitz.Document) -> list[CaptionCandidate]:
    candidates: list[CaptionCandidate] = []
    for page_index, page in enumerate(document):
        for block in page.get_text("blocks"):
            text = _normalized_text(str(block[4]))
            match = CAPTION_RE.match(text)
            if not match:
                continue
            figure_number = match.group(1).lower()
            caption = _normalized_text(match.group(2))
            if len(caption) < 8:
                continue
            kind, score = _classify(caption)
            if figure_number.rstrip("abcdefghijklmnopqrstuvwxyz") in {"1", "2"}:
                score += 12
            score += max(0, 12 - page_index)
            if REFERENCE_START_RE.match(caption):
                score -= 60
            candidates.append(
                CaptionCandidate(
                    page_index=page_index,
                    figure_number=figure_number,
                    caption=caption,
                    rectangle=fitz.Rect(block[:4]),
                    kind=kind,
                    score=score,
                )
            )
    best_by_number: dict[str, CaptionCandidate] = {}
    for candidate in candidates:
        existing = best_by_number.get(candidate.figure_number)
        if existing is None or candidate.score > existing.score:
            best_by_number[candidate.figure_number] = candidate
    return list(best_by_number.values())


def _select_candidates(
    candidates: list[CaptionCandidate],
    max_assets: int,
    *,
    quality_threshold: float = 48.0,
) -> list[CaptionCandidate]:
    """Select a variable number of non-duplicate, high-value figures."""
    ranked = sorted(candidates, key=lambda item: (-item.score, item.page_index))
    selected: list[CaptionCandidate] = []
    covered: set[str] = set()
    selected_terms: list[set[str]] = []
    remaining = list(ranked)
    while remaining and len(selected) < max_assets:
        scored: list[tuple[float, CaptionCandidate, set[str]]] = []
        for candidate in remaining:
            terms = {
                term
                for term in re.findall(r"[a-z0-9]{3,}", candidate.caption.casefold())
                if term not in {"figure", "shows", "using", "with", "from", "that"}
            }
            duplicate = max(
                (
                    len(terms & previous) / max(1, len(terms | previous))
                    for previous in selected_terms
                ),
                default=0.0,
            )
            coverage_bonus = 14.0 if candidate.kind not in covered else 0.0
            marginal = candidate.score + coverage_bonus - duplicate * 45.0
            scored.append((marginal, candidate, terms))
        marginal, candidate, terms = max(
            scored, key=lambda item: (item[0], -item[1].page_index)
        )
        required_coverage = candidate.kind in {"architecture", "result"} and candidate.kind not in covered
        if marginal < quality_threshold and not required_coverage:
            break
        selected.append(candidate)
        selected_terms.append(terms)
        covered.add(candidate.kind)
        remaining.remove(candidate)

    kind_order = {"architecture": 0, "result": 1, "figure": 2}
    return sorted(
        selected,
        key=lambda item: (
            kind_order[item.kind],
            -item.score,
            item.page_index,
            item.figure_number,
        ),
    )


def _intersects_horizontally(left: fitz.Rect, right: fitz.Rect) -> bool:
    overlap = min(left.x1, right.x1) - max(left.x0, right.x0)
    return overlap > min(left.width, right.width) * 0.15


def _visual_rectangles(
    page: fitz.Page,
    caption: fitz.Rect,
    *,
    require_horizontal_overlap: bool = True,
) -> list[fitz.Rect]:
    page_rect = page.rect
    minimum_area = page_rect.get_area() * 0.004
    rectangles: list[fitz.Rect] = []
    for image in page.get_image_info():
        rectangle = fitz.Rect(image["bbox"])
        if (
            rectangle.width >= 60
            and rectangle.height >= 35
            and rectangle.get_area() >= minimum_area
        ):
            rectangles.append(rectangle)
    for drawing in page.get_drawings():
        rectangle = fitz.Rect(drawing["rect"])
        if (
            rectangle.width >= 45
            and rectangle.height >= 25
            and rectangle.get_area() >= minimum_area
        ):
            rectangles.append(rectangle)
    return [
        rectangle
        for rectangle in rectangles
        if rectangle.y0 < caption.y0
        and caption.y0 - rectangle.y1 < page_rect.height * 0.55
        and (
            not require_horizontal_overlap
            or
            caption.width > page_rect.width * 0.55
            or _intersects_horizontally(rectangle, caption)
        )
    ]


def _crop_rectangle(page: fitz.Page, candidate: CaptionCandidate) -> fitz.Rect:
    page_rect = page.rect
    caption = candidate.rectangle
    visual_rectangles = _visual_rectangles(
        page,
        caption,
        require_horizontal_overlap=candidate.kind != "architecture",
    )
    if candidate.kind == "architecture":
        margin = 18
        if visual_rectangles:
            content = fitz.Rect(visual_rectangles[0])
            for rectangle in visual_rectangles[1:]:
                content.include_rect(rectangle)
            content.include_rect(caption)
            if (
                content.width > page_rect.width * 0.55
                or caption.width > page_rect.width * 0.55
            ):
                x0, x1 = margin, page_rect.width - margin
            else:
                x0 = max(margin, content.x0 - 12)
                x1 = min(page_rect.width - margin, content.x1 + 12)
            safe_top = max(
                margin,
                caption.y0 - page_rect.height * 0.58,
            )
            return fitz.Rect(
                x0,
                min(safe_top, max(margin, content.y0 - 14)),
                x1,
                min(page_rect.height - margin, content.y1 + 6),
            )
        return fitz.Rect(
            margin,
            max(margin, caption.y0 - page_rect.height * 0.48),
            page_rect.width - margin,
            min(page_rect.height - margin, caption.y1 + 6),
        )
    if visual_rectangles:
        content = fitz.Rect(visual_rectangles[0])
        for rectangle in visual_rectangles[1:]:
            content.include_rect(rectangle)
        content.include_rect(caption)
        clip = fitz.Rect(
            content.x0 - 12,
            content.y0 - 12,
            content.x1 + 12,
            content.y1 + 6,
        )
    else:
        margin = 24
        if caption.width < page_rect.width * 0.55:
            midpoint = page_rect.width / 2
            if caption.x0 + caption.width / 2 < midpoint:
                x0, x1 = margin, midpoint - 6
            else:
                x0, x1 = midpoint + 6, page_rect.width - margin
        else:
            x0, x1 = margin, page_rect.width - margin
        clip = fitz.Rect(
            x0,
            max(margin, caption.y0 - page_rect.height * 0.42),
            x1,
            min(page_rect.height - margin, caption.y1 + 6),
        )
    clip &= page_rect
    return clip


def _safe_asset_directory(root: Path, asset_dir: Path) -> Path:
    resolved_root = root.resolve()
    try:
        relative = asset_dir.absolute().relative_to(root.absolute())
    except ValueError as exc:
        raise ValueError("Visual asset directory must stay inside the vault") from exc
    if (
        not relative.parts
        or ".." in relative.parts
        or relative.suffix != ".assets"
        or asset_dir.resolve() != resolved_root / relative
    ):
        raise ValueError("Expected a dedicated .assets directory without links inside the vault")
    return resolved_root / relative


def _generated_files(root: Path, directory: Path, paper_uid: str) -> set[str]:
    """Only replace files proven to belong to this manifest. Missing PNGs are repairable."""
    if not directory.exists():
        return set()
    entries = list(directory.iterdir())
    if not entries:
        return set()
    error = f"Refusing to replace unmanaged visual files in {directory}"
    if any(item.is_symlink() or not item.is_file() for item in entries):
        raise ValueError(error)
    try:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(error) from exc
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema_version") != 1
        or manifest.get("paper_uid") != paper_uid
        or not isinstance(manifest.get("assets"), list)
    ):
        raise ValueError(error)
    digests = {
        asset.get("path"): asset.get("sha256")
        for asset in manifest["assets"]
        if isinstance(asset, dict) and isinstance(asset.get("path"), str)
    }
    for item in entries:
        if item.name == "manifest.json":
            continue
        if (
            not re.fullmatch(r"figure-[0-9a-z-]+-p[0-9]+\.png", item.name)
            or digests.get(item.relative_to(root.resolve()).as_posix()) != sha256_file(item)
        ):
            raise ValueError(error)
    return {item.name for item in entries}


def extract_visual_assets(
    pdf_path: Path,
    asset_dir: Path,
    *,
    root: Path,
    paper_uid: str,
    max_assets: int = 12,
    quality_threshold: float = 48.0,
    dpi: int = 180,
    arxiv_id: str = "",
    arxiv_version: int = 1,
    html_transport: httpx.BaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Extract caption-backed paper figures as rebuildable derived assets."""
    if max_assets < 0:
        raise ValueError("max_assets must be non-negative")
    asset_dir = _safe_asset_directory(root, asset_dir)
    asset_dir.parent.mkdir(parents=True, exist_ok=True)
    pdf_sha256 = sha256_file(pdf_path)
    identity = {
        "extractor_version": VISUAL_EXTRACTOR_VERSION,
        "paper_uid": paper_uid,
        "pdf_sha256": pdf_sha256,
        "asset_dir": asset_dir.relative_to(root.resolve()).as_posix(),
        "max_assets": max_assets,
        "quality_threshold": quality_threshold,
        "dpi": dpi,
        "arxiv_id": arxiv_id,
        "arxiv_version": arxiv_version,
    }
    cache_key = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    cache_path = root / ".paperflow/cache/visuals" / f"{cache_key}.json"
    cached_assets = _cached_visual_assets(root, cache_path, identity)
    if cached_assets is not None:
        cached_manifest = {
            "schema_version": 1,
            "paper_uid": paper_uid,
            "pdf_sha256": pdf_sha256,
            "assets": cached_assets,
        }
        path = asset_dir / "manifest.json"
        if path.is_symlink():
            raise ValueError("Refusing to replace a linked visual manifest")
        if not path.exists():
            atomic_json(path, cached_manifest)
            return cached_assets
        # Another extraction setting may have generated a superset of the
        # cached images. Rebuild it rather than orphaning PNGs from its manifest.
        if json.loads(path.read_text(encoding="utf-8")) == cached_manifest:
            return cached_assets
    staging_dir = Path(
        tempfile.mkdtemp(
            prefix=f".{asset_dir.name}.staging-",
            dir=str(asset_dir.parent),
        )
    )
    assets: list[dict[str, Any]] = []
    html_figures: dict[str, HtmlFigure] = {}
    html_client: httpx.Client | None = None
    paper_ref = ""
    try:
        if arxiv_id:
            match = ARXIV_ID_RE.fullmatch(arxiv_id.strip())
            if match:
                paper_ref = f"{match.group(1)}v{arxiv_version}"
            html_figures, html_client = _arxiv_html_figures(
                arxiv_id,
                arxiv_version,
                transport=html_transport,
            )
        with fitz.open(pdf_path) as document:
            candidates = _select_candidates(
                _caption_candidates(document),
                max_assets,
                quality_threshold=quality_threshold,
            )
            for candidate in candidates:
                page = document[candidate.page_index]
                safe_number = re.sub(r"[^0-9a-z]+", "-", candidate.figure_number)
                filename = f"figure-{safe_number}-p{candidate.page_index + 1}.png"
                target = staging_dir / filename
                temporary = target.with_name(f".{target.name}.tmp.png")
                html_figure = html_figures.get(candidate.figure_number)
                downloaded = (
                    _fetch_html_png(html_client, html_figure, paper_ref)
                    if html_client is not None and html_figure is not None
                    else None
                )
                if downloaded is not None:
                    payload, width, height = downloaded
                    temporary.write_bytes(payload)
                    source_type = "arxiv-html"
                    source_url = html_figure.source_url
                else:
                    clip = _crop_rectangle(page, candidate)
                    if clip.width < 80 or clip.height < 60:
                        continue
                    pixmap = page.get_pixmap(
                        matrix=fitz.Matrix(dpi / 72, dpi / 72),
                        clip=clip,
                        alpha=False,
                    )
                    pixmap.save(temporary)
                    width, height = pixmap.width, pixmap.height
                    source_type = "pdf-crop"
                    source_url = ""
                temporary.replace(target)
                asset = {
                    "id": f"figure-{safe_number}",
                    "figure_number": candidate.figure_number,
                    "kind": candidate.kind,
                    "caption": candidate.caption,
                    "page": candidate.page_index + 1,
                    "path": (asset_dir / filename)
                    .relative_to(root.resolve())
                    .as_posix(),
                    "width": width,
                    "height": height,
                    "sha256": sha256_file(target),
                    "score": round(candidate.score, 2),
                    "source_type": source_type,
                }
                if source_url:
                    asset["source_url"] = source_url
                assets.append(asset)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise
    finally:
        if html_client is not None:
            html_client.close()
    manifest = {
        "schema_version": 1,
        "paper_uid": paper_uid,
        "pdf_sha256": pdf_sha256,
        "assets": assets,
    }
    try:
        atomic_json(staging_dir / "manifest.json", manifest)
        previous = asset_dir.with_name(
            f".{asset_dir.name}.previous-{uuid.uuid4().hex}"
        )
        _safe_asset_directory(root.resolve(), asset_dir)
        generated = _generated_files(root, asset_dir, paper_uid)
        if asset_dir.exists():
            asset_dir.replace(previous)
        try:
            staging_dir.replace(asset_dir)
        except Exception:
            if previous.exists() and not asset_dir.exists():
                previous.replace(asset_dir)
            raise
        # Never recursively delete the old directory. A file added during
        # the handoff must remain intact even if it was absent at preflight.
        if previous.exists():
            for name in generated:
                (previous / name).unlink(missing_ok=True)
            previous.rmdir()
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise
    atomic_json(cache_path, {"identity": identity, "assets": assets})
    return assets


def refresh_record_visuals(
    root: Path,
    record: dict[str, Any],
    *,
    max_assets: int = 12,
    quality_threshold: float = 48.0,
    local_only: bool = False,
) -> dict[str, Any]:
    pdf_relative = str(record.get("paper_pdf_path") or "")
    if not pdf_relative:
        raise ValueError(f"{record.get('paper_uid', 'paper')} has no local PDF")
    pdf_path = root / pdf_relative
    try:
        pdf_path.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError("Paper PDF path must stay inside the vault") from exc
    if not pdf_path.is_file():
        raise FileNotFoundError(pdf_path)
    extraction = dict(record.get("extraction") or {})
    extraction["visual_assets"] = extract_visual_assets(
        pdf_path,
        pdf_path.with_suffix(".assets"),
        root=root,
        paper_uid=str(record["paper_uid"]),
        max_assets=max_assets,
        quality_threshold=quality_threshold,
        arxiv_id="" if local_only else str(record.get("paper_arxiv_id") or ""),
        arxiv_version=int(record.get("paper_arxiv_version") or record.get("paper_version") or record.get("source_version") or 1),
    )
    extraction["visual_extraction_status"] = (
        "complete" if extraction["visual_assets"] else "no-captioned-figures"
    )
    extraction.pop("visual_extraction_error", None)
    record["extraction"] = extraction
    return record


def save_visual_projection(cfg, path: Path, record: dict[str, Any]) -> None:
    from paperflow.data.records import split_legacy_record
    from paperflow.paths.templates import safe_component

    if cfg.workspace:
        paper_id = safe_component(
            str(
                record.get("paper_arxiv_id")
                or record["paper_uid"]
            ).replace(":", "_")
        )
        derived_path = (
            cfg.root / ".paperflow/data/derived" / f"{paper_id}.json"
        )
        layer_paths = dict(record.get("layer_paths") or {})
        layer_paths["derived"] = derived_path.relative_to(cfg.root).as_posix()
        record["layer_paths"] = layer_paths
        _, _, _, derived = split_legacy_record(record)
        if derived_path.exists():
            existing_derived = json.loads(
                derived_path.read_text(encoding="utf-8")
            )
            derived.extensions = dict(
                existing_derived.get("extensions") or {}
            )
        atomic_json(derived_path, derived.model_dump(mode="json"))
    atomic_json(path, record)
