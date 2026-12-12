from __future__ import annotations

import json
from io import BytesIO

import pytest

from paperflow.zotero.local_api import ZoteroLocalApi, ZoteroLocalApiError


def test_local_api_rejects_non_loopback() -> None:
    with pytest.raises(ValueError):
        ZoteroLocalApi("https://example.com/api/")
    with pytest.raises(ValueError):
        ZoteroLocalApi("http://user@localhost:23119/api/")


def test_local_api_builds_read_only_items_request(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def fake_open(request, timeout):
        seen.append(request.full_url)
        assert request.method == "GET"
        assert timeout == 5.0
        return BytesIO(json.dumps([{"key": "ABCD1234"}]).encode("utf-8"))

    monkeypatch.setattr("paperflow.zotero.local_api.urlopen", fake_open)
    items = ZoteroLocalApi().items(library_id=1, limit=10, q="pi")
    assert items == [{"key": "ABCD1234"}]
    assert seen == ["http://127.0.0.1:23119/api/users/1/items?limit=10&start=0&q=pi"]


def test_local_api_escapes_item_keys_and_rejects_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def fake_open(request, timeout):
        seen.append(request.full_url)
        return BytesIO(b'{"key": "OK"}')

    monkeypatch.setattr("paperflow.zotero.local_api.urlopen", fake_open)
    ZoteroLocalApi().item(0, "../weird key")
    assert seen == ["http://127.0.0.1:23119/api/users/0/items/..%2Fweird%20key"]
    api = ZoteroLocalApi()
    for lookup in (api.item, api.children, api.annotations):
        for invalid_key in ("   ", ".", " .. "):
            with pytest.raises(ValueError):
                lookup(0, invalid_key)
    assert len(seen) == 1


def test_local_api_reads_at_most_one_byte_past_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    class Response(BytesIO):
        def read(self, size: int = -1) -> bytes:
            assert size == 9
            return super().read(size)

    monkeypatch.setattr("paperflow.zotero.local_api.MAX_RESPONSE_BYTES", 8)
    monkeypatch.setattr("paperflow.zotero.local_api.urlopen", lambda *a, **kw: Response(b"x" * 20))
    with pytest.raises(ZoteroLocalApiError, match="exceeded"):
        ZoteroLocalApi().health()


def test_safe_slug_sanitizes_dot_segments() -> None:
    from paperflow.utils import safe_slug

    assert safe_slug(".") == "_"
    assert safe_slug("..") == "_"
    assert safe_slug("") == "_"
    assert safe_slug("arxiv:2504.16054") == "arxiv_2504.16054"
