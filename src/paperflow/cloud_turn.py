"""Wire format for a single opted-in public reply. Also deployed on its own."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
import re
import unicodedata

SECTIONS = {
    "problem": "研究问题",
    "contributions": "主要贡献",
    "method": "方法",
    "experiments": "实验设计",
    "results": "结果",
    "limitations": "局限",
}
FIELDS = frozenset(
    {
        "id",
        "paper_uid",
        "pdf_sha256",
        "source_version",
        "provider",
        "model",
        "section",
        "question",
        "answer",
        "local_date",
    }
)
MAX_BYTES = 352 * 1024
PUBLIC_UID = re.compile(
    r"arxiv:(?:[0-9]{4}\.[0-9]{4,5}|[a-z.-]+/[0-9]{7})|doi:10\.[0-9]{4,9}/[-a-z0-9._;()/:]+"
)
# Both ends reject credentials, local links, reserved boundaries and embedded
# active content. This is defense in depth, never a substitute for consent.
_PRIVATE = re.compile(
    r"<!--|-->|paperflow[-_ ](?:mcp|turn)|USER_NOTES_|-----BEGIN [^-]{0,64}PRIVATE KEY|"
    r"\b(?:sk-(?:proj-)?[a-z0-9_-]{15,}|gh[pousr]_[a-z0-9]{16,}|github_pat_[a-z0-9_]{15,}"
    r"|AKIA[A-Z0-9]{16}|AIza[A-Z0-9_-]{32,}|eyJ[\w-]{12,}\.[\w-]{5,}\.[\w-]{5,})|"
    r"\b(?:bearer|basic)\s+[a-z0-9._/+=~-]{12,}|"
    r"(?:api[_ -]?key|client[_-]?secret|password|passphrase|authorization|set-cookie|cookie|"
    r"access[_-]?token|refresh[_-]?token|token|secret|signature|密码|密钥|口令)['\" ]*\s*[:=：]\s*\S|"
    r"file://|(?:/Users/|/home/|/private/|~/|(?<![A-Za-z])[A-Z]:[\\/])|(?:obsidian|zotero)://|"
    r"https?://(?:[^/\s]+@|(?:localhost|127\.0\.0\.1|\[::1\])\b|[^\s]+[?&](?:key|sig|code)=)|"
    r"\[\[|!\[|\]\s*\(\s*(?:javascript|data):|<\s*(?:script|iframe|object|embed|form|img)\b|"
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\u200b\u202a-\u202e\ufeff]",
    re.I,
)


def digest(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("Invalid public turn digest")
    return value


def validate(turn: dict) -> str:
    """Return a fingerprint covering exactly the public fields."""
    if (
        not isinstance(turn, dict)
        or turn.keys() != FIELDS
        or type(turn["source_version"]) is not int
        or not 1 <= turn["source_version"] <= 10**9
        or any(not isinstance(v, str) for k, v in turn.items() if k != "source_version")
        or turn["provider"] not in ("chatgpt-web", "deepseek-web", "gemini-web")
        or turn["section"] not in SECTIONS
        or not PUBLIC_UID.fullmatch(turn["paper_uid"])
        or len(turn["paper_uid"]) > 256
        or date.fromisoformat(turn["local_date"]).isoformat() != turn["local_date"]
        or not turn["model"].isprintable()
    ):
        raise ValueError("Invalid public turn")
    digest(turn["id"])
    digest(turn["pdf_sha256"])
    for key, limit in (("model", 200), ("question", 2000), ("answer", 74000)):
        field = turn[key]
        if (
            not field.strip()
            or len(field) > limit
            or _PRIVATE.search(unicodedata.normalize("NFKC", field))
        ):
            raise ValueError("Public reply failed privacy or content checks. Review locally.")
    encoded = json.dumps(turn, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    if len(encoded) > MAX_BYTES:
        raise ValueError("Public reply too large")
    return sha256(encoded).hexdigest()
