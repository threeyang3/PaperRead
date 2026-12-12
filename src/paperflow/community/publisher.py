from __future__ import annotations

import hashlib
import hmac
import json
import tempfile
from pathlib import Path
from typing import Any

from paperflow.community.models import CommunityContribution
from paperflow.annotations.models import Annotation, PaperReview
from paperflow.community.privacy import scan_community_contribution
from paperflow.feed.conflicts import publish_without_overwrite
from paperflow.utils import atomic_write, iso_utc
from paperflow.security.paths import resolve_under, safe_storage_component


def canonical_content_sha256(value: dict[str, Any]) -> str:
    """Hash the public payload using the publisher's canonical JSON contract."""
    payload = dict(value)
    payload.pop("content_sha256", None)
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_content_sha256(value: dict[str, Any]) -> bool:
    expected = str(value.get("content_sha256") or "")
    return expected.isascii() and hmac.compare_digest(
        expected,
        canonical_content_sha256(value),
    )


def normalize_private_contribution(source: dict[str, Any]) -> dict[str, Any]:
    """Project a private annotation/review into the explicitly public contract."""
    source_type = str(source.get("type") or "")
    if source_type == "paperflow-user-annotation":
        annotation = Annotation.model_validate(source)
        revision = annotation.preferred_revision
        quote = revision.anchor.text_quote_selector
        return {
            "contribution_id": annotation.annotation_id,
            "paper_uid": annotation.paper_uid,
            "kind": annotation.kind,
            "body": annotation.body,
            "tags": annotation.tags,
            "created_at": annotation.created_at,
            "anchor": {
                "pdf_version": revision.anchor.pdf_version,
                "pdf_sha256": revision.anchor.pdf_sha256,
                "page": revision.anchor.page,
                "exact_quote": (quote.exact if quote else "")[:500],
                "prefix": (quote.prefix if quote else "")[:120],
                "suffix": (quote.suffix if quote else "")[:120],
            },
        }
    if source_type == "paperflow-user-paper-review":
        review = PaperReview.model_validate(source)
        sections = [
            ("摘要", review.summary),
            ("优点", review.strengths),
            ("局限", review.weaknesses),
            ("问题", review.questions),
            ("复现笔记", review.reproduction_notes),
            ("结论", review.verdict),
        ]
        return {
            "contribution_id": review.review_id,
            "paper_uid": review.paper_uid,
            "kind": "paper-review",
            "body": "\n\n".join(
                f"### {heading}\n\n{body}" for heading, body in sections if body
            ),
            "tags": [],
            "rating": review.rating,
            "anchor": None,
            "created_at": review.created_at,
        }
    if source_type == "paperflow-community-draft":
        return source
    raise ValueError(f"Unsupported private contribution type: {source_type or 'missing'}")


def immutable_snapshot(
    source: dict[str, Any],
    *,
    creator: str,
    license_name: str,
    revision: int = 1,
    supersedes: str = "",
) -> CommunityContribution:
    public = {
        "type": "paperflow-community-contribution",
        "community_data_schema_version": 1,
        "contribution_id": str(source["contribution_id"]),
        "revision": revision,
        "supersedes": supersedes,
        "paper_uid": str(source["paper_uid"]),
        "creator": creator,
        "kind": str(source["kind"]),
        "body": str(source.get("body", "")),
        "tags": list(source.get("tags", [])),
        "rating": source.get("rating"),
        "anchor": source.get("anchor"),
        "license": license_name,
        "created_at": str(source.get("created_at") or iso_utc()),
        "extensions": dict(source.get("extensions") or {}),
    }
    public["content_sha256"] = ""
    normalized = CommunityContribution.model_validate(public).model_dump(mode="json")
    normalized["content_sha256"] = canonical_content_sha256(normalized)
    contribution = CommunityContribution.model_validate(normalized)
    findings = scan_community_contribution(contribution.model_dump(mode="json"))
    if findings:
        raise ValueError("Community privacy scan failed: " + ", ".join(findings))
    return contribution


def snapshot_path(contribution: CommunityContribution) -> Path:
    paper_id = safe_storage_component(contribution.paper_uid, label="paper_uid")
    creator = safe_storage_component(contribution.creator, label="creator")
    contribution_id = safe_storage_component(
        contribution.contribution_id, label="contribution_id"
    )
    return (
        Path("papers") / paper_id / "community" / creator
        / contribution_id / f"r{contribution.revision}.json"
    )


def read_snapshot(raw: bytes, relative: Path) -> CommunityContribution:
    """Validate the exact bytes that would be staged or submitted."""
    if len(raw) > 64 * 1024:
        raise ValueError("snapshot exceeds 64 KiB")
    value = json.loads(raw)
    model = CommunityContribution.model_validate(value)
    if not verify_content_sha256(value):
        raise ValueError("snapshot content hash mismatch")
    if not verify_content_sha256(model.model_dump(mode="json")):
        raise ValueError("snapshot must include normalized schema defaults")
    if relative != snapshot_path(model):
        raise ValueError("snapshot path does not match its identity")
    findings = scan_community_contribution(value)
    if findings:
        raise ValueError("snapshot privacy validation failed: " + ", ".join(findings))
    return model


def _write_snapshot(target: Path, raw: bytes, *, dry_run: bool) -> None:
    """Repeated selection may reuse a revision but must not replace it."""
    if not dry_run and not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as directory:
            temporary = Path(directory) / "snapshot"
            atomic_write(temporary, raw)
            if publish_without_overwrite(temporary, target):
                return
    if target.exists() and target.read_bytes() != raw:
        raise ValueError("immutable community revision already exists, create a new revision")


def build_outbox(
    vault: Path,
    contribution: CommunityContribution,
    *,
    dry_run: bool = True,
) -> dict[str, Any]:
    relative = snapshot_path(contribution)
    raw = (contribution.model_dump_json(indent=2) + "\n").encode("utf-8")
    read_snapshot(raw, relative)
    target = resolve_under(
        vault, ".paperflow", "data", "community", "outbox",
        *relative.parts,
        label="Community outbox path",
    )
    result = {
        "dry_run": dry_run,
        "path": relative.as_posix(),
        "creator": contribution.creator,
        "license": contribution.license,
        "quote": (contribution.anchor.exact_quote if contribution.anchor else ""),
        "rating": contribution.rating,
        "privacy_scan": "passed",
        "git_actions": ["fork", "branch", "commit", "pull-request"],
        "network_changes": 0,
    }
    _write_snapshot(target, raw, dry_run=dry_run)
    return result


def build_pr_tree(vault: Path, destination: Path, *, dry_run: bool = True) -> dict[str, Any]:
    outbox = resolve_under(vault, ".paperflow", "data", "community", "outbox")
    files = sorted(outbox.rglob("r*.json"))
    planned = {}
    for source in files:
        if source.is_symlink() or not source.resolve().is_relative_to(outbox):
            raise ValueError("outbox snapshot must be a local regular file")
        raw = source.read_bytes()
        relative = source.relative_to(outbox)
        read_snapshot(raw, relative)
        target = resolve_under(destination, *relative.parts, label="Community PR staging path")
        _write_snapshot(target, raw, dry_run=True)
        planned[relative.as_posix()] = (target, raw)
    if not dry_run:
        for target, raw in planned.values():
            _write_snapshot(target, raw, dry_run=False)
    return {"dry_run": dry_run, "files": list(planned), "network_changes": 0}
