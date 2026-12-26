"""Opt-in, machine-local delivery over an existing pinned OpenSSH host.

The Vault cannot choose the host, a command, a key path or SSH options. The
only private data eligible for transport is an already opted-in public turn.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
from uuid import uuid4

from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json, atomic_write, sha256_bytes

REMOTE = "sudo -n -u pf-bridge /usr/bin/python3 -IB /opt/pf-cloud/bin/bridge.py"
ORIGIN = "https://github.com/threeyang3/ReadPaper"
TOKEN = re.compile("[a-f0-9]{64}")


def _config(vault: Path) -> Path:
    identity = sha256_bytes(os.fsencode(vault.resolve()))
    return Path.home() / ".config/paperflow/cloud" / (identity + ".json")


def active(vault: Path) -> bool:
    return os.path.lexists(_config(vault))


def _settings(vault: Path) -> dict:
    path = _config(vault)
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError("Cloud binding must be a private machine-local file")
    settings = json.loads(path.read_bytes())
    if (
        not isinstance(settings, dict)
        or not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,126}", settings.get("host", ""))
        or not re.fullmatch("[a-f0-9]{32}", settings.get("client", ""))
    ):
        raise ValueError("Invalid cloud binding")
    return settings


def _transport(host: str, payload: dict) -> dict:
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(data) > 384 * 1024:
        raise ValueError("Cloud message too large")
    command = [
        "/usr/bin/ssh",
        "-T",
        "-x",
        "-a",
        "-oBatchMode=yes",
        "-oStrictHostKeyChecking=yes",
        "-oClearAllForwardings=yes",
        "-oPermitLocalCommand=no",
        "-oControlPath=none",
        "-oConnectTimeout=24",
        "-oConnectionAttempts=1",
        host,
        REMOTE,
    ]
    try:
        result = subprocess.run(
            command,
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=45,
            check=True,
        )
        if len(result.stdout) <= 2 * 1024 * 1024:
            answer = json.loads(result.stdout)
            if isinstance(answer, dict):
                return answer
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError):
        pass
    raise ValueError("PaperFlow cloud unavailable; queued work is retained locally")


def bound_at(vault: Path) -> str:
    return _settings(vault)["bound_at"]


def request(vault: Path, payload: dict) -> dict:
    cfg = _settings(vault)
    op = payload.get("op")
    if op in {"publish", "retry"}:
        from paperflow.cloud_turn import validate

        if set(payload) != {"op", "turn"}:
            raise ValueError("Unexpected public reply fields")
        validate(payload["turn"])
    elif op == "receipt":
        if set(payload) != {"op", "id", "sha256"} or not all(
            isinstance(payload[k], str) and TOKEN.fullmatch(payload[k]) for k in ("id", "sha256")
        ):
            raise ValueError("Invalid publication receipt")
    elif op == "sync":
        if set(payload) != {"op", "done", "paused"} or not all(
            isinstance(payload[k], list)
            and all(isinstance(v, str) and TOKEN.fullmatch(v) for v in payload[k])
            for k in ("done", "paused")
        ):
            raise ValueError("Invalid public delivery state")
        payload = {**payload, "client": cfg["client"]}
    else:
        raise ValueError("Unknown PaperFlow cloud operation")
    return _transport(cfg["host"], payload)


def plan(vault: Path, current: dict) -> dict:
    done = current.get("cloud_done", {})
    paused = current.get("cloud_paused", {})
    data = request(vault, dict(op="sync", done=list(done.values()), paused=list(paused.values())))
    if (
        data.get("schema") != 1
        or not re.fullmatch("[a-f0-9]{40}", data.get("revision", ""))
        or not isinstance(data.get("jobs"), list)
        or not 1 <= len(data["jobs"]) <= 2500
    ):
        raise ValueError("Invalid cloud manifest")
    stamp = datetime.fromisoformat(data["checked_at"])
    age = datetime.now(timezone.utc) - stamp
    if not -timedelta(minutes=5) <= age <= timedelta(hours=1):
        raise ValueError("Cloud manifest expired; previous local catalog retained")
    jobs = data["jobs"]
    if not all(
        isinstance(row, dict)
        and isinstance(row.get("token"), str)
        and TOKEN.fullmatch(row["token"])
        and isinstance(row["uid"], str)
        and type(row["priority"]) is bool
        and type(row["local_pdf"]) is bool
        for row in jobs
    ):
        raise ValueError("Invalid public job")
    if len({j["uid"].casefold() for j in jobs}) != len(jobs) or len(
        {j["token"] for j in jobs}
    ) != len(jobs):
        raise ValueError("Repeated cloud job")
    if data["pending"] != [
        j["token"] for j in jobs if j["token"] not in (done.get(j["uid"]), paused.get(j["uid"]))
    ]:
        raise ValueError("Cloud queue and local receipts disagree")
    return data


def report(vault: Path, discovery: dict | None) -> str:
    """Write a single protected, non-executable projection of public results."""
    if not discovery:
        return "unavailable"
    from paperflow.workspace import load_workspace_settings

    if discovery.get("schema_version") != 1:
        raise ValueError("Invalid public discovery report")
    stamp = datetime.fromisoformat(discovery["generated_at"]).astimezone(
        timezone(timedelta(hours=8))
    )
    lines = [
        "# 论文发现与版本更新",
        "",
        stamp.replace(tzinfo=None).isoformat(sep=" ", timespec="minutes")
        + " 北京时间 · 仅供参考，未自动替换本地论文。",
        "",
    ]
    if discovery.get("status") != "ok":
        lines.extend(["本轮仅取得部分数据，可能包含上次结果。", ""])
    for key, label in (("updates", "已收藏论文的新版本"), ("candidates", "相关新论文")):
        rows = discovery[key]
        lines.extend([f"## {label}（{len(rows)}）", ""])
        for row in rows:
            uid = row["paper_uid"]
            if not re.fullmatch(r"arxiv:(?:[0-9]{4}\.[0-9]{4,5}|[a-z.-]+/[0-9]{7})", uid):
                raise ValueError("Invalid public report identity")
            title = " ".join(row["title"].split()).translate(
                str.maketrans("[]<>\x60|{}\\", "（）《》’｜（）／")
            )
            version = row.get("version")
            suffix = f"v{int(version)}" if version else ""
            change = f"v{int(row['archived_version'])} → {suffix}" if key == "updates" else suffix
            lines.extend(
                [f"- [{uid[6:]}](https://arxiv.org/abs/{uid[6:]}{suffix}) {change}　{title}"]
            )
        lines.append("")
    settings = load_workspace_settings(vault)[1]
    target = resolve_under(
        vault, *Path(settings.paths.dashboard.root).parts, "PaperFlow Discovery.md"
    )
    marker = resolve_under(vault, ".paperflow", "state", "cloud-discovery.json")
    raw = "\n".join(lines).encode()
    if target.exists():
        previous = target.read_bytes()
        if previous == raw:
            return "unchanged"
        if not marker.is_file() or json.loads(marker.read_bytes()).get("sha256") != sha256_bytes(
            previous
        ):
            return "local-edits"
    atomic_write(target, raw)
    atomic_json(marker, {"sha256": sha256_bytes(raw)})
    return "updated"


def bind(vault: Path, host: str) -> None:
    if (
        os.name != "posix"
        or not (vault / ".paperflow/workspace.yaml").is_file()
        or not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,126}", host)
    ):
        raise ValueError("Select an initialized Vault and an existing SSH host alias")
    path = _config(vault)
    if active(vault):
        raise ValueError("Cloud binding already exists")
    cfg = {"client": uuid4().hex, "host": host, "bound_at": datetime.now(timezone.utc).isoformat()}
    probe = _transport(host, {"op": "sync", "client": cfg["client"], "done": [], "paused": []})
    if probe.get("schema") != 1 or not probe.get("jobs"):
        raise ValueError("Missing cloud plan")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_write(path, json.dumps(cfg), overwrite=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--host", required=True)
    args = parser.parse_args()
    bind(args.vault, args.host)
