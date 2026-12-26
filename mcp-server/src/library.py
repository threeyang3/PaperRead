"""ReadPaper v1 公开索引。仅消费调用方传入的 JSON，不打开文件或网络。"""

from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import re
import unicodedata
from urllib.parse import quote, urlsplit

_REPO = "https://github.com/threeyang3/ReadPaper/blob/"
_KINDS = {"reading-note", "discussion", "feed-analysis", "web-analysis", "community"}
_UID = (r"(?:arxiv:(?:\d{4}\.\d{4,5}|[A-Za-z][A-Za-z.\-]+/\d{7})|doi:10\.\d{4,9}/\S+"
        r"|url:[0-9a-f]{16}|local:[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})")
_DIGEST = r"[a-f0-9]{64}"


def _require(ok, message="Invalid ReadPaper index"):
    if not ok:
        raise ValueError(message)


def _string(value, n=512, *, empty=False):
    _require(isinstance(value, str) and len(value) <= n and (empty or value.strip()))
    _require("\0" not in value and re.search(r"[\ud800-\udfff]", value) is None)
    return value


def _number(value, start, end):
    _require(type(value) is int and start <= value <= end, "Integer outside allowed range")
    return value


def _rows(data, name):
    _require(isinstance(data, dict) and type(data.get("schema_version")) is int
             and data["schema_version"] == 1, "Expected ReadPaper schema v1")
    items = data.get(name)
    _require(isinstance(items, list) and items and all(isinstance(i, dict) for i in items))
    return items


def _path(value):
    value = _string(value)
    parts = value.split("/")
    _require(len(parts) > 1 and parts[0] == "papers" and
             not re.search(r"[\\%?#:\x00-\x1f\x7f]", value) and
             all(p.strip() and p == p.strip() and p not in (".", "..") for p in parts),
             "Invalid archive path")
    return value


def _check_link(value):
    value = _string(value, 2048)
    _require(not re.search(r"[\s\\\x00-\x1f\x7f]", value))
    url = urlsplit(value)
    _require(url.scheme == "https" and url.hostname and not url.fragment
             and "@" not in url.netloc and url.port in (None, 443), "Invalid source URL")


def _norm(s):
    s = unicodedata.normalize("NFKC", s).casefold().replace("π", "pi")
    s = s.translate(str.maketrans("", "", "$_{}\\"))
    return re.sub(r"[^\w.]+", " ", s).strip()


def _clip(s, n=240):
    return s if len(s) <= n else s[:n - 1] + "…"


def _excerpt(text, words=()):
    # 返回原文，由匹配位置向前留少量上下文。没有字面命中时保留段首。
    folded = text.lower()
    start = min((at for w in words if (at := folded.find(w)) >= 0), default=0)
    left = max(0, start - 65)
    return ("…" if left else "") + _clip(" ".join(text[left:left + 400].split()))


def _validate_paper(p):
    uid = _string(p.get("paper_uid"), 256)
    _require(re.fullmatch(_UID, uid, flags=re.ASCII) and
             not set(uid.split("/")).intersection(("", ".", "..")))
    _string(p.get("title"), 1024)
    _string(p.get("title_zh", ""), 1024, empty=True)
    _number(p.get("year"), 1000, 9999)
    _path(p.get("metadata_path"))
    if p.get("pdf_path") is not None:
        _path(p["pdf_path"])
    for key in ("authors", "tags", "notes"):
        items = p.get(key, [])
        _require(isinstance(items, list))
        for item in items:
            if key == "notes":
                _path(item)
            else:
                _string(item, 256)
    for key in ("source_url", "source_pdf"):
        if p.get(key) is not None:
            _check_link(p[key])
    if p.get("arxiv_version") is not None:
        _require(re.fullmatch(r"v[1-9]\d*", _string(p["arxiv_version"], 12)))
    if p.get("pdf_sha256") is not None:
        _require(re.fullmatch(_DIGEST, _string(p["pdf_sha256"])))
    _string(p.get("category", ""), 256, empty=True)
    return uid


