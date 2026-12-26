"""Gemini OAuth through the actual publisher, with a temporary file-only Git remote."""

from functools import partial
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


if __name__ == "__main__" and os.environ.get("PAPERFLOW_GEMINI") == "1":
    import records
    import test_multiclient_http as flow
    import test_records
    import test_roundtrip

    class GeminiRoundtrip(test_roundtrip.Roundtrip):
        def test_publication(self):
            self.assertTrue(records.GEMINI_ONLY)
            auth = Path(self.enterContext(tempfile.TemporaryDirectory()))
            google = flow.MultiClientHTTP()
            google.base = auth

            def login(harness):
                # Same production callback from Google's six-URL registration as test_gemini.
                google.client = harness.client
                response = google.client.post(
                    flow.PREFIX + "/register", json={"redirect_uris": flow.GOOGLE_CALLBACKS}
                )
                self.assertEqual(response.status_code, 201)
                client = {**response.json(), "redirect_uris": [flow.GOOGLE_CALLBACKS[2]]}
                tokens = google.connect(client, allow_publish=True)
                refreshed = google.refresh(client, tokens)
                self.assertEqual(refreshed.status_code, 200)
                self.writer = refreshed.json()
                rpc = harness.rpc
                tools = {item["name"] for item in rpc(self.writer).json()["result"]["tools"]}
                self.assertTrue({"preview_new_record", "preview_record_edit", "preview_record_restore"} <= tools)

                def gemini_rpc(token, method="tools/list", **params):
                    # Translate the shared round trip's preview requests on the client side.
                    if method == "tools/call" and params["name"] == "prepare_record":
                        args = dict(params["arguments"])
                        mode = args.pop("mode", "create")
                        if mode == "create":
                            name = "preview_new_record"
                        elif mode == "restore":
                            name = "preview_record_restore"
                        else:
                            self.assertIn(mode, ("append", "replace"))
                            name = "preview_record_edit"
                            args["mode"] = mode
                        params.update(name=name, arguments=args)
                    return rpc(token, method, **params)

                harness.rpc = gemini_rpc
                return client, self.writer

            # Keep the original round trip's isolated queue, Git protocol guard, real
            # index rebuild, replay checks, and receipt/commit verification intact.
            with (
                patch.object(test_records, "build_app", partial(records.build_app, auth_root=auth)),
                patch.object(test_records.AuthTest, "flow", login),
            ):
                super().test_publication()

            rows = google.read(self.writer, "https://gemini.google.com")["items"]
            self.assertEqual({r["kind"]: r["revision"] for r in rows}, {"discussion": 4, "analysis": 1})
            self.assertTrue(all(r["publication"]["status"] == "published" for r in rows))
            discussion = next(r for r in rows if r["kind"] == "discussion")
            stale = google.call(self.writer, "preview_record_edit", {
                "mode": "append", "note_id": discussion["note_id"], "expected_revision": 1,
                "text": "Stale change must never reach the queue.",
            }).json()["result"]
            self.assertTrue(stale["isError"])
            self.assertIn("Revision conflict", stale["structuredContent"]["error"])
            self.assertFalse(list((auth / "plans").glob("*.json")))
            self.assertEqual(google.read(self.writer)["items"], rows)

else:
    @unittest.skipUnless(os.getenv("READPAPER_TEST_DIR"), "Set READPAPER_TEST_DIR for public archive")
    class IsolatedGeminiRoundtrip(unittest.TestCase):
        def test_gemini_local_git(self):
            # The service profile is selected at import time. Do not inherit credentials.
            script = Path(__file__).resolve()
            env = {
                "PAPERFLOW_GEMINI": "1",
                "PYTHONPATH": str(script.parents[1] / "src"),
                "READPAPER_TEST_DIR": str(Path(os.environ["READPAPER_TEST_DIR"]).resolve()),
                "PATH": "/usr/bin:/bin",
                "GIT_ALLOW_PROTOCOL": "file",
                "GIT_SSH_COMMAND": "/usr/bin/false",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1",
            }
            result = subprocess.run(
                [sys.executable, "-B", str(script), "-q"], env=env,
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
