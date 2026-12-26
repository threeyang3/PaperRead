"""Daily public arXiv suggestions and version checks. No Vault, credentials or PDFs."""

from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import http.client
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlencode
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

BEIJING = ZoneInfo("Asia/Shanghai")
ATOM = "{http://www.w3.org/2005/Atom}"
ID = r"(?:[0-9]{4}\.[0-9]{4,5}|[a-zA-Z.-]{1,24}/[0-9]{7})"
ABS = re.compile(rf"https?://arxiv\.org/abs/({ID})(?:v([1-9][0-9]{{0,4}}))?")
FEED_LIMIT = 2 * 1024 * 1024
REPORT_LIMIT = 128 * 1024
BATCH = 50
QUERY = "cat:cs.RO OR ((cat:cs.CV OR cat:cs.AI) AND (all:robot OR all:embodied))"
TOPICS = {
    "robot learning": r"robot(?:ic)? learning|imitation learning|reinforcement learning|sim.to.real",
    "manipulation": r"manipulat\w*|grasp\w*|dexterous",
    "tactile sensing": r"tactile|haptic\w*|visuotactile",
    "vision-language-action": r"vision.language.action|vlas?",
    "world model": r"world models?",
    "embodied intelligence": r"embodied (?:ai|intelligence|agent\w*)|humanoids?|legged robots?",
}


def catalog(repo: Path) -> dict[str, int]:
    path = repo / "catalog.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 12 * 1024 * 1024:
        raise ValueError("Invalid public catalog")
    versions = {}
    for item in json.loads(path.read_bytes())["papers"]:
        uid = item["paper_uid"]
        if not uid.startswith("arxiv:"):
            continue
        version = str(item.get("arxiv_version", "")).removeprefix("v")
        if not re.fullmatch(ID, uid[6:]) or not re.fullmatch(r"[1-9][0-9]{0,4}", version):
            raise ValueError("Invalid public catalog identity")
        if uid in versions:
            raise ValueError("Duplicate catalog identity")
        versions[uid] = int(version)
    return versions


class Feeds:
    """Fixed HTTPS endpoints only. No proxy credentials, redirects, retries or parallel calls."""

    def __init__(self):
        self.next_request = 0.0

    def get(self, *, rss=False, **params) -> bytes:
        delay = self.next_request - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        host = "rss.arxiv.org" if rss else "export.arxiv.org"
        path = "/rss/cs.RO" if rss else "/api/query?" + urlencode(params)
        conn = http.client.HTTPSConnection(host, timeout=16)
        try:
            conn.request(
                "GET",
                path,
                headers={"User-Agent": "PaperFlow/1 (+https://github.com/threeyang3/PaperRead)"},
            )
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ValueError("Unavailable feed")
                return response.read(FEED_LIMIT + 1)
        finally:
            conn.close()
            self.next_request = time.monotonic() + 3.5


def entries(raw: bytes, *, rss=False) -> list[dict]:
    if len(raw) > FEED_LIMIT:
        raise ValueError("Oversized feed")
    text = raw.decode("utf-8-sig")
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("Unsupported XML declarations")
    root = ET.fromstring(text)
    if root.tag != ("rss" if rss else ATOM + "feed"):
        raise ValueError("Unexpected feed")
    results = []
    for node in root.findall("./channel/item" if rss else ATOM + "entry"):
        match = ABS.fullmatch((node.findtext("link" if rss else ATOM + "id") or "").strip())
        if not match:
            continue
        identity, revision = match.groups()
        if rss:
            title = node.findtext("title")
            summary = node.findtext("description") or ""
            categories = ["cs.RO"]
            published = node.findtext("pubDate") or root.findtext("./channel/pubDate")
            # arXiv's RSS often omits the revision in <link> but states it in the summary.
            prefix = re.match(rf"\s*arXiv:{re.escape(identity)}v([1-9][0-9]{{0,4}})\b", summary)
            if not revision and prefix:
                revision = prefix[1]
        else:
            title = node.findtext(ATOM + "title")
            summary = node.findtext(ATOM + "summary") or ""
            categories = [
                c.get("term")
                for c in node.findall(ATOM + "category")
                if re.fullmatch(r"[A-Za-z.-]{1,24}", c.get("term", ""))
            ][:8]
            published = node.findtext(ATOM + "published")
        if not title or not title.strip() or not published or (not rss and not revision):
            continue
        try:
            stamp = (
                email.utils.parsedate_to_datetime(published)
                if rss
                else dt.datetime.fromisoformat(published)
            )
            if not stamp.tzinfo:
                continue
        except (ValueError, OverflowError, TypeError):
            continue
        terms = " ".join((title + " " + summary[:5000]).lower().split())
        topics = [name for name, rule in TOPICS.items() if re.search(rf"\b(?:{rule})\b", terms)]
        results.append(
            {
                "paper_uid": "arxiv:" + identity,
                "version": int(revision) if revision else None,
                "title": " ".join(title.split())[:200],
                "published": stamp.astimezone(BEIJING).date().isoformat(),
                "url": "https://arxiv.org/abs/" + identity + ("v" + revision if revision else ""),
                "categories": categories,
                "topics": topics,
            }
        )
    if not results:
        raise ValueError("Empty or invalid feed")
    return results


