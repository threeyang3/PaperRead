"""Local client for the authenticated PaperFlow Core schedule API."""

from __future__ import annotations

import http.client
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from paperflow.zotero.core_service import read_pairing_token, read_session


def subscription_schedule_request(
    root: Path,
    *,
    changes: dict[str, Any] | None = None,
    sync_now: bool = False,
) -> dict[str, Any]:
    session = read_session(root) or {}
    url = urlsplit(str(session.get("base_url") or ""))
    if (
        url.scheme != "http"
        or url.hostname != "127.0.0.1"
        or not url.port
        or url.netloc != f"127.0.0.1:{url.port}"
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
    ):
        raise ValueError("未找到有效的本机 Core 会话，请先启动 PaperFlow Core")
    token = read_pairing_token(root)
    if not token:
        raise ValueError("未找到本机 Core 会话令牌，请检查 PaperFlow Core 状态")

    endpoint = "/subscriptions/schedule"
    if sync_now:
        endpoint += "/sync"
    body = None
    if sync_now or changes is not None:
        body = json.dumps(changes or {}).encode("utf-8")
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    # A direct loopback connection neither follows redirects nor uses proxy settings.
    connection = http.client.HTTPConnection("127.0.0.1", url.port, timeout=3)
    try:
        connection.request("POST" if body is not None else "GET", endpoint, body=body, headers=headers)
        response = connection.getresponse()
        if response.status == 404:
            raise ValueError("当前 Core 尚未加载订阅管理功能，请重启 PaperFlow Core")
        try:
            result = json.loads(response.read(65537))
        except (ValueError, UnicodeError) as exc:
            raise ValueError("本机 Core 返回了无效响应") from exc
        if not isinstance(result, dict):
            raise ValueError("本机 Core 返回了无效响应")
        if response.status >= 300 or not result.get("ok"):
            raise ValueError(str(result.get("error") or "本机 Core 拒绝了调度请求"))
        return result
    except (OSError, http.client.HTTPException) as exc:
        raise ValueError("无法连接本机 PaperFlow Core，请检查服务状态") from exc
    finally:
        connection.close()
