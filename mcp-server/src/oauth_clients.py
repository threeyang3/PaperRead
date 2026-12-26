"""Pinned production OAuth redirects shared by the two independent MCP deployments.

Mirror this module in both deployment directories. Never identify a client by the
self-reported client_name. A matching redirect still requires owner approval.
"""
from hashlib import sha256
from html import escape
import json
import re
from urllib.parse import urlsplit

# Only the live Google Accounts flow. Keep test/sandbox URLs out of production.
# https://developers.google.com/connected-apps/mcp/oauth
# https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp
_CALLBACKS = {
    "ChatGPT": re.compile(
        r"https://chatgpt\.com/(?:connector_platform_oauth_redirect|connector/oauth/[A-Za-z0-9_-]{1,180})"
    ),
    "Claude": re.compile(r"https://claude\.ai/api/mcp/auth_callback"),
    "Gemini": re.compile(
        r"https://oauth-redirect\.googleusercontent\.com/(?:a|r)/[a-zA-Z0-9][A-Za-z0-9_-]{0,255}"
    ),
}


def platform(uri):
    return next((name for name, rule in _CALLBACKS.items() if rule.fullmatch(uri)), None)


def production_redirects(uris):
    """Recognize Google's complete DCR bundle but only register live endpoints.

    The SDK also consults the stored list for OAuth error redirects, before
    calling authorize(). Never put the test or sandbox hosts in that list.
    """
    if len(uris) == 1:
        uri = str(uris[0])
        return [uri] if platform(uri) else []
    if len(uris) != 6:
        return []
    project = str(uris[0]).rsplit("/", 1)[-1]
    if not re.fullmatch(r"user_bound_custom-mcp-[A-Za-z0-9_-]{1,200}", project):
        return []
    expected = [
        f"https://oauth-redirect{env}.googleusercontent.com/{kind}/{project}"
        for env in ("", "-sandbox", "-test") for kind in ("r", "a")
    ]
    if set(map(str, uris)) != set(expected):
        return []
    return [uri for uri in expected if platform(uri) == "Gemini"]


def reference(value):
    return sha256(value.encode()).hexdigest()[:16]


def client_label(client, uri):
    """Only expose non-secret IDs. Google's URI can include a personal identifier."""
    name = platform(uri)
    if not name:
        raise ValueError("Unknown callback")
    return {
        "ref": reference(client),
        "platform": name,
        "callback_host": urlsplit(uri).hostname,
        "callback_ref": reference(uri),
    }


def consent_headers(headers, label):
    policy = headers["Content-Security-Policy"]
    return {**headers, "Content-Security-Policy": policy + "; form-action 'self' https://" + label["callback_host"]}


def google_return(target):
    """End the local form POST before Google's multi-origin redirect chain."""
    if platform(target.partition("?")[0]) != "Gemini":
        raise ValueError("Invalid Google callback")
    url = escape(target, quote=True)
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="referrer" content="no-referrer">'
        f'<meta http-equiv="refresh" content="0;url={url}">'
        '<title>返回 Gemini</title>'
        f'<p>正在返回 Gemini。若未自动跳转，请<a rel="noreferrer" href="{url}">点此继续</a>。</p></html>'
    )


def active_clients(db, at, *, publishing):
    """One record per authorized registration, including pending approved requests."""
    rows = db.execute(
        """SELECT c.client, c.details AS registration, g.kind, g.details, g.approved, g.expiry
           FROM grants AS c JOIN grants AS g ON g.client=c.client
           WHERE c.kind='client' AND c.expiry>? AND g.expiry>?
             AND (g.kind IN ('code','access','refresh') OR (g.kind='pair' AND g.approved>0))
           ORDER BY c.client""",
        (at, at),
    )
    result = {}
    for row in rows:
        key = row["client"]
        if key not in result:
            uri = json.loads(row["registration"])["redirect_uris"][0]
            result[key] = dict(client_label(key, uri), permission="read", expires_at=0)
        item = result[key]
        item["expires_at"] = max(item["expires_at"], row["expiry"])
        if publishing and (
            item["platform"] == "ChatGPT" or row["approved"] == 2
            or json.loads(row["details"]).get("subject") == "owner"
        ):
            item["permission"] = "publish"
    return list(result.values())


def disconnect(db, client_ref, at):
    if client_ref is None:
        db.execute("DELETE FROM grants WHERE kind != 'client'")
        return
    if not isinstance(client_ref, str) or not re.fullmatch("[0-9a-f]{16}", client_ref):
        raise ValueError("Invalid client reference")
    matches = [
        row["client"] for row in db.execute(
            "SELECT DISTINCT client FROM grants WHERE kind != 'client' AND expiry>?", (at,)
        )
        if reference(row["client"]) == client_ref
    ]
    if len(matches) != 1:
        raise ValueError("Unknown or ambiguous client reference")
    # Leave the registration so an intentional reconnect can initiate a fresh pairing.
    db.execute("DELETE FROM grants WHERE client=? AND kind!='client'", (matches[0],))