FEED_ERRORS = (OSError, ValueError, ET.ParseError, http.client.HTTPException)


def build(versions: dict[str, int], old: dict, feeds: Feeds) -> dict:
    now = dt.datetime.now(BEIJING).isoformat(timespec="seconds")
    attempted = sorted(versions)
    # Bound work for larger archives while cycling through the entire catalog.
    if len(attempted) > BATCH * 4:
        offset = (dt.date.fromisoformat(now[:10]).toordinal() * BATCH * 4) % len(attempted)
        attempted = (attempted[offset:] + attempted[:offset])[: BATCH * 4]
    checked = {}
    api_ok = True
    for start in range(0, len(attempted), BATCH):
        batch = attempted[start : start + BATCH]
        try:
            raw = feeds.get(id_list=",".join(uid[6:] for uid in batch), max_results=len(batch))
            for entry in entries(raw):
                uid = entry["paper_uid"]
                if uid in batch and entry["version"] >= versions[uid]:
                    checked[uid] = entry
        except FEED_ERRORS:
            api_ok = False
            break

    latest, source = [], "cached"
    if api_ok:
        try:
            latest = entries(
                feeds.get(
                    search_query=QUERY,
                    start=0,
                    max_results=100,
                    sortBy="submittedDate",
                    sortOrder="descending",
                )
            )
            source = "api"
        except FEED_ERRORS:
            pass
    if not latest:
        try:
            latest = entries(feeds.get(rss=True), rss=True)
            source = "rss"
        except FEED_ERRORS:
            if not checked:
                raise ValueError("No usable upstream data") from None

    candidates = {}
    for entry in latest:
        uid = entry["paper_uid"]
        if uid in versions:
            if entry["version"] and entry["version"] >= versions[uid]:
                if uid not in checked or checked[uid]["version"] < entry["version"]:
                    checked[uid] = entry
        elif entry["topics"] and set(entry["categories"]) & {"cs.RO", "cs.AI", "cs.CV"}:
            if uid not in candidates or (entry["version"] or 0) > (candidates[uid]["version"] or 0):
                candidates[uid] = entry
    ranked = sorted(
        candidates.values(), key=lambda e: (len(e["topics"]), e["published"]), reverse=True
    )
    if not latest:
        ranked = [e for e in old.get("candidates", []) if e["paper_uid"] not in versions]
    updates = {
        e["paper_uid"]: e
        for e in old.get("updates", [])
        if versions.get(e["paper_uid"]) == e["archived_version"]
        and e["version"] > e["archived_version"]
    }
    for uid, entry in checked.items():
        if entry["version"] > max(versions[uid], updates.get(uid, {}).get("version", 0)):
            updates[uid] = {k: entry[k] for k in ("paper_uid", "title", "version", "url")}
            updates[uid]["archived_version"] = versions[uid]
    limited = len(updates) > 75
    return {
        "schema_version": 1,
        "generated_at": now,
        "status": "ok"
        if source == "api" and len(checked) == len(versions) and not limited
        else "partial",
        "source": source,
        "discovered_at": now if latest else old.get("discovered_at"),
        "checked": len(checked),
        "total": len(versions),
        "candidates": ranked[:20],
        "updates": [updates[uid] for uid in sorted(updates)[:75]],
        "updates_total": len(updates),
    }


def refresh(repo: Path, output: Path) -> dict:
    old = {}
    if output.is_file() and not output.is_symlink() and output.stat().st_size <= REPORT_LIMIT:
        old = json.loads(output.read_bytes())
    report = build(catalog(repo), old, Feeds())
    raw = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode()
    if len(raw) > REPORT_LIMIT:
        raise ValueError("Report size exceeded")
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as tmp:
        path = Path(tmp.name)
        try:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.fchmod(tmp.fileno(), 0o640)
            os.replace(path, output)
        finally:
            path.unlink(missing_ok=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = refresh(args.repo, args.output)
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        raise SystemExit("Discovery refresh unavailable; previous report retained") from None
    print(
        json.dumps(
            {key: result[key] for key in ("status", "source", "checked", "total", "updates_total")}
        )
    )
