"""Exercise independent ChatGPT, Gemini and Claude connections on a synthetic ASGI service."""
import base64
import hashlib
from html import unescape
import json
import re
import unittest
from urllib.parse import parse_qs, urlsplit

from owner_oauth import ISSUER, ORIGIN, Owner, PATH, PREFIX, RESOURCE
from unittest.mock import patch
import test_records as fixtures

READ = "list_records"
SCOPE = "notes"

GEMINI = "https://oauth-redirect.googleusercontent.com/r/fixture-gemini-042"
CLAUDE = "https://claude.ai/api/mcp/auth_callback"
GOOGLE_PROJECT = "user_bound_custom-mcp-0123456789abcdef01234567"
GOOGLE_CALLBACKS = [
    f"https://oauth-redirect{environment}.googleusercontent.com/{kind}/{GOOGLE_PROJECT}"
    for kind in ("r", "a") for environment in ("-sandbox", "-test", "")
]


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class MultiClientHTTP(unittest.TestCase):
    setUp = fixtures.AuthTest.setUp

    def register(self, callback, method=None):
        # No scope; an untrusted name must not override the registered callback's platform.
        request = dict(client_name="untrusted-name", application_type="web", redirect_uris=[callback])
        if method is not None:
            request["token_endpoint_auth_method"] = method
        response = self.client.post(PREFIX + "/register", json=request)
        self.assertEqual(response.status_code, 201)
        client = response.json()
        self.assertEqual(client["token_endpoint_auth_method"], method or "client_secret_post")
        self.assertIn(SCOPE, client["scope"].split())
        self.assertIn("refresh_token", client["grant_types"])
        return client

    def exchange(self, client, path="/token", **body):
        headers = {}
        if client["token_endpoint_auth_method"] == "client_secret_basic":
            creds = client["client_id"] + ":" + client["client_secret"]
            headers["Authorization"] = "Basic " + base64.b64encode(creds.encode()).decode()
        else:
            body["client_id"] = client["client_id"]
            if client.get("client_secret"):
                body["client_secret"] = client["client_secret"]
        return self.client.post(PREFIX + path, headers=headers, data=body)

    def pairing(self, client, other=None):
        callback, = client["redirect_uris"]
        challenge_host = urlsplit(callback).netloc
        platform = "Claude" if callback == CLAUDE else "Gemini"
        verifier = "fixture-" + digest(client["client_id"])
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        # Some clients omit both scope and resource. The issued tokens must still be scoped.
        params = dict(client_id=client["client_id"], response_type="code", redirect_uri=callback,
                      state="state=1 + two", code_challenge_method="S256", code_challenge=challenge)
        if other:
            wrong = {**params, "redirect_uri": other["redirect_uris"][0]}
            self.assertEqual(self.client.get(PREFIX + "/authorize", params=wrong).status_code, 400)
        page = self.client.get(PREFIX + "/authorize", params=params, follow_redirects=True)
        self.assertEqual(page.status_code, 200)
        self.assertIn(platform, page.text)
        self.assertNotIn("untrusted-name", page.text)
        policy = page.headers["content-security-policy"].split("form-action ", 1)[1].split(";")[0]
        self.assertEqual(set(policy.split()), {"'self'", "https://" + challenge_host})
        self.assertIn("no-store", page.headers["cache-control"])
        pair = re.search(r"<strong>([0-9A-F]{12})</strong>", page.text)[1]
        csrf = re.search(r'name="csrf" value="([a-f0-9]{64})"', page.text)[1]

        def finish():
            return self.client.post(PREFIX + "/pair", headers={"Origin": ORIGIN}, data={"csrf": csrf})

        self.assertEqual(finish().status_code, 403)
        return pair, finish, verifier, params

    def connect(self, client, *, other=None, **approval):
        pair, finish, verifier, params = self.pairing(client, other)
        callback = params["redirect_uri"]
        Owner(self.base).approve(pair, **approval)
        redirect = finish()
        self.assertEqual(finish().status_code, 403)
        if callback == CLAUDE:
            self.assertEqual(redirect.status_code, 303)
            target = urlsplit(redirect.headers["location"])
        else:
            self.assertEqual(redirect.status_code, 200)
            self.assertEqual(redirect.headers["referrer-policy"], "no-referrer")
            self.assertIn("no-store", redirect.headers["cache-control"])
            url = re.search(r'content="0;url=([^"]+)"', redirect.text)[1]
            self.assertIn(f'href="{url}"', redirect.text)
            target = urlsplit(unescape(url))
        self.assertEqual(target._replace(query="").geturl(), callback)
        args = parse_qs(target.query)
        self.assertEqual(args["iss"], [ISSUER])
        self.assertEqual(args["state"], [params["state"]])
        grant = dict(grant_type="authorization_code", code=args["code"][0], redirect_uri=callback,
                     code_verifier=verifier)
        if other:
            self.assertEqual(self.exchange(other, **grant).status_code, 400)
        mismatch = {**grant, "code_verifier": "z" * 64}
        self.assertEqual(self.exchange(client, **mismatch).status_code, 400)
        reply = self.exchange(client, **grant)
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(self.exchange(client, **grant).status_code, 400)
        self.assertIn(SCOPE, reply.json()["scope"].split())
        return reply.json()

    def refresh(self, client, tokens):
        return self.exchange(client, grant_type="refresh_token", refresh_token=tokens["refresh_token"])

    def call(self, tokens, name=READ, arguments=None, origin=None, **params):
        headers = {"MCP-Protocol-Version": "2025-06-18", "Accept": "application/json, text/event-stream",
                   "Authorization": "Bearer " + tokens["access_token"]}
        if origin:
            headers["Origin"] = origin
        body = dict(id=1, jsonrpc="2.0", method="tools/call", params=dict(name=name, arguments=arguments or {}, **params))
        return self.client.post(PATH, headers=headers, json=body)

    def read(self, tokens, origin=None):
        result = self.call(tokens, origin=origin)
        self.assertEqual(result.status_code, 200)
        self.assertFalse(result.json()["result"]["isError"])
        return result.json()["result"]["structuredContent"]

    def legacy_chatgpt(self):
        # The old service stored the client and grants without any platform or permission columns.
        client = dict(client_id="legacy-mcp", client_secret="legacy-secret",
                      token_endpoint_auth_method="client_secret_post", scope=SCOPE + " offline_access",
                      grant_types=["authorization_code", "refresh_token"], response_types=["code"],
                      redirect_uris=["https://chatgpt.com/connector_platform_oauth_redirect"])
        rows = {"client": client["client_id"], "access": "old-access", "refresh": "old-refresh"}
        data = dict(subject="owner", resource=RESOURCE, scopes=client["scope"].split())
        with Owner(self.base).db() as db:
            for kind, value in rows.items():
                db.execute("INSERT INTO grants(kind,tag,client,details,expiry) VALUES(?,?,?,?,unixepoch()+3600)",
                           (kind, digest(value), client["client_id"], json.dumps(client if kind == "client" else data)))
        return client, dict(access_token=rows["access"], refresh_token=rows["refresh"])

    def test_google_six_callbacks_only_authorize_production(self):
        response = self.client.post(PREFIX + "/register", json={
            "redirect_uris": GOOGLE_CALLBACKS, "token_endpoint_auth_method": "client_secret_post",
            "grant_types": ["authorization_code", "refresh_token"],
        })
        self.assertEqual(response.status_code, 201)
        client = response.json()
        self.assertCountEqual(client["redirect_uris"], GOOGLE_CALLBACKS)
        for callback in GOOGLE_CALLBACKS:
            with self.subTest(callback=callback):
                if urlsplit(callback).hostname == "oauth-redirect.googleusercontent.com":
                    # Select the callback for this request only. The server retains all six.
                    tokens = self.connect({**client, "redirect_uris": [callback]})
                    self.read(tokens, "https://gemini.google.com")
                else:
                    params = dict(client_id=client["client_id"], response_type="code", redirect_uri=callback,
                                  state="fixture", code_challenge_method="S256", code_challenge="a" * 43)
                    denied = self.client.get(PREFIX + "/authorize", params=params, follow_redirects=False)
                    self.assertEqual(denied.status_code, 400)
                    self.assertNotIn("location", denied.headers)
        entry, = Owner(self.base).clients()
        self.assertEqual((entry["platform"], entry["permission"]), ("Gemini", "read"))
        self.assertNotIn(GOOGLE_PROJECT, str(entry))

    def test_google_rejects_incomplete_or_mixed_registrations(self):
        urls = GOOGLE_CALLBACKS
        for invalid in (
            urls[:-1], [urls[2], urls[5]], urls[:-1] + [urls[2]],
            urls[:-1] + [urls[-1][:-1] + "8"],
            urls[:-1] + [urls[-1].replace(".com/", ".com.invalid/")],
            urls[:-1] + [CLAUDE],
        ):
            with self.subTest(redirect_uris=invalid):
                response = self.client.post(PREFIX + "/register", json={"redirect_uris": invalid})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], "invalid_redirect_uri")

    def test_overlapping_consent_pages_cannot_approve_each_other(self):
        first, finish_first, _, _ = self.pairing(self.register(GEMINI))
        second, finish_second, _, _ = self.pairing(self.register(CLAUDE))
        owner = Owner(self.base)
        owner.approve(first)
        # The second tab has replaced the browser's cookie. Neither a stale form nor
        # the second tab's unapproved request may consume the first tab's approval.
        self.assertEqual(finish_first().status_code, 403)
        self.assertEqual(finish_second().status_code, 403)
        owner.approve(second)
        self.assertEqual(finish_first().status_code, 403)
        result = finish_second()
        self.assertEqual(result.status_code, 303)
        self.assertEqual(result.headers["location"].split("?", 1)[0], CLAUDE)

    def test_existing_chatgpt_and_independent_clients(self):
        old, prior = self.legacy_chatgpt()
        self.read(prior, "https://chatgpt.com")
        gemini = self.register(GEMINI)
        claude = self.register(CLAUDE, "none")
        google = self.connect(gemini, other=claude)
        anthropic = self.connect(claude, other=gemini)
        self.read(google, "https://gemini.google.com")
        self.read(anthropic, "https://claude.ai")
        with self.assertLogs("mcp.server.transport_security", level="WARNING"):
            self.assertEqual(self.call(google, origin="https://example.invalid").status_code, 403)
        self.assertEqual(self.refresh(claude, google).status_code, 400)
        for token in ("access_token", "refresh_token"):
            response = self.exchange(claude, "/revoke", token=google[token])
            self.assertEqual(response.status_code, 200)
        self.read(google)
        owner = Owner(self.base)
        clients = owner.clients()
        refs = {row["ref"] for row in clients}
        self.assertEqual(refs, {digest(c["client_id"])[:16] for c in (old, gemini, claude)})
        for secret in (old["client_secret"], gemini["client_secret"], GEMINI,
                       google["access_token"], google["refresh_token"], claude["client_id"]):
            self.assertNotIn(secret, str(clients))
        owner.disconnect(digest(gemini["client_id"])[:16])
        self.assertEqual(self.call(google).status_code, 401)
        self.assertIn(self.refresh(gemini, google).status_code, (400, 401))
        self.read(anthropic)
        self.read(prior)
        renewed = self.refresh(old, prior)
        self.assertEqual(renewed.status_code, 200)
        self.read(renewed.json())
        self.assertEqual(self.refresh(old, prior).status_code, 400)
        self.assertEqual(self.exchange(claude, "/revoke", token=anthropic["refresh_token"]).status_code, 200)
        self.assertEqual(self.call(anthropic).status_code, 401)
        self.read(renewed.json())

    def test_read_only_repair_invalidates_the_previous_publish_grant(self):
        _, chatgpt = self.legacy_chatgpt()
        client = self.register(CLAUDE)
        writer = self.connect(client, allow_publish=True)
        self.assertFalse(self.call(writer, "prepare_record", fixtures.PREVIEW).json()["result"]["isError"])
        reader = self.connect(client)
        self.assertEqual(self.call(writer).status_code, 401)
        self.assertEqual(self.refresh(client, writer).status_code, 400)
        self.read(reader)
        self.assertTrue(self.call(reader, "prepare_record", fixtures.PREVIEW).json()["result"]["isError"])
        self.assertFalse(self.call(chatgpt, "prepare_record", fixtures.PREVIEW).json()["result"]["isError"])
        refs = {row["ref"]: row["permission"] for row in Owner(self.base).clients()}
        self.assertEqual(refs[digest(client["client_id"])[:16]], "read")
        self.assertFalse(list((self.base / "outbox").iterdir()))

    def test_publish_permission_is_explicit_and_survives_rotation(self):
        old, prior = self.legacy_chatgpt()
        refreshed = self.refresh(old, prior)
        self.assertEqual(refreshed.status_code, 200)
        chatgpt = refreshed.json()
        plan = self.call(chatgpt, "prepare_record", fixtures.PREVIEW).json()["result"]
        self.assertFalse(plan["isError"])
        args = {"plan_id": plan["structuredContent"]["plan_id"]}
        readers = []
        for uri in (CLAUDE, GEMINI.replace("/r/", "/a/")):
            with self.subTest(uri=uri):
                reader = self.register(uri, "client_secret_basic")
                tokens = self.connect(reader)
                self.read(tokens)
                reply = self.refresh(reader, tokens)
                self.assertEqual(reply.status_code, 200)
                fresh = reply.json()
                self.read(fresh)
                self.assertEqual(self.refresh(reader, tokens).status_code, 400)
                denied = {
                    "prepare_record": fixtures.PREVIEW,
                    "publish_record": args,
                    "retry_publication": dict(note_id="f" * 32, revision=1),
                }
                for name, arguments in denied.items():
                    forged = {"subject": "owner", "scope": "notes", "allow_publish": True}
                    response = self.call(fresh, name, arguments, _meta=forged)
                    self.assertEqual(response.status_code, 200)
                    result = response.json()["result"]
                    self.assertTrue(result["isError"])
                    self.assertNotIn("structuredContent", result)
                self.assertFalse(list((self.base / "outbox").iterdir()))
                writer = self.register(uri, "none")
                allowed = self.connect(writer, allow_publish=True)
                reply = self.refresh(writer, allowed)
                self.assertEqual(reply.status_code, 200)
                plan = self.call(reply.json(), "prepare_record", fixtures.PREVIEW).json()["result"]
                self.assertEqual(plan["structuredContent"]["status"], "preview")
                # A second, explicitly writable connection of the same provider must not grant
                # anything to the first one, even after its own next token rotation.
                original = self.refresh(reader, fresh)
                self.assertEqual(original.status_code, 200)
                readers.append(original.json())
                self.assertTrue(self.call(original.json(), "publish_record", args).json()["result"]["isError"])
                self.assertFalse(list((self.base / "outbox").iterdir()))
        with patch("notes_tools.WAIT", 0):
            published = self.call(chatgpt, "publish_record", args).json()["result"]["structuredContent"]
        self.assertEqual(len(list((self.base / "outbox").iterdir())), 1)
        for tokens in readers:
            for name in ("get_record", "record_history", "publication_status"):
                obj = self.call(tokens, name, {"note_id": published["note_id"]}).json()["result"]
                self.assertFalse(obj["isError"])
