"""Owner approval for paired MCP clients. SDK provides authorization code + PKCE handling.
Only an SSH operator can accept a particular pending request; a pairing ID is not a token.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from urllib.parse import urlencode

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.responses import HTMLResponse, RedirectResponse, PlainTextResponse

import oauth_clients

# Fixed deployment profiles, never derive the issuer from a request header.
GEMINI_ONLY = os.environ.get("PAPERFLOW_GEMINI") == "1"
HOST = "gemini.example.org" if GEMINI_ONLY else "paperflow.example.org"
ORIGIN = "https://" + HOST
PREFIX = "/paperflow/oauth"
ISSUER = ORIGIN + PREFIX
PATH = "/paperflow/records/mcp"
RESOURCE = ORIGIN + PATH
SCOPE = "notes"
SCOPES = [SCOPE, "offline_access"]
COOKIE = "__Secure-pfGemini" if GEMINI_ONLY else "__Host-pfConsent"
PAIR_PATH = PREFIX + "/pair"
COOKIE_PATH = PAIR_PATH if GEMINI_ONLY else "/"
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
}
AUTH = AuthSettings(
    issuer_url=ISSUER,
    resource_server_url=RESOURCE,
    validate_token_resource=True,
    client_registration_options=ClientRegistrationOptions(
        enabled=True, valid_scopes=SCOPES, default_scopes=SCOPES
    ),
    revocation_options=RevocationOptions(enabled=True),
    required_scopes=[SCOPE],
)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def now():
    return int(time.time())


class Transaction(sqlite3.Connection):
    """Rollback exceptions unmodified, including the SDK's frozen dataclass errors."""

    def __enter__(self):
        self.row_factory = sqlite3.Row
        try:
            self.execute("BEGIN IMMEDIATE")
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *exc):
        try:
            return super().__exit__(*exc)
        finally:
            self.close()


