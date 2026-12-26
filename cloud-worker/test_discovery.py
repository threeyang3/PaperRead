"""Offline tests of public metadata imports. No real catalog or external endpoints."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

import discovery


def atom(*records):
    entries = "".join(
        f"""<entry>
          <id>http://arxiv.org/abs/{identifier}</id><title>{title}</title>
          <category term="cs.RO"/><published>2026-01-01T20:00:00Z</published>
          <summary>Opaque text that must not be sent to the client.</summary>
        </entry>"""
        for identifier, title in records
    )
    return f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode()


READ = "arxiv:2504.16054"
VERSION = atom(("2504.16054v3", "Earlier work"))
LATEST = atom(("2601.01234v1", "Tactile sensing for manipulation"))
RSS = b"""<rss version="2.0"><channel>
<item><title>Robot learning</title><link>https://arxiv.org/abs/2601.01234</link>
<description>arXiv:2601.01234v2 Announce Type: replace</description>
<pubDate>Fri, 02 Jan 2026 00:00:00 GMT</pubDate></item>
<item><title>Tactile sensing</title><link>https://arxiv.org/abs/2601.12345</link>
<pubDate>Fri, 02 Jan 2026 00:00:00 GMT</pubDate></item></channel></rss>"""


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.repo / "discovery.json"
        self.catalog = self.repo / "catalog.json"
        self.catalog.write_text(
            json.dumps(
                {
                    "papers": [
                        {
                            "paper_uid": READ,
                            "arxiv_version": "v1",
                            "title": "local-only",
                            "source_url": "https://private.invalid",
                            "notes": ["not for transfer"],
                        },
                        {"paper_uid": "doi:10.1000/irrelevant"},
                    ]
                }
            )
        )
        self.fetch = self.enterContext(patch.object(discovery.Feeds, "get"))

    def refresh(self, *responses):
        self.fetch.side_effect = responses
        return discovery.refresh(self.repo, self.output)

    def test_relevance_and_versions(self):
        report = self.refresh(
            VERSION,
            atom(
                ("2504.16054v1", "Robot learning"),
                ("2601.01234v1", "VLA"),
                ("2601.01234v2", "VLA for manipulation"),
                ("2601.01235v1", "Another domain"),
                ("2601.01236v1", "World models"),
            ),
        )
        self.assertEqual(report["status"], "ok")
        self.assertEqual(
            self.fetch.call_args_list[0].kwargs, {"id_list": "2504.16054", "max_results": 1}
        )
        self.assertNotIn("local-only", str(self.fetch.call_args_list))
        self.assertEqual((report["checked"], report["total"], report["updates_total"]), (1, 1, 1))
        self.assertEqual(
            report["updates"][0],
            {
                "paper_uid": READ,
                "archived_version": 1,
                "version": 3,
                "title": "Earlier work",
                "url": "https://arxiv.org/abs/2504.16054v3",
            },
        )
        self.assertEqual(len(report["candidates"]), 2)
        best = report["candidates"][0]
        self.assertEqual(best["version"], 2)
        self.assertEqual(best["published"], "2026-01-02")
        self.assertEqual(best["topics"], ["manipulation", "vision-language-action"])
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o640)
        text = self.output.read_text()
        self.assertEqual(json.loads(text), report)
        for private in ("Opaque", "local-only", "private.invalid", "not for transfer", "/pdf/"):
            self.assertNotIn(private, text)

    def test_failures_and_fallback(self):
        prior = self.refresh(VERSION, LATEST)
        backup = self.output.read_bytes()
        with self.assertRaises(ValueError):
            self.refresh(TimeoutError(), OSError())
        self.assertEqual(self.output.read_bytes(), backup)
        cached = self.refresh(VERSION, TimeoutError(), OSError())
        self.assertEqual(cached["candidates"], prior["candidates"])
        self.assertEqual(cached["discovered_at"], prior["discovered_at"])
        self.assertEqual(cached["source"], "cached")
        fallback = self.refresh(TimeoutError(), RSS)
        self.assertEqual(self.fetch.call_args.kwargs, {"rss": True})
        self.assertEqual(
            (fallback["source"], fallback["status"], fallback["checked"]), ("rss", "partial", 0)
        )
        self.assertEqual(fallback["updates"], prior["updates"])
        self.assertEqual([e["version"] for e in fallback["candidates"]], [2, None])
        self.catalog.write_text(
            json.dumps({"papers": [{"paper_uid": READ, "arxiv_version": "v3"}]})
        )
        self.assertFalse(self.refresh(VERSION, LATEST)["updates"])

    def test_identity_and_size_guards(self):
        for raw in (
            b"<!DOCTYPE foo><foo/>",
            b"x" * (discovery.FEED_LIMIT + 1),
            atom(("2601.00001", "Unversioned")),
            atom(("2601.00001v1", "VLA")).replace(b"arxiv.org", b"arxiv.org.attacker.invalid"),
        ):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                discovery.entries(raw)
        foreign = self.refresh(LATEST, LATEST)
        self.assertEqual((foreign["checked"], foreign["status"]), (0, "partial"))
        self.assertFalse(foreign["updates"])
        self.catalog.write_text(
            json.dumps({"papers": [{"paper_uid": "arxiv:../x", "arxiv_version": "v3"}]})
        )
        self.fetch.reset_mock()
        with self.assertRaises(ValueError):
            self.refresh(VERSION)
        self.fetch.assert_not_called()

    def test_hard_limits(self):
        entries = [(f"2601.{i:05d}v2", "Humanoids " + "测" * 200) for i in range(100)]
        self.catalog.write_text(
            json.dumps(
                {
                    "papers": [
                        {"paper_uid": "arxiv:" + identity[:-2], "arxiv_version": "v1"}
                        for identity, _ in entries
                    ]
                }
            )
        )
        more = [(identifier.replace("2601.", "2602."), title) for identifier, title in entries]
        report = self.refresh(atom(*entries[:50]), atom(*entries[50:]), atom(*more))
        self.assertEqual((report["checked"], report["updates_total"]), (100, 100))
        self.assertEqual(len(report["updates"]), 75)
        self.assertEqual(len(report["candidates"]), 20)
        self.assertLessEqual(self.output.stat().st_size, discovery.REPORT_LIMIT)


class TransportTests(unittest.TestCase):
    def test_approved_hosts_cooldown_and_no_redirect(self):
        connection = self.enterContext(patch.object(discovery.http.client, "HTTPSConnection"))
        wait = self.enterContext(patch.object(discovery.time, "sleep"))
        self.enterContext(patch.object(discovery.time, "monotonic", return_value=100))
        reply = MagicMock()
        reply.__enter__.return_value = Mock(status=302)
        connection.return_value.getresponse.return_value = reply
        client = discovery.Feeds()
        with self.assertRaises(ValueError):
            client.get(id_list="2601.01234")
        self.assertEqual(connection.call_args.args[0], "export.arxiv.org")
        reply.__enter__.return_value = Mock(status=200)
        client.get(rss=True)
        wait.assert_called_once_with(3.5)
        self.assertEqual(connection.call_args.args[0], "rss.arxiv.org")
        self.assertEqual(connection.call_count, 2)
        reply.__enter__.return_value.read.assert_called_once_with(discovery.FEED_LIMIT + 1)


if __name__ == "__main__":
    unittest.main()
