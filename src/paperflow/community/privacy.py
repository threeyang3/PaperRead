from __future__ import annotations

import re
from typing import Any


SECRET_PATTERNS = [
    re.compile(r"(?i)(?:api[_-]?key|token|password|cookie|authorization)\s*[:=]\s*\S+"),
    re.compile(r"(?i)\b(?:sk[-_]|ghp_|github_pat_)[A-Za-z0-9_-]{12,}\b"),
]
SECRET_KEY = re.compile(r"(?i)(?:api[_-]?key|(?:access[_-]?)?token|password|cookie|authorization)")
PATH_PATTERN = re.compile(
    r"(?i)(?:[A-Z]:[\\/](?:Users[\\/])?|/home/|/Users/|\\\\[^\\]+\\)"
)
MAIL_PATTERN = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
ACTIVE_CONTENT = re.compile(
    r"(?is)<\s*(?:script|iframe|object|embed|style)\b|"
    r"(?:javascript|data|vbscript)\s*:|on\w+\s*="
)
IMAGE_OR_PDF = re.compile(
    r"(?i)<\s*(?:img|picture|svg)\b|!\[\[|!\[[^\]]*\][(\[]|"
    r"\[\[[^\]]+\.(?:png|jpe?g|gif|svg|webp|pdf)"
)


def scan_community_contribution(value: dict[str, Any]) -> list[str]:
    findings: list[str] = []
    # Public extensions, tags and anchor context must pass the same gates as
    # body text; scanning selected top-level fields leaves nested leaks open.
    def strings(item):
        if isinstance(item, dict):
            for key, content in item.items():
                if str(key).casefold().startswith("user_"):
                    findings.append("private user_* property")
                if SECRET_KEY.fullmatch(str(key)):
                    findings.append("credential-like value")
                yield str(key)
                yield from strings(content)
        elif isinstance(item, list):
            for content in item:
                yield from strings(content)
        elif isinstance(item, str):
            yield item
    text = "\n".join(strings(value))
    if "USER_NOTES_START" in text or "USER_NOTES_END" in text:
        findings.append("user notes marker")
    if PATH_PATTERN.search(text):
        findings.append("absolute/local path")
    if MAIL_PATTERN.search(text):
        findings.append("email address")
    if ACTIVE_CONTENT.search(text):
        findings.append("active HTML or unsafe URI scheme")
    if IMAGE_OR_PDF.search(text):
        findings.append("image or PDF embedding")
    if any(pattern.search(text) for pattern in SECRET_PATTERNS):
        findings.append("credential-like value")
    anchor = value.get("anchor") or {}
    if len(str(anchor.get("exact_quote", ""))) > 500:
        findings.append("quoted passage exceeds 500 characters")
    if len(text.encode("utf-8")) > 64 * 1024:
        findings.append("contribution exceeds 64 KiB")
    return sorted(set(findings))
