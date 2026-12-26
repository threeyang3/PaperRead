"""合成数据离线验收。可设置 READPAPER_TEST_DIR 指向公开索引副本。"""

import json
import os
from pathlib import Path
import unittest

from library import Library

REV = "a" * 40
UID = "arxiv:2504.16054"
OTHER = "doi:10.1234/test.5"


def dataset():
    papers = [
        dict(paper_uid=UID, title="$π_{0.5}$ generalist", title_zh="泛化能力",
             year=2025, authors=["Alice Nguyen"], tags=["Sim-to-Real"], arxiv_version="v2",
             metadata_path="papers/one/metadata.json", source_url="https://arxiv.org/abs/2504.16054"),
        dict(paper_uid=OTHER, title="Other", year=2026, metadata_path="papers/two/metadata.json"),
    ]

    def entry(uid, name, body):
        return dict(paper_uid=uid, path=f"papers/{name}.md", kind="feed-analysis",
                    provider="example", model="demo", analyzed_at="2026-07-01T00:00:00+08:00",
                    source_version=1, sha256="f" * 64, pdf_sha256=None,
                    sections=[dict(heading="summary", text=body), dict(heading="limits", text="末尾")])

    entries = [entry(UID, "one/分析", "双臂" * 4500 + "互相协作"),
               entry(UID, "one/discussion", "补充讨论"),
               entry(OTHER, "two/note", "Mention of pi0.5")]
    return dict(schema_version=1, papers=papers), dict(schema_version=1, entries=entries)


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library(*dataset(), REV)

    def test_search_and_rank(self):
        for q in ("pi0.5", "π0.5", "$π_{0.5}$", "arXiv:2504.16054v1", "2504.16054",
                  "https://arxiv.org/pdf/2504.16054v1.pdf", "SIM to REAL", "nguyen 泛化", "协作"):
            with self.subTest(q=q):
                result = self.lib.search(q)["results"][0]
                self.assertEqual(result["id"], UID)
                self.assertEqual(result["url"], "https://arxiv.org/abs/2504.16054v2")
                self.assertIn(REV, result["analysis_url"])
        self.assertIn("协作", self.lib.search("协作")["results"][0]["snippet"])
        self.assertEqual(self.lib.search("missing")["results"], [])
        self.assertEqual(self.lib.search("pi0.5")["total"], 2)
        self.assertEqual(self.lib.search("10.1234/test.5")["results"][0]["id"], OTHER)

    def test_list_and_pagination(self):
        self.assertEqual((self.lib.paper_count, self.lib.entry_count), (2, 3))
        first = self.lib.search("", 1)
        self.assertEqual(first["results"][0]["id"], OTHER)
        self.assertEqual(first["next_offset"], 1)
        second = self.lib.search("", 1, first["next_offset"])
        self.assertEqual(second["results"][0]["id"], UID)
        self.assertIsNone(second["next_offset"])

    def test_provenance_and_stable_ids(self):
        a = self.lib.fetch(UID)
        entries = a["metadata"]["entries"]
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["source_version"], 1)
        self.assertEqual(a["metadata"]["paper_version"], "v2")
        self.assertIn("/" + REV + "/papers/one/%E5%88%86%E6%9E%90.md", entries[0]["url"])
        self.assertIn(entries[0]["entry_id"], a["text"])
        catalog, analysis = dataset()
        analysis["entries"].reverse()
        key = Library(catalog, analysis, "b"*40).search("补充讨论")["results"][0]["entry_id"]
        self.assertEqual(key, entries[1]["entry_id"])
        self.assertNotEqual(entries[0]["entry_id"], key)
        with self.assertRaises(ValueError):
            self.lib.read_analysis(OTHER, key)

    def test_read_all_chunks(self):
        key = self.lib.search("双臂")["results"][0]["entry_id"]
        a = self.lib.read_analysis(UID, key, max_chars=8000)
        self.assertEqual(a["next_offset"], 8000)
        self.assertIsNone(a["next_section"])
        b = self.lib.read_analysis(UID, key, offset=a["next_offset"])
        self.assertEqual(a["text"] + b["text"], "双臂" * 4500 + "互相协作")
        self.assertEqual(b["next_section"], 1)
        self.assertIsNone(b["next_offset"])
        c = self.lib.read_analysis(UID, key, section=b["next_section"])
        self.assertIsNone(c["next_section"])
        self.assertEqual(c["text"], "末尾")
        self.assertEqual(c["kind"], "feed-analysis")

    def test_bad_requests(self):
        key = self.lib.fetch(UID)["metadata"]["entries"][0]["entry_id"]
        for args in [(None,), ("a"*257,), ("a", 0), ("a", True), ("a", 11), ("", 3, -1)]:
            with self.assertRaises(ValueError):
                self.lib.search(*args)
        for args in [(-1,), (2,), (0, -1), (0, 9005), (0, 0, 8001), (0, 0, False)]:
            with self.assertRaises(ValueError):
                self.lib.read_analysis(UID, key, *args)
        for uid in [None, [], "../catalog.json", "https://example.com", "file:///etc/hosts"]:
            with self.assertRaises(ValueError):
                self.lib.fetch(uid)

    def test_reject_invalid_snapshots(self):
        c, a = dataset()
        for cat, analysis, revision in [
            (c, a, "main"), (dict(c, schema_version=True), a, REV),
            (c, dict(a, entries=[]), REV), (c, dict(a, schema_version=2), REV),
            (dict(c, papers=c["papers"] * 2), a, REV), (c, dict(a, entries=a["entries"] * 2), REV),
            (dict(c, papers=c["papers"][1:]), a, REV), (c, dict(a, entries=a["entries"][1:2]), REV),
        ]:
            with self.assertRaises(ValueError):
                Library(cat, analysis, revision)

    def test_malformed_entry_or_metadata(self):
        for patch in [dict(path=p) for p in ("../out", "/papers/x", "papers/../x", "papers/./x",
                                               "papers/%2e%2e/x", "papers/a\\b", "papers//x")] + [
            dict(paper_uid="arxiv:1234.1234"), dict(sha256="x"), dict(model=[]), dict(provider={}),
            dict(analyzed_at="yesterday"), dict(source_version=False), dict(kind="private"),
            dict(sections=[{}]), dict(sections=[]), dict(sections=[dict(heading="a", text=5)]),
        ]:
            c, a = dataset()
            a["entries"][0].update(patch)
            with self.assertRaises(ValueError):
                Library(c, a, REV)
        for patch in [dict(metadata_path="/tmp/papers"), dict(source_url="file:///etc/hosts"),
                      dict(pdf_path="../tmp"), dict(source_pdf="https://alice:pass@example.com/foo"),
                      dict(notes=["https://outside"]), dict(authors="wrong")]:
            c, a = dataset()
            c["papers"][0].update(patch)
            with self.assertRaises(ValueError):
                Library(c, a, REV)

    @unittest.skipUnless(os.environ.get("READPAPER_TEST_DIR"), "Set READPAPER_TEST_DIR for public archive")
    def test_real_index(self):
        root = Path(os.environ["READPAPER_TEST_DIR"])
        cat = json.loads((root / "catalog.json").read_text(encoding="utf8"))
        idx = json.loads((root / "analysis-index.json").read_text(encoding="utf8"))
        lib = Library(cat, idx, REV)
        self.assertEqual(lib.search("pi0.5")["results"][0]["id"], UID)
        self.assertEqual(lib.search("FoundationPose")["results"][0]["id"], "arxiv:2312.08344")
        self.assertEqual(lib.search("主动感知")["results"][0]["id"], "arxiv:2503.03726")
        entries = {e["path"]: e for e in idx["entries"]}
        seen = set()
        for p in cat["papers"]:
            uid = p["paper_uid"]
            out = lib.fetch(uid)
            for entry in out["metadata"]["entries"]:
                path = entry["url"].split(f"/{REV}/", 1)[1]
                seen.add(path)
                for sec in entry["sections"]:
                    text, offset = [], 0
                    while offset is not None:
                        page = lib.read_analysis(uid, entry["entry_id"], sec["section"], offset)
                        text.append(page["text"])
                        offset = page["next_offset"]
                    self.assertEqual("".join(text), entries[path]["sections"][sec["section"]]["text"])
        self.assertEqual(seen, set(entries))


if __name__ == "__main__":
    unittest.main()