class Owner:
    def __init__(self, root: Path):
        self.path = root / "oauth.sqlite3"
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS grants(
              kind TEXT, tag TEXT, client TEXT NOT NULL, details TEXT NOT NULL,
              expiry INTEGER NOT NULL, pairing TEXT UNIQUE, approved INTEGER DEFAULT 0,
              PRIMARY KEY(kind,tag))""")
        os.chmod(self.path, 0o600)

    def db(self):
        return sqlite3.connect(self.path, timeout=4, factory=Transaction)

    @staticmethod
    def insert(db, kind, token, client, details, seconds, pairing=None):
        db.execute("DELETE FROM grants WHERE expiry<=?", (now(),))
        db.execute(
            "INSERT INTO grants(kind,tag,client,details,expiry,pairing) VALUES(?,?,?,?,?,?)",
            (kind, digest(token), client, json.dumps(details), now() + seconds, pairing),
        )

    @staticmethod
    def row(db, kind, token):
        return db.execute(
            "SELECT * FROM grants WHERE kind=? AND tag=? AND expiry>?", (kind, digest(token), now())
        ).fetchone()

    async def register_client(self, client_info):
        uris = oauth_clients.production_redirects(client_info.redirect_uris or [])
        if not uris or (GEMINI_ONLY and oauth_clients.platform(uris[0]) != "Gemini"):
            raise RegistrationError("invalid_redirect_uri", "Expected a registered ChatGPT, Gemini or Claude callback.")
        if (
            client_info.token_endpoint_auth_method
            not in ("client_secret_post", "client_secret_basic", "none")
            or not set(client_info.grant_types).issubset({"authorization_code", "refresh_token"})
            or SCOPE not in (client_info.scope or "").split()
            or not set((client_info.scope or "").split()) <= set(SCOPES)
            or "authorization_code" not in client_info.grant_types
        ):
            raise RegistrationError("invalid_client_metadata")
        with self.db() as db:
            if (
                db.execute(
                    "SELECT count(*) FROM grants WHERE kind='client' AND expiry>?", (now(),)
                ).fetchone()[0]
                >= 128
            ):
                raise RegistrationError("invalid_client_metadata", "Registration temporarily limited.")
            self.insert(
                db,
                "client",
                client_info.client_id,
                client_info.client_id,
                {**client_info.model_dump(mode="json"), "redirect_uris": uris},
                86400,
            )

    async def get_client(self, client_id):
        with self.db() as db:
            r = self.row(db, "client", client_id)
            return OAuthClientInformationFull.model_validate_json(r["details"]) if r else None

    async def authorize(self, client, params):
        if params.resource not in (None, RESOURCE):
            raise AuthorizeError("invalid_target")
        scopes = params.scopes or (client.scope or "").split()
        if SCOPE not in scopes or not set(scopes) <= set((client.scope or "").split()) <= set(SCOPES):
            raise AuthorizeError("invalid_scope")
        if (
            not params.state
            or len(params.state) > 4096
            or not re.fullmatch("[a-zA-Z0-9_-]{43}", params.code_challenge or "")
            or str(params.redirect_uri) not in map(str, client.redirect_uris or [])
            or not oauth_clients.platform(str(params.redirect_uri))
        ):
            raise AuthorizeError("invalid_request")
        ticket = secrets.token_urlsafe(36)
        data = params.model_dump(mode="json")
        data.update(scopes=scopes, resource=RESOURCE)
        with self.db() as db:
            if (
                db.execute("SELECT count(*) FROM grants WHERE kind='pair' AND expiry>?", (now(),)).fetchone()[
                    0
                ]
                >= 64
            ):
                raise AuthorizeError("temporarily_unavailable")
            self.insert(db, "pair", ticket, client.client_id, data, 600, secrets.token_hex(6).upper())
        return ISSUER + "/pair?start=" + ticket

    def approve(self, pair, *, allow_publish=False):
        if not isinstance(allow_publish, bool):
            raise ValueError("Invalid permission")
        if not re.fullmatch(r"[A-F0-9]{12}", pair):
            raise ValueError("Invalid pair ID")
        with self.db() as db:
            changes = db.execute(
                "UPDATE grants SET approved=? WHERE pairing=? AND kind='pair' AND expiry>? AND approved=0",
                (2 if allow_publish else 1, pair, now()),
            ).rowcount
            if changes != 1:
                raise ValueError("Request expired, unknown or already approved")

    def clients(self):
        with self.db() as db:
            return oauth_clients.active_clients(db, now(), publishing=True)

    def disconnect(self, client_ref=None):
        with self.db() as db:
            oauth_clients.disconnect(db, client_ref, now())

    async def pair(self, request):
        def deny():
            return PlainTextResponse("此连接尚未获批或已失效。请从插件重新连接。", 403, headers=HEADERS)

        start = request.query_params.get("start")
        ticket = start or request.cookies.get(COOKIE, "")
        if request.method not in ("GET", "POST") or not re.fullmatch(r"[A-Za-z0-9_-]{48}", ticket):
            return deny()
        nonce = digest("csrf:" + ticket)
        if request.method == "POST":
            if (
                request.headers.get("origin") != ORIGIN
                or request.headers.get("content-type", "").split(";")[0]
                != "application/x-www-form-urlencoded"
            ):
                return deny()
            form = await request.form()
            if len(form.multi_items()) != 1 or not secrets.compare_digest(str(form.get("csrf", "")).encode(), nonce.encode()):
                return deny()
        with self.db() as db:
            r = self.row(db, "pair", ticket)
            if not r:
                return deny()
            if start:
                if request.method != "GET":
                    return deny()
                reply = RedirectResponse(ISSUER + "/pair", 303, headers=HEADERS)
                reply.set_cookie(
                    COOKIE, ticket, secure=True, httponly=True, samesite="lax", path=COOKIE_PATH, max_age=600
                )
                return reply
            data = json.loads(r["details"])
            label = oauth_clients.client_label(r["client"], data["redirect_uri"])
            name = label["platform"]
            headers = oauth_clients.consent_headers(HEADERS, label)
            publish = (not GEMINI_ONLY and name == "ChatGPT") or r["approved"] == 2
            if publish:
                permission = "允许读取个人记录、保存和修订论文分析与讨论，并发布到公开的 ReadPaper 仓库。"
            elif not r["approved"]:
                permission = "默认只读个人记录，包括未发布版本。只有在服务器单独批准发布权限时，才允许保存、修订并发布到公开的 ReadPaper 仓库。"
            else:
                permission = "只读个人记录，包括未发布版本。不能保存、修订或发布。"
            if request.method == "GET":
                return HTMLResponse(
                    f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="referrer" content="same-origin"><meta name="viewport" content="width=device-width, initial-scale=1"><title>连接 PaperFlow 归档</title>
<style>body{{font:17px/1.7 system-ui;color:#172c3b;background:#f3f6f9}}main{{margin:10vh auto;max-width:31em;background:white;padding:2.1em;border-radius:20px}}h1{{font-size:1.5em}}strong{{font:600 1.7em monospace;letter-spacing:.09em}}button{{padding:.8em 1.4em;background:#07536b;border:0;color:white;border-radius:9px;font:inherit;cursor:pointer}}small{{color:#566b75}}</style>
<main><small>PAPERFLOW / READPAPER</small><h1>连接到 {name}</h1>
<p><small>回调域名 {label['callback_host']}<br>回调标识 {label['callback_ref']} · 客户端 {label['ref']}</small></p>
<p>{permission}请仅批准本人刚刚发起的连接。</p>
<p>请在 mcp-host 上核对并批准本次配对编号，有效期十分钟。</p><p><strong>{r['pairing']}</strong></p>
<form method="post" action="{PAIR_PATH}"><input type="hidden" name="csrf" value="{nonce}"><button type="submit">已在服务器批准，返回 {name}</button></form>
<p><small>如果没有发起这次请求，请直接关闭页面。此编号本身不能授权。</small></p></main></html>""",
                    headers=headers,
                )
            if not r["approved"]:
                return deny()
            # Bind the operator's decision to this code, never to a request parameter.
            data["subject"] = "owner" if publish else "owner_read"
            if name != "ChatGPT":
                # A new grant on the same registration replaces its previous privilege level.
                db.execute(
                    """DELETE FROM grants WHERE client=? AND
                       (kind IN ('access','refresh','code') OR (kind='pair' AND approved>0))""",
                    (r["client"],),
                )
            code = secrets.token_urlsafe(40)
            state = data.pop("state")
            db.execute("DELETE FROM grants WHERE kind='pair' AND tag=?", (r["tag"],))
            self.insert(db, "code", code, r["client"], data, 90)
        target = data["redirect_uri"] + "?" + urlencode({"code": code, "state": state, "iss": ISSUER})
        if name == "Gemini":
            response = HTMLResponse(
                oauth_clients.google_return(target),
                headers={**headers, "Referrer-Policy": "no-referrer"},
            )
        else:
            response = RedirectResponse(target, 303, headers=headers)
        response.delete_cookie(COOKIE, path=COOKIE_PATH, secure=True, httponly=True)
        return response

    @staticmethod
    def _grant_subject(client, details):
        # Codes issued before this upgrade had no subject. Only ChatGPT could receive them.
        subject = details.get("subject")
        if not GEMINI_ONLY and subject is None and oauth_clients.platform(str(client.redirect_uris[0])) == "ChatGPT":
            return "owner"
        if subject not in ("owner_read", "owner"):
            raise TokenError("invalid_grant")
        return subject

    async def load_authorization_code(self, client, authorization_code):
        with self.db() as db:
            r = self.row(db, "code", authorization_code)
            if r and r["client"] == client.client_id:
                data = json.loads(r["details"])
                data["subject"] = self._grant_subject(client, data)
                return AuthorizationCode(
                    code=authorization_code,
                    client_id=r["client"],
                    expires_at=r["expiry"],
                    **data,
                )

    def _issue(self, client, kind, token, scopes):
        if SCOPE not in scopes or not set(scopes) <= set(SCOPES):
            raise TokenError("invalid_scope")
        with self.db() as db:
            r = self.row(db, kind, token)
            if not r or r["client"] != client.client_id:
                raise TokenError("invalid_grant")
            stored = json.loads(r["details"])
            if stored["resource"] != RESOURCE or not set(scopes) <= set(stored["scopes"]):
                raise TokenError("invalid_target")
            db.execute("DELETE FROM grants WHERE kind=? AND tag=?", (kind, r["tag"]))
            # Unpaired registrations expire quickly. Paired clients survive refresh rotation.
            db.execute(
                "UPDATE grants SET expiry=? WHERE kind='client' AND client=?",
                (now() + 366 * 86400, client.client_id),
            )
            access, refresh = secrets.token_urlsafe(40), secrets.token_urlsafe(48)
            data = {"scopes": scopes, "resource": RESOURCE, "subject": self._grant_subject(client, stored)}
            self.insert(db, "access", access, client.client_id, data, 3600)
            if "refresh_token" in client.grant_types:
                self.insert(db, "refresh", refresh, client.client_id, data, 90 * 86400)
            else:
                refresh = None
        return OAuthToken(access_token=access, refresh_token=refresh, expires_in=3600, scope=" ".join(scopes))

    async def exchange_authorization_code(self, client, authorization_code):
        return self._issue(client, "code", authorization_code.code, authorization_code.scopes)

    async def load_refresh_token(self, client, refresh_token):
        with self.db() as db:
            r = self.row(db, "refresh", refresh_token)
            if r and r["client"] == client.client_id:
                return RefreshToken(
                    token=refresh_token,
                    client_id=r["client"],
                    expires_at=r["expiry"],
                    **json.loads(r["details"]),
                )

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        return self._issue(client, "refresh", refresh_token.token, scopes)

    async def load_access_token(self, token):
        with self.db() as db:
            r = self.row(db, "access", token)
            if r:
                return AccessToken(
                    token=token, client_id=r["client"], expires_at=r["expiry"], **json.loads(r["details"])
                )

    async def revoke_token(self, token):
        with self.db() as db:
            db.execute(
                "DELETE FROM grants WHERE client=? AND kind IN ('access','refresh','code','pair')",
                (token.client_id,),
            )