def _validate_entry(e):
    _require(isinstance(e.get("kind"), str) and e["kind"] in _KINDS)
    _require(re.fullmatch(_DIGEST, _string(e.get("sha256"))))
    _require(all(k in e for k in ("provider", "model", "analyzed_at", "source_version", "pdf_sha256")))
    for name in ("provider", "model"):
        if e[name] is not None:
            _string(e[name], 128)
    if e["analyzed_at"] is not None:
        stamp = datetime.fromisoformat(_string(e["analyzed_at"], 64))
        _require(stamp.tzinfo is not None)
    if e["source_version"] is not None:
        _number(e["source_version"], 1, 10**9)
    if e["pdf_sha256"] is not None:
        _require(re.fullmatch(_DIGEST, _string(e["pdf_sha256"])))
    sections = e.get("sections")
    _require(isinstance(sections, list) and 1 <= len(sections) <= 96)
    for s in sections:
        _require(isinstance(s, dict))
        _string(s.get("heading"), 128)
        _string(s.get("text"), 2_000_000, empty=True)


class Library:
    """按论文聚合。每条阅读记录单独保留来源、版本和稳定的内容标识。"""

    def __init__(self, catalog: dict, analysis: dict, revision: str):
        _require(re.fullmatch(r"[0-9a-f]{40}", _string(revision)), "Invalid Git revision")
        self.revision = revision
        self._papers = {}
        self._entries = defaultdict(dict)
        self._fields = {}
        self._body = defaultdict(list)
        for p in _rows(catalog, "papers"):
            uid = _validate_paper(p)
            _require(uid not in self._papers, "Duplicate paper_uid")
            self._papers[uid] = p
            title = _norm(p["title"] + " " + p.get("title_zh", ""))
            labels = _norm(" ".join([*p.get("authors", []), *p.get("tags", []),
                                     str(p["year"]), p.get("category", "")]))
            self._fields[uid] = (_norm(uid), title, labels)
        paths = set()
        for e in _rows(analysis, "entries"):
            uid = _string(e.get("paper_uid"), 256)
            _require(uid in self._papers, "Unknown analysis paper_uid")
            path = _path(e.get("path"))
            _require(path not in paths, "Duplicate entry path")
            paths.add(path)
            _validate_entry(e)
            key = sha256((path + "\0" + e["sha256"]).encode()).hexdigest()[:24]
            self._entries[uid][key] = e
            for i, s in enumerate(e["sections"]):
                self._body[uid].append((key, i, _norm(s["heading"] + " " + s["text"])))
        _require(self._entries.keys() == self._papers.keys(), "Paper missing from analysis index")
        self.paper_count = len(self._papers)
        self.entry_count = len(paths)
        # 保证一次 fetch 可以列出完整的来源和章节，不默默漏掉记录。
        for uid in self._papers:
            _require(len(self._entries[uid]) <= 32 and len(self._body[uid]) <= 96,
                     "Paper exceeds source directory capacity")

    def _link(self, path):
        return _REPO + self.revision + "/" + quote(path, safe="/")

    def _summary(self, uid):
        p = self._papers[uid]
        # 论文地址由已校验的稳定 ID 构造，忽略任意第三方跳转地址。
        if uid.startswith("arxiv:"):
            url = "https://arxiv.org/abs/" + uid[6:] + (p.get("arxiv_version") or "")
        elif uid.startswith("doi:"):
            url = "https://doi.org/" + quote(uid[4:], safe="/")
        else:
            url = self._link(p["metadata_path"])
        return {"id": uid, "title": p["title"], "url": url}

    def _rank(self, uid, phrase, words):
        ident, title, labels = self._fields[uid]
        score = 0
        sections = self._body[uid]
        hits = [0] * len(sections)
        for word in words:
            match = 0
            for n, (_, _, body) in enumerate(sections):
                if word in body:
                    hits[n] += 1
                    match = 1
            if word in ident:
                score += 12
            elif word in title:
                score += 8
            elif word in labels:
                score += 5
            elif match:
                score += 1
            else:
                return None
        if phrase == ident or phrase == ident.split(" ", 1)[-1]:
            score += 50
        if phrase and phrase in title:
            score += 15
        best = max(range(len(hits)), key=hits.__getitem__)
        key, i, _ = sections[best]
        return score, key, i

    def search(self, query: str, limit: int = 5, offset: int = 0) -> dict:
        """按标题、编号、作者、标签和正文检索；空查询按年份列出。"""
        query = _string(query, 256, empty=True).strip()
        _number(limit, 1, 10)
        _number(offset, 0, 10**9)
        phrase = _norm(query)
        phrase = re.sub(r"^(?:https arxiv.org (?:abs|pdf) |arxiv )?(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?$", r"\1", phrase)
        _require(not query or phrase, "Enter a word or paper ID")
        words = list(dict.fromkeys(phrase.split()))
        _require(len(words) <= 24, "Too many search terms")
        ranked = []
        for uid, p in self._papers.items():
            match = self._rank(uid, phrase, words)
            if match is not None:
                score, key, i = match
                ranked.append((-score, -p["year"], uid, key, i))
        ranked.sort()
        results = []
        for _, _, uid, key, i in ranked[offset:offset + limit]:
            e = self._entries[uid][key]
            s = e["sections"][i]
            results.append({**self._summary(uid), "year": self._papers[uid]["year"],
                            "snippet": _excerpt(s["text"], words), "entry_id": key,
                            "kind": e["kind"], "section": i, "heading": s["heading"],
                            "analysis_url": self._link(e["path"])})
        nxt = offset + len(results)
        return {"results": results, "total": len(ranked), "revision": self.revision,
                "next_offset": nxt if nxt < len(ranked) else None}

    def _record(self, key, e):
        return {"entry_id": key, "url": self._link(e["path"]),
                **{k: e[k] for k in ("kind", "provider", "model", "analyzed_at",
                                      "source_version", "sha256", "pdf_sha256")}}

    def _get(self, uid):
        _require(_string(uid, 256) in self._papers, "Unknown paper_uid; use search first")
        return self._papers[uid]

    def fetch(self, paper_uid: str) -> dict:
        """查看论文和可读的分析目录，保留每个来源的独立元数据。"""
        p = self._get(paper_uid)
        entries = []
        lines = [p["title"], p.get("title_zh", ""), "ReadPaper 公开阅读记录与分析，非论文原文。"]
        for key, e in self._entries[paper_uid].items():
            sections = [{"section": i, "heading": s["heading"], "chars": len(s["text"])}
                        for i, s in enumerate(e["sections"])]
            entries.append({**self._record(key, e), "sections": sections})
            lines.append(f"{key} [{e['kind']}] " + " / ".join(s["heading"] for s in sections))
            if len(entries) == 1:
                lines.append(_excerpt(e["sections"][0]["text"]))
        authors = p.get("authors", [])
        meta = {"revision": self.revision, "title_zh": p.get("title_zh", ""), "year": p["year"],
                "authors": authors[:20], "author_count": len(authors), "tags": p.get("tags", [])[:24],
                "paper_version": p.get("arxiv_version"), "catalog_url": self._link(p["metadata_path"]),
                "entries": entries}
        return {**self._summary(paper_uid), "text": _clip("\n".join(filter(None, lines)), 3600),
                "metadata": meta}

    def read_analysis(self, paper_uid: str, entry_id: str, section: int = 0,
                      offset: int = 0, max_chars: int = 4000) -> dict:
        """按字符翻页；next_offset 用于本节，读完后用 next_section 从零开始。"""
        self._get(paper_uid)
        e = self._entries[paper_uid].get(_string(entry_id, 24))
        _require(e is not None, "Unknown entry_id for paper; use fetch first")
        sections = e["sections"]
        item = sections[_number(section, 0, len(sections) - 1)]
        text = item["text"]
        _number(offset, 0, len(text))
        end = min(len(text), offset + _number(max_chars, 1, 8000))
        return {**self._record(entry_id, e), "revision": self.revision, "paper_uid": paper_uid,
                "paper_url": self._summary(paper_uid)["url"], "section": section,
                "heading": item["heading"], "text": text[offset:end], "offset": offset,
                "chars": len(text), "next_offset": end if end < len(text) else None,
                "next_section": section + 1 if end == len(text) and section + 1 < len(sections) else None}
