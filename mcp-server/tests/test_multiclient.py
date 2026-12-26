"""Grant-store compatibility and production redirect policy. No network requests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.auth.provider import AuthorizationParams, AuthorizeError, RegistrationError, TokenError
from mcp.shared.auth import OAuthClientInformationFull

from owner_oauth import Owner, RESOURCE, SCOPE, now


CHATGPT = "https://chatgpt.com/connector_platform_oauth_redirect"
CLAUDE = "https://claude.ai/api/mcp/auth_callback"
GEMINI = "https://oauth-redirect.googleusercontent.com/r/user_bound_custom-mcp-123456789-fixture_com"


class GrantCompatibility(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.store = Owner(self.path)

    @staticmethod
    def client(key, *uris):
        return OAuthClientInformationFull(
            client_id=key, client_secret="synthetic-secret-" + key,
            token_endpoint_auth_method="client_secret_post", scope=SCOPE,
            client_name="ignored", redirect_uris=list(uris),
        )

    @staticmethod
    def params(uri):
        return AuthorizationParams(
            state="fixture", code_challenge="Z" * 43, redirect_uri=uri,
            redirect_uri_provided_explicitly=True, scopes=[SCOPE], resource=RESOURCE,
        )

    async def test_only_supported_production_redirects(self):
        for uris in (
            [CHATGPT, CLAUDE], [GEMINI, GEMINI], [GEMINI + "?project=foo"],
            [GEMINI + "#anchor"], [GEMINI + "/extra"], [GEMINI + "%2fgo"],
            [GEMINI.replace("/r/", "/x/")], [GEMINI.replace("redirect.", "redirect-test.")],
            [GEMINI.replace("redirect.", "redirect-sandbox.")],
            [GEMINI.replace("com/", "com.example.org/")], [GEMINI.replace("com/", "com:80/")],
            [CLAUDE.replace("https:", "http:")], [CLAUDE.replace("claude.ai", "x.claude.ai")],
            [CLAUDE.replace("claude.ai", "name@claude.ai")], [CLAUDE + "/"], [CLAUDE + "?x=y"],
            ["https://example.invalid/"], ["https://claude.ai/"], ["https://gemini.google.com/"],
        ):
            with self.subTest(uris=uris), self.assertRaises(RegistrationError) as exc:
                await self.store.register_client(self.client("denied", *uris))
            self.assertEqual(exc.exception.error, "invalid_redirect_uri")
        app = self.client("test", GEMINI)
        await self.store.register_client(app)
        with self.assertRaises(AuthorizeError):
            await self.store.authorize(app, self.params(GEMINI.replace("/r/", "/a/")))
        self.assertEqual(self.store.clients(), [])

    async def test_unchanged_legacy_chatgpt_grants_and_inflight_code(self):
        app = self.client("legacy", CHATGPT)
        code = self.params(CHATGPT).model_dump(mode="json", exclude={"state"})
        # Before the upgrade, codes carried no subject, but issued tokens did.
        token = dict(resource=RESOURCE, subject="owner", scopes=[SCOPE])
        with self.store.db() as db:
            for kind, key, details in [
                ("client", "legacy", app.model_dump(mode="json")),
                ("code", "before-code", code),
                ("access", "before-access", token),
                ("refresh", "before-refresh", token),
            ]:
                self.store.insert(db, kind, key, app.client_id, details, 600)
            snapshot = db.execute("SELECT * FROM grants ORDER BY kind").fetchall()
        current = Owner(self.path)
        self.assertEqual((await current.load_access_token("before-access")).subject, "owner")
        loaded = await current.get_client(app.client_id)
        self.assertEqual(loaded, app)
        self.assertEqual(current.clients()[0]["platform"], "ChatGPT")
        with current.db() as db:
            self.assertEqual(snapshot, db.execute("SELECT * FROM grants ORDER BY kind").fetchall())
        previous = await current.load_refresh_token(loaded, "before-refresh")
        refreshed = await current.exchange_refresh_token(loaded, previous, [SCOPE])
        self.assertEqual((await current.load_access_token(refreshed.access_token)).subject, "owner")
        pending = await current.load_authorization_code(loaded, "before-code")
        issued = await current.exchange_authorization_code(loaded, pending)
        self.assertEqual((await current.load_access_token(issued.access_token)).subject, "owner")
        self.assertEqual((await current.load_access_token("before-access")).subject, "owner")

    async def test_two_registrations_same_callback_have_distinct_revocable_handles(self):
        for key in ("first-client", "second-client"):
            app = self.client(key, GEMINI)
            await self.store.register_client(app)
            await self.store.authorize(app, self.params(GEMINI))
            with self.store.db() as db:
                pairing = db.execute(
                    "SELECT pairing FROM grants WHERE client=? AND kind='pair'", (key,)
                ).fetchone()["pairing"]
            self.store.approve(pairing)
        labels = self.store.clients()
        self.assertEqual(len(labels), 2)
        self.assertNotEqual(labels[0]["ref"], labels[1]["ref"])
        self.assertEqual(labels[0]["callback_ref"], labels[1]["callback_ref"])
        self.assertEqual({row["permission"] for row in labels}, {"read"})
        for value in ("synthetic-secret", "client_name", "ignored", "second-client", "123456789", pairing):
            self.assertNotIn(value, json.dumps(labels))
        for invalid in ("", "f" * 16, labels[0]["ref"][:-1], GEMINI):
            with self.assertRaises(ValueError):
                self.store.disconnect(invalid)
        with patch("oauth_clients.reference", return_value=labels[0]["ref"]):
            with self.assertRaises(ValueError):
                self.store.disconnect(labels[0]["ref"])
        self.assertEqual(self.store.clients(), labels)
        self.store.disconnect(labels[0]["ref"])
        self.assertEqual(self.store.clients(), labels[1:])
        with self.assertRaises(ValueError):
            self.store.disconnect(labels[0]["ref"])
        with patch("owner_oauth.now", return_value=now()+601):
            self.assertEqual(self.store.clients(), [])
        self.store.disconnect()
        self.assertEqual(self.store.clients(), [])

    async def test_publish_subject_requires_server_decision(self):
        app = self.client("test", CLAUDE)
        await self.store.register_client(app)
        data = dict(resource=RESOURCE, scopes=[SCOPE])
        with self.store.db() as db:
            self.store.insert(db, "refresh", "missing-role", app.client_id, data, 60)
            self.store.insert(db, "refresh", "reader", app.client_id, dict(data, subject="owner_read"), 60)
        with self.assertRaises(TokenError):
            refresh = await self.store.load_refresh_token(app, "missing-role")
            await self.store.exchange_refresh_token(app, refresh, [SCOPE])
        # The server must use its own grant, even if a caller mutates the object returned by the SDK.
        refresh = await self.store.load_refresh_token(app, "reader")
        refresh.subject = "owner"
        token = await self.store.exchange_refresh_token(app, refresh, [SCOPE])
        self.assertEqual((await self.store.load_access_token(token.access_token)).subject, "owner_read")
