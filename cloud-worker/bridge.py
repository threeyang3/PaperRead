"""Single bounded request on stdin via SSH. No network listener or shell arguments."""

import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planner import save

ROOT = Path("/var/lib/pf-cloud")


def process(payload: dict, root: Path) -> dict:
    op = payload.get("op")
    if op in {"publish", "receipt", "retry"}:
        from turns import handle

        return handle(payload, root / "turns")
    if op != "sync" or set(payload) != {"op", "client", "done", "paused"}:
        raise ValueError("Unsupported request")
    client = payload["client"]
    if not isinstance(client, str) or not re.fullmatch("[a-f0-9]{32}", client):
        raise ValueError("Invalid consumer")
    for field in ("done", "paused"):
        items = payload[field]
        if (
            not isinstance(items, list)
            or len(items) > 2500
            or not all(isinstance(x, str) and re.fullmatch("[a-f0-9]{64}", x) for x in items)
        ):
            raise ValueError("Invalid receipt")
    path = root / "public"
    plan = json.loads((path / "plan.json").read_bytes())
    done = set(payload["done"])
    paused = set(payload["paused"])
    pending = []
    blocked = []
    delivered = []
    for job in plan["jobs"]:
        token = job["token"]
        if token in done:
            delivered.append(token)
        elif token in paused:
            blocked.append(token)
        else:
            pending.append(token)
    # Only identifiers derived from public data. No local paths or exception messages.
    progress = dict(revision=plan["revision"], pending=pending, paused=blocked, done=delivered)
    save(root / "clients" / (client + ".json"), progress, 0o600)
    report = root / "discovery" / "discovery.json"
    discovery = None
    try:
        if report.is_file() and report.stat().st_size <= 512 * 1024:
            parsed = json.loads(report.read_bytes())
            if isinstance(parsed, dict):
                json.dumps(parsed, allow_nan=False)
                discovery = parsed
    except (OSError, ValueError, RecursionError):
        pass  # A broken optional report cannot hold up paper or note delivery.
    return {**plan, "pending": pending, "paused": blocked, "discovery": discovery}


def main():
    try:
        raw = sys.stdin.buffer.read(384 * 1024 + 1)
        if len(raw) > 384 * 1024:
            raise ValueError()
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError()
        result = process(payload, ROOT)
        data = json.dumps(
            result, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode()
        if len(data) > 2 * 1024 * 1024:
            raise ValueError()
        sys.stdout.buffer.write(data)
    except Exception:
        # Do not echo a request document, private fields, credentials or tracebacks.
        raise SystemExit("PaperFlow request unavailable") from None


if __name__ == "__main__":
    main()
