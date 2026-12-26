"""Offline OAuth and public/owner isolation on the same MCP URL, with synthetic data only."""

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from starlette.testclient import TestClient

from owner_oauth import ORIGIN, Owner, PATH, PREFIX, RESOURCE, ISSUER
from records import build_app
from test_library import dataset, REV, UID

CALLBACK = "https://chatgpt.com/connector/oauth/test-1"
PUBLIC = {"library_status", "search", "fetch", "search_papers", "read_analysis"}
OWNER = {
    "list_records", "get_record", "publication_status", "record_history",
    "prepare_record", "publish_record", "retry_publication",
}
PREVIEW = dict(paper_uid=UID, kind="analysis", title="Unpublished fixture", text="private fixture")


class AuthTest(unittest.TestCase):
    def setUp(self):
        for name in ("httpx", "httpx2"):
            logger = logging.getLogger(name)
            self.addCleanup(logger.setLevel, logger.level)
            logger.setLevel(logging.WARNING)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = base = Path(tmp.name)
        for folder in ("outbox", "receipts"):
            (base / folder).mkdir()
        catalog, analysis = dataset()
        snapshot = base / "snapshot.json"
        snapshot.write_text(
            json.dumps(
                dict(revision=REV, catalog=catalog, analysis=analysis, fetched_at="2026-12-25T00:00:00+00:00")
            )
        )
        self.client = self.enterContext(
            TestClient(build_app(base, base / "receipts", snapshot), base_url=ORIGIN, follow_redirects=False)
        )

    def register(self, callback=CALLBACK, method="client_secret_post"):
        return self.client.post(
            PREFIX + "/register",
            json=dict(
                redirect_uris=[callback],
                token_endpoint_auth_method=method,
                grant_types=["authorization_code", "refresh_token"],
                response_types=["code"],
            ),
        )

    def test_metadata(self):
        r = self.rpc({"access_token": "invalid"})
        self.assertEqual(r.status_code, 401)
        self.assertIn("oauth-protected-resource" + PATH, r.headers["www-authenticate"])
        resource = self.client.get("/.well-known/oauth-protected-resource" + PATH).json()
        self.assertEqual(resource["authorization_servers"], [ISSUER])
        self.assertEqual(resource["resource"], RESOURCE)
        server = self.client.get("/.well-known/oauth-authorization-server" + PREFIX).json()
        self.assertEqual(server["issuer"], ISSUER)
        self.assertEqual(server["token_endpoint"], ISSUER + "/token")
        self.assertEqual(server["registration_endpoint"], ISSUER + "/register")
        self.assertEqual(self.register("https://example.org/").status_code, 400)

    def test_limits(self):
        self.assertEqual(self.client.post(PREFIX + "/register", content=b"x" * 32769).status_code, 413)
        self.assertEqual(
            self.client.post(PREFIX + "/register", headers={"Host": "invalid.example"}).status_code, 400
        )
        with Owner(self.base).db() as db:
            db.executemany(
                "INSERT INTO grants(kind,tag,client,details,expiry) VALUES ('client',?,?,?,unixepoch()+90)",
                [(str(i), str(i), "{}") for i in range(128)],
            )
        self.assertEqual(self.register().status_code, 400)

    def flow(self, method="client_secret_post"):
        c = self.client
        reg = self.register(method=method)
        self.assertEqual(reg.status_code, 201)
        info = reg.json()
        creds = {"client_id": info["client_id"]}
        if method == "client_secret_post":
            creds["client_secret"] = info["client_secret"]
        if method == "client_secret_basic":
            auth = base64.b64encode((creds.pop("client_id") + ":" + info["client_secret"]).encode()).decode()
            self.client.headers["Authorization"] = "Basic " + auth
        verifier = "x" * 50
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params = dict(
            client_id=info["client_id"],
            redirect_uri=CALLBACK,
            resource=RESOURCE,
            code_challenge=challenge,
            state="test",
            code_challenge_method="S256",
            response_type="code",
            scope="notes offline_access",
        )
        r = c.get(PREFIX + "/authorize", params=params, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        pair = re.search(r"<strong>([0-9A-F]{12})</strong>", r.text)
        self.assertIsNotNone(pair)
        csrf = {"csrf": re.search(r'name="csrf" value="([a-f0-9]{64})"', r.text)[1]}
        self.assertEqual(c.post(PREFIX + "/pair", data=csrf, headers={"Origin": ORIGIN}).status_code, 403)
        Owner(self.base).approve(pair[1])
        self.assertEqual(c.post(PREFIX + "/pair", data=csrf).status_code, 403)
        self.assertEqual(
            c.post(PREFIX + "/pair", data={"csrf": "invalid"}, headers={"Origin": ORIGIN}).status_code, 403
        )
        r = c.post(PREFIX + "/pair", data=csrf, headers={"Origin": ORIGIN})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(c.post(PREFIX + "/pair", data=csrf, headers={"Origin": ORIGIN}).status_code, 403)
        data = parse_qs(urlsplit(r.headers["location"]).query)
        self.assertEqual(data["state"], ["test"])
        body = dict(
            **creds,
            grant_type="authorization_code",
            code=data["code"][0],
            redirect_uri=CALLBACK,
            code_verifier=verifier,
            resource=RESOURCE,
        )
        self.assertEqual(c.post(PREFIX + "/token", data={**body, "resource": ORIGIN}).status_code, 400)
        self.assertEqual(c.post(PREFIX + "/token", data={**body, "code_verifier": "z" * 50}).status_code, 400)
        result = c.post(PREFIX + "/token", data=body)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(c.post(PREFIX + "/token", data=body).status_code, 400)
        return creds, result.json()

    def rpc(self, token=None, method="tools/list", **params):
        headers = {"MCP-Protocol-Version": "2025-06-18", "Accept": "application/json, text/event-stream"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token["access_token"]
        response = self.client.post(
            PATH,
            json=dict(id=1, jsonrpc="2.0", method=method, params=params),
            headers=headers,
        )
        self.assertIn("no-store", response.headers["cache-control"])
        return response

    def check_tools(self, response):
        self.assertEqual(response.status_code, 200)
        tools = response.json()["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, PUBLIC | OWNER)
        for tool in tools:
            expected = [dict(type="oauth2", scopes=["notes"])]
            if tool["name"] in PUBLIC:
                expected.insert(0, dict(type="noauth"))
            self.assertEqual(tool["_meta"]["securitySchemes"], expected)

    def check_challenge(self, response):
        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(
            result["_meta"]["mcp/www_authenticate"],
            [f'Bearer resource_metadata="{ORIGIN}/.well-known/oauth-protected-resource{PATH}", scope="notes"'],
        )
        self.assertNotIn("structuredContent", result)
        self.assertNotIn("private fixture", response.text)
        self.assertNotIn("Unpublished fixture", response.text)

    def test_public_index(self):
        self.check_tools(self.rpc())
        def read(name, **args):
            result = self.rpc(None, "tools/call", name=name, arguments=args).json()["result"]
            self.assertFalse(result["isError"])
            return result["structuredContent"]
        self.assertEqual(read("library_status")["revision"], REV)
        self.assertEqual(read("search", query="pi0.5")["results"][0]["id"], UID)
        self.assertEqual(read("search_papers")["total"], 2)
        entry = read("fetch", id=UID)["metadata"]["entries"][0]["entry_id"]
        self.assertIn("双臂", read("read_analysis", paper_uid=UID, entry_id=entry)["text"])
        self.assertEqual(self.client.post(PATH, content=b"x" * 262145).status_code, 413)

    def test_protected_tools(self):
        _, token = self.flow()
        plan = self.rpc(token, "tools/call", name="prepare_record", arguments=PREVIEW).json()["result"]
        args = dict(plan_id=plan["structuredContent"]["plan_id"])
        # Knowing a real plan ID or spoofing the protocol metadata never authorizes a write.
        fake = {"access_token": token["access_token"], "subject": "owner", "scope": "notes"}
        self.check_challenge(self.rpc(None, "tools/call", name="publish_record", arguments=args, _meta=fake))
        self.assertFalse(list((self.base / "outbox").iterdir()))
        with patch("notes_tools.WAIT", 0):
            saved = self.rpc(token, "tools/call", name="publish_record", arguments=args).json()["result"]
        note = {"note_id": saved["structuredContent"]["note_id"]}
        self.assertIn("private fixture", self.rpc(token, "tools/call", name="get_record", arguments=note).text)
        cases = {
            "list_records": {}, "get_record": note, "record_history": note, "publication_status": note,
            "prepare_record": PREVIEW, "publish_record": args, "retry_publication": dict(**note, revision=1),
        }
        self.assertEqual(set(cases), OWNER)
        for name, arguments in cases.items():
            with self.subTest(name=name):
                self.check_challenge(self.rpc(None, "tools/call", name=name, arguments=arguments))
        self.assertFalse(list((self.base / "plans").iterdir()))
        self.assertEqual(len(list((self.base / "outbox").iterdir())), 1)
        response = self.rpc(None, "tools/call", name="search", arguments={"query": "private fixture"})
        self.assertEqual(response.json()["result"]["structuredContent"]["results"], [])

    def test_bad_and_expired_tokens(self):
        _, token = self.flow()
        with Owner(self.base).db() as db:
            db.execute("UPDATE grants SET expiry=0 WHERE kind='access'")
        for rejected in [token, {"access_token": "forged"}, {"access_token": token["refresh_token"]}]:
            for name in ("library_status", "list_records", "prepare_record"):
                r = self.rpc(rejected, "tools/call", name=name, arguments=PREVIEW if name=="prepare_record" else {})
                self.assertEqual(r.status_code, 401)
                self.assertIn("oauth-protected-resource" + PATH, r.headers["www-authenticate"])
        self.assertFalse(list((self.base / "plans").iterdir()))

    def test_owner_and_scope(self):
        _, token = self.flow()
        def change(**kwargs):
            details = json.dumps(dict({"resource": RESOURCE, "subject": "owner", "scopes": ["notes"]}, **kwargs))
            with Owner(self.base).db() as db:
                db.execute("UPDATE grants SET details=? WHERE kind='access'", (details,))
            return self.rpc(token, "tools/call", name="list_records", arguments={})
        self.check_challenge(change(subject="other"))
        self.assertEqual(change(scopes=["offline_access"]).status_code, 403)
        self.assertEqual(change(resource=ORIGIN).status_code, 401)

    def test_concurrent_requests(self):
        _, token = self.flow()
        def request(auth):
            response = self.rpc(auth, "tools/call", name="list_records", arguments={})
            if auth is None:
                self.check_challenge(response)
            elif auth is token:
                self.assertEqual(response.json()["result"]["structuredContent"]["total"], 0)
            else:
                self.assertEqual(response.status_code, 401)
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(request, [token, None, {"access_token": "invalid"}] * 10))

    def test_approved(self):
        creds, token = self.flow()
        self.check_tools(self.rpc(token))
        plan = self.rpc(
            token,
            "tools/call",
            name="prepare_record",
            arguments=dict(paper_uid=UID, kind="analysis", title="Title", text="New note"),
        ).json()["result"]
        self.assertEqual(plan["structuredContent"]["status"], "preview")
        self.assertEqual(list((self.base / "outbox").iterdir()), [])
        refresh = dict(
            **creds, grant_type="refresh_token", refresh_token=token["refresh_token"], resource=RESOURCE
        )
        result = self.client.post(PREFIX + "/token", data=refresh)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.client.post(PREFIX + "/token", data=refresh).status_code, 400)
        fresh = result.json()
        self.assertEqual(self.rpc(fresh).status_code, 200)
        self.assertEqual(
            self.client.post(PREFIX + "/revoke", data=dict(**creds, token=fresh["access_token"])).status_code,
            200,
        )
        self.assertEqual(self.rpc(fresh).status_code, 401)
        self.assertEqual(self.rpc(token).status_code, 401)

    def test_basic_client(self):
        creds, token = self.flow("client_secret_basic")
        self.assertEqual(self.rpc(token).status_code, 200)
        self.assertEqual(
            self.client.post(
                PREFIX + "/revoke", data=dict(**creds, token=token["refresh_token"])
            ).status_code,
            200,
        )
        self.assertEqual(self.rpc(token).status_code, 401)

    def test_public_revocation(self):
        creds, token = self.flow("none")
        self.assertEqual(
            self.client.post(
                PREFIX + "/revoke", data=dict(**creds, token=token["refresh_token"])
            ).status_code,
            200,
        )
        self.assertEqual(self.rpc(token).status_code, 401)

    def test_public_client(self):
        creds, token = self.flow("none")
        self.assertEqual(self.rpc(token).status_code, 200)
        Owner(self.base).disconnect()
        self.assertEqual(self.rpc(token).status_code, 401)
