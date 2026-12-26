"""Receive pre-approved, projected GPT Pro turns. A separate one-shot worker publishes."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time

from cloud_turn import MAX_BYTES, SECTIONS, digest, validate


def _check(ok):
    if not ok:
        raise ValueError("Invalid public reply or publication state")


def _load(path):
    # The publishing account must never follow a path chosen by the receiver.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        _check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size < MAX_BYTES + 256)
        body = f.read(MAX_BYTES + 256)
        _check(len(body) == info.st_size)
    value = json.loads(body)
    _check(isinstance(value, dict))
    return value


def _save(path, value):
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())
            f.flush()
            os.fchmod(f.fileno(), 0o640)
            os.fsync(f.fileno())
            f.close()
            tmp.replace(path)
            d = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
        finally:
            tmp.unlink(missing_ok=True)


def _receipt(path):
    if not os.path.lexists(path):
        return {}
    saved = _load(path)
    _check(digest(saved["id"]) == path.stem)
    digest(saved["sha256"])
    _check(saved["status"] in ("published", "failed", "retry"))
    if saved["status"] == "published":
        _check(
            isinstance(saved.get("commit"), str) and re.fullmatch("[0-9a-f]{40}", saved["commit"])
        )
    if saved["status"] == "retry":
        _check(type(saved["retry_after"]) in (int, float) and 0 < saved["retry_after"] < 10**12)
    if "attempt" in saved:
        digest(saved["attempt"])
    return saved


def _queued(path, saved, expected):
    turn = _load(path)
    retry_of = turn.pop("_retry_of", None)
    _check(validate(turn) == expected and turn["id"] == path.stem)
    # A retry must refer to this *specific* failure. The old failed receipt
    # stays visible to the unprivileged bridge and is never overwritten by it.
    pending_retry = (
        saved.get("status") == "failed"
        and retry_of is not None
        and retry_of == saved.get("attempt", "legacy")
    )
    return turn, pending_retry


def _capacity(queue, receipts):
    # Reclaim bodies even if a client disconnected before taking its receipt.
    # A corrupt/unmatched pair stays untouched for manual inspection.
    paths = list(queue.glob("*.json"))
    if len(paths) < 128:
        return
    active = len(paths)
    for path in paths:
        try:
            saved = _receipt(receipts / path.name)
            if saved.get("status") in ("published", "failed"):
                _, pending = _queued(path, saved, saved["sha256"])
                if not pending:
                    path.unlink()
                    active -= 1
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            continue
    _check(active < 128)


def handle(payload: dict, state: Path) -> dict:
    """Called only by the restricted SSH bridge. No access to Git or its key."""
    op = payload.get("op")
    if op in ("publish", "retry"):
        _check(set(payload) == {"op", "turn"})
        fingerprint = validate(payload["turn"])
        key = payload["turn"]["id"]
    else:
        _check(op == "receipt" and set(payload) == {"op", "id", "sha256"})
        key, fingerprint = digest(payload["id"]), digest(payload["sha256"])
    result = {"id": key, "sha256": fingerprint}
    queue = state / "outbox"
    path, receipt = queue / f"{key}.json", state / "receipts" / f"{key}.json"
    with (queue / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        saved = _receipt(receipt)
        if saved:
            _check(saved["sha256"] == fingerprint)
        pending = False
        if os.path.lexists(path):
            _, pending = _queued(path, saved, fingerprint)
        if saved.get("status") == "published":
            path.unlink(missing_ok=True)
            return {**result, "status": "published", "commit": saved["commit"]}
        if saved.get("status") == "failed" and not pending:
            path.unlink(missing_ok=True)
            if op != "retry":
                return {**result, "status": "failed"}
            _capacity(queue, receipt.parent)
            _save(path, {**payload["turn"], "_retry_of": saved.get("attempt", "legacy")})
        elif not path.exists():
            if op == "receipt" or (op == "retry" and not saved):
                return {**result, "status": "missing"}
            _capacity(queue, receipt.parent)
            _save(path, payload["turn"])
        return {**result, "status": "queued"}


def _append(path, turn, marker, reading):
    # Append outside any MCP-managed regions, which are independently checksummed.
    if path.exists():
        _check(path.is_file() and not path.stat().st_mode & 0o111)
        text = path.read_text(encoding="utf-8")
    else:
        text = "# 论文精读" if reading else "# 论文讨论与更新日志"
    if marker in text:
        _check(text.count(marker) == 1)
        return False
    anchor = "paperflow-" + turn["id"]
    attribution = f"{turn['provider']} · {turn['model']}"
    if reading:
        body = (
            f"## 追问 · {SECTIONS[turn['section']]}\n\n"
            f'<a id="{anchor}"></a>\n\n**{turn["question"].strip()}**\n\n'
            f"{turn['answer']}\n\n— {turn['local_date']} · {attribution}"
        )
    else:
        question = " ".join(turn["question"].split())
        body = (
            f"## {turn['local_date']} · {question}\n\n{turn['answer']}\n\n"
            f"[相关精读章节](explainer.zh-CN.md#{anchor}) · {attribution}"
        )
    source = f"PDF v{turn['source_version']} · SHA-256 `{turn['pdf_sha256']}`"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(f"{text.rstrip()}\n\n{body}\n\n{source}\n\n{marker}\n".encode())
    return True


def _materialize(work, turn):
    import archive_edit as edit

    edit._safe_tree(work)
    # Load only the separately installed, hash-pinned builder, never Git code.
    build = edit._trusted_builder(work, Path(edit.__file__).with_name("build_catalog.py"))
    before, papers, _ = edit._indexes(build, work)
    _check(all((work / name).read_bytes() == data for name, data in before.items()))
    entry = next((p for p in papers if p["paper_uid"] == turn["paper_uid"]), None)
    _check(entry is not None)
    metadata = work / entry["metadata_path"]
    _check(metadata.is_relative_to(work / "papers") and metadata.resolve() == metadata)
    data = json.loads(metadata.read_text(encoding="utf-8-sig"))
    folder = metadata.parent / "notes"
    names = ("explainer.zh-CN.md", "dialogue.md")
    immutable = set(data.get("feed_reading_notes") or []) | {data.get("feed_reading_note")}
    # Match paperflow.readpaper_public_record.public_note_folder for historical versions.
    source = entry.get("pdf_sha256") or data.get("source_pdf_sha256")
    if source and source != turn["pdf_sha256"]:
        folder = folder / "gpt-pro" / f"v{turn['source_version']}-{turn['pdf_sha256'][:16]}"
    elif any("notes/" + name in immutable for name in names):
        folder /= "gpt-pro"
    targets = {folder / name for name in names}
    marker = f"<!-- paperflow-turn:{turn['id']} -->"
    for path in (work / "papers").rglob("*.md"):
        _check(path in targets or marker.encode() not in path.read_bytes())
    paths = set()
    for path in targets:
        _check(path.relative_to(metadata.parent).as_posix() not in immutable)
        if _append(path, turn, marker, path.name == names[0]):
            paths.add(path.relative_to(work).as_posix())
    after, _, entries = edit._indexes(build, work)
    _check(
        {
            row["path"]
            for row in entries
            if row["paper_uid"] == turn["paper_uid"]
            and any(marker in s["text"] for s in row["sections"])
        }
        == {path.relative_to(work).as_posix() for path in targets}
    )
    for name, body in after.items():
        if body != before[name]:
            (work / name).write_bytes(body)
            paths.add(name)
    _check(not paths or "analysis-index.json" in paths)
    return paths


def _publish(home, turn):
    import publisher as pub

    validate(turn)
    with pub.repository_lock(home), tempfile.TemporaryDirectory(dir=home, prefix="turn-") as tmp:
        work = Path(tmp) / "checkout"
        work.mkdir(mode=0o700)

        def git(*args):
            return pub._git(home, work, *args)

        objects = home / "readpaper.git"
        _check(not objects.is_symlink())
        if not objects.exists():
            git("init", "--bare", "--template=", str(objects))
        git("fetch", "--depth=1", "--no-tags", "--no-recurse-submodules", pub.REMOTE, pub.REF)
        base = pub.sha(git("rev-parse", "--verify", "FETCH_HEAD^{commit}"))
        pub._check_tree(git("ls-tree", "-rlz", base))
        _check(git("ls-tree", "-rz", base, "--", ".github/workflows/") == pub.REVIEWED_CI)
        git("read-tree", base)
        git("checkout-index", "-a", "-u")
        changed = _materialize(work, turn)
        for name in changed:
            _check(
                pub._safe_path(name)
                and (
                    name in ("analysis-index.json", "catalog.json")
                    or re.fullmatch(
                        r"papers/.+/notes/(?:gpt-pro/(?:v[1-9][0-9]*-[a-f0-9]{16}/)?)?"
                        r"(?:explainer\.zh-CN|dialogue)\.md",
                        name,
                    )
                )
            )
            path = work / name
            _check(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1)
        if changed:
            git("add", "--", *sorted(changed))
        _check(not git("ls-files", "--others", "-z") and not git("diff-files", "--name-only", "-z"))
        staged = git("diff", "--cached", "--no-renames", "--name-only", "-z", base)
        _check({p.decode() for p in staged.split(b"\0") if p} == changed)
        if not changed:
            pub._confirm(git, base)
            return base
        tree = pub.sha(git("write-tree"))
        pub._check_tree(git("ls-tree", "-rlz", tree))
        target = pub.sha(
            git("commit-tree", tree, "-p", base, "-m", "Archive approved GPT Pro follow-up")
        )
        pub.push_checked(git, base, target)
        return target


def scan(state: Path):
    """Bound each run. A replay after uncertain delivery checks both public markers."""
    home = (state / "publisher").resolve(strict=True)
    with (home / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        queue = (state / "outbox").glob("*.json")
        for path in sorted(queue):
            if not re.fullmatch(r"[a-f0-9]{64}\.json", path.name):
                continue
            receipt = state / "receipts" / path.name
            try:
                saved = _receipt(receipt)
                if saved.get("status") == "published":
                    continue
                if saved.get("status") == "retry" and saved["retry_after"] > time.time():
                    continue
                if saved:
                    turn, pending = _queued(path, saved, saved["sha256"])
                    if saved["status"] == "failed" and not pending:
                        continue
                    fingerprint = saved["sha256"]
                else:
                    turn = _load(path)
                    fingerprint = validate(turn)
                    _check(turn["id"] == path.stem)
            except Exception:
                # Never log client input or filesystem details.
                print("Invalid public reply in queue", flush=True)
                continue
            result = {
                "id": path.stem,
                "sha256": fingerprint,
                "status": "failed",
                "attempt": os.urandom(32).hex(),
            }
            try:
                result.update(commit=_publish(home, turn), status="published")
            except Exception:
                if not saved or saved["status"] == "failed":
                    result.update(status="retry", retry_after=time.time() + 180)
            try:
                _save(receipt, result)
            except OSError:
                print("Public reply receipt needs review", flush=True)
                continue
            if result["status"] == "published":
                try:
                    Path("/var/lib/paperflow-publish/refresh").touch()
                except OSError:
                    print("Refresh deferred to timer", flush=True)
            print("Public reply", result["status"], flush=True)
            return


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", type=Path, required=True)
    args = parser.parse_args()
    if not os.geteuid() or not os.environ.get("GIT_SSH_COMMAND"):
        raise SystemExit("Use the dedicated unprivileged publisher")
    os.umask(0o077)
    scan(args.publish)
