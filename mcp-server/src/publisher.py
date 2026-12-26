"""Single-owner ReadPaper publisher. No HTTP endpoint or user-configurable commands."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
from urllib.parse import quote

HOME = Path("/var/lib/paperflow-publish")
CLOUD_HOME = Path("/var/lib/pf-cloud/turns/publisher")
OUTBOX = Path("/var/lib/paperflow-write/outbox")
BUILDER = Path("/opt/paperflow-write/build_catalog.py")
REMOTE = "git@github.com:threeyang3/ReadPaper.git"
BLOB = "https://github.com/threeyang3/ReadPaper/blob/"
REF = "refs/heads/main"
REVIEWED_CI = (
    b"100644 blob e5376b7d77fbec2ed4e829f9fb52a9b9aeb31383\t.github/workflows/archive-pdfs.yml\0"
)
JOB = re.compile(r"([a-f0-9]{32})-([1-9][0-9]{0,3})\.json")
MAX_JOB = 3 * 1024 * 1024


class Failure(Exception):
    """Only these fixed, non-sensitive messages may be returned to the client."""


def require(ok, why="Unexpected archive layout or edited files"):
    if not ok:
        raise Failure(why)


def sha(value):
    result = value.decode("ascii").strip()
    require(re.fullmatch("[0-9a-f]{40}", result), "Invalid Git revision")
    return result


def _safe_path(value):
    return (
        isinstance(value, str)
        and value
        and len(value) < 1024
        and not re.search(r"[\x00-\x1f\x7f\\:]", value)
        and all(p.lower() not in ("", ".", "..", ".git", ".gitmodules") for p in value.split("/"))
    )


def _check_tree(tree):
    size = 0
    for row in tree.rstrip(b"\0").split(b"\0"):
        metadata, path = row.split(b"\t", 1)
        mode, kind, _, nbytes = metadata.split()
        require(mode in (b"100644", b"100755") and kind == b"blob" and _safe_path(path.decode()))
        size += int(nbytes)
        require(size <= 512 * 1024 * 1024, "Archive larger than checkout limit")


def _git(home, work, *args):
    env = {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin",
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "ssh",
        "GIT_LITERAL_PATHSPECS": "1",
        "GIT_SSH_VARIANT": "ssh",
        "GIT_SSH_COMMAND": os.environ["GIT_SSH_COMMAND"],
    }
    objects = home / "readpaper.git"
    if args[0] != "init":
        env.update(
            GIT_DIR=str(objects), GIT_INDEX_FILE=str(work.parent / "index"), GIT_WORK_TREE=str(work)
        )
    flags = (
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "submodule.recurse=false",
        "-c",
        "user.name=PaperFlow Bot",
        "-c",
        "user.email=paperflow-bot@users.noreply.github.com",
        "-c",
        "fetch.fsckObjects=true",
        "-c",
        "commit.gpgSign=false",
        "-c",
        "gc.auto=0",
        "-c",
        "core.autocrlf=false",
    )
    p = subprocess.run(
        ["/usr/bin/git", *flags, *args],
        env=env,
        cwd=work,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=90,
    )
    # Never surface Git diagnostics, local file names, environment or user text.
    if p.returncode:
        raise Failure(
            {
                "fetch": "GitHub fetch failed",
                "ls-remote": "Cannot verify GitHub main",
                "push": "Push failed or main changed. Check the remote before retrying.",
            }.get(args[0], "Local Git preparation failed")
        )
    return p.stdout


def _apply_record(work, record, builder):
    from archive_edit import apply_record

    return apply_record(work, record, builder)


def _main(git):
    fields = git("ls-remote", "--exit-code", "--refs", REMOTE, REF).split()
    require(len(fields) == 2 and fields[1] == REF.encode(), "Cannot verify main")
    return sha(fields[0])


@contextmanager
def repository_lock(home):
    """Both deployed publishers use this inode; keep object pools and worker locks separate."""
    cloud = home == CLOUD_HOME
    path = (HOME if cloud else home) / "repository.lock"
    # The oneshot service can open the shared file on a read-only mount.
    # The MCP service (or provisioning) creates it once; never replace the inode.
    flags = os.O_RDONLY if cloud else os.O_WRONLY | os.O_CREAT
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077,
            "Invalid publisher lock",
        )
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _confirm(git, target):
    """A newer main may already include this exact immutable publication."""
    if _main(git) == target:
        return
    try:
        # Never mix this partial history with the next publisher checkout.
        with tempfile.TemporaryDirectory(prefix="pf-check-") as temp:
            proof = Path(temp)
            work = proof / "empty"
            work.mkdir(mode=0o700)
            _git(proof, work, "init", "--bare", "--template=", str(proof / "readpaper.git"))
            _git(
                proof,
                work,
                "fetch",
                "--depth=8",
                "--filter=tree:0",
                "--no-tags",
                "--no-recurse-submodules",
                REMOTE,
                REF,
            )
            tip = sha(_git(proof, work, "rev-parse", "--verify", "FETCH_HEAD^{commit}"))
            _git(proof, work, "merge-base", "--is-ancestor", target, tip)
    except Failure:
        raise Failure("Main did not include the commit. Verify before retrying.") from None


def push_checked(git, base, target):
    require(_main(git) == base, "GitHub main changed. Retry with the latest archive.")
    try:
        git("push", "--no-follow-tags", REMOTE, f"{target}:{REF}")
    except (Failure, OSError, subprocess.TimeoutExpired):
        # An interruption can arrive after the remote accepted the commit.
        # Verify before retrying; never issue a second push here.
        pass
    _confirm(git, target)


def publish(home, record):
    with repository_lock(home):
        return _publish(home, record)


def _publish(home, record):
    """Reuse only Git objects. Every request gets a clean, isolated tree and index."""
    with tempfile.TemporaryDirectory(prefix="job-", dir=home) as temp:
        work = Path(temp) / "checkout"
        work.mkdir(mode=0o700)

        def git(*args):
            return _git(home, work, *args)

        objects = home / "readpaper.git"
        require(not objects.is_symlink())
        if not objects.exists():
            git("init", "--bare", "--template=", str(objects))
        git("fetch", "--depth=1", "--no-tags", "--no-recurse-submodules", REMOTE, REF)
        base = sha(git("rev-parse", "--verify", "FETCH_HEAD^{commit}"))
        _check_tree(git("ls-tree", "-rlz", base))
        require(
            git("ls-tree", "-rz", base, "--", ".github/workflows/") == REVIEWED_CI,
            "Workflow configuration changed. Review required before publishing.",
        )
        git("read-tree", base)
        git("checkout-index", "-a", "-u")
        try:
            change = _apply_record(work, record, BUILDER)
        except Exception:
            raise Failure(
                "Archive edit or catalog check failed. Review the source record."
            ) from None
        path = change["path"]
        require(
            _safe_path(path)
            and path.startswith("papers/")
            and path.endswith(
                ("/notes/explainer.zh-CN.md", "/notes/dialogue.md", "/notes/paperflow-analysis.md")
            )
        )
        paths = set(change["paths"])
        require(paths <= {path, "catalog.json", "analysis-index.json"})
        require(change["unchanged"] is (not paths))
        require((work / path).is_file() and not (work / path).is_symlink())
        target = base
        if paths:
            require(path in paths)
            for name in paths:
                f = work / name
                require(
                    f.resolve() == f and stat.S_ISREG(f.stat().st_mode) and f.stat().st_nlink == 1
                )
            git("add", "--", *sorted(paths))
        # Refuse edits outside the narrow allow-list, including ignored or untracked output.
        require(
            not git("ls-files", "--others", "-z") and not git("diff-files", "--name-only", "-z")
        )
        staged = git("diff", "--cached", "--no-renames", "--name-only", "-z", base)
        require({p.decode() for p in staged.split(b"\0") if p} == paths)
        if paths:
            tree = sha(git("write-tree"))
            _check_tree(git("ls-tree", "-rlz", tree))
            message = f"PaperFlow: {record['kind']} {record['note_id']} rev {record['revision']}"
            target = sha(git("commit-tree", tree, "-p", base, "-m", message))
            push_checked(git, base, target)
        else:
            _confirm(git, target)
        anchor = change.get("anchor") or ""
        fragment = "#" + quote(anchor.lstrip("#"), safe="-_") if anchor else ""
        return {
            "status": "published",
            "commit": target,
            "url": BLOB + target + "/" + quote(path) + fragment,
        }


def _atomic_write(path, data, mode=0o640):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
            f.close()
            os.replace(tmp, path)
            fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            tmp.unlink(missing_ok=True)


def _stamp(st):
    return f"{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


def _load(path, stamp, note_id, revision):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        require(
            _stamp(info) == stamp
            and stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_size <= MAX_JOB,
            "Invalid spool file",
        )
        body = f.read(MAX_JOB + 1)
        require(len(body) == info.st_size and _stamp(os.fstat(fd)) == stamp, "Spool file changed")
    value = json.loads(body)
    require(
        isinstance(value, dict)
        and value.get("note_id") == note_id
        and type(value.get("revision")) is int
        and value["revision"] == revision
        and value.get("kind") in ("analysis", "discussion"),
        "Invalid spool identity",
    )
    return value


def _read_receipt(path, note_id, revision):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 8192)
        data = json.loads(f.read(8193))
    require(
        isinstance(data, dict)
        and data.get("note_id") == note_id
        and type(data.get("revision")) is int
        and data["revision"] == revision
        and data.get("status") in ("failed", "published")
    )
    if data["status"] == "published":
        require(
            isinstance(data.get("commit"), str) and re.fullmatch("[0-9a-f]{40}", data["commit"])
        )
    else:
        require(isinstance(data.get("_job"), str) and bool(data["_job"]))
    return data


def scan(home=HOME, outbox=OUTBOX):
    """A durable preflight marker turns interrupted attempts into explicit retries."""
    receipts = home / "receipts"
    claims = home / "attempts"
    claims.mkdir(mode=0o700, exist_ok=True)
    queue = sorted((m[1], int(m[2]), p) for p in outbox.iterdir() if (m := JOB.fullmatch(p.name)))
    newest, known, blocked = {}, {}, set()
    for path in receipts.iterdir():
        if not (m := JOB.fullmatch(path.name)):
            continue
        note_id, revision = m[1], int(m[2])
        try:
            old = _read_receipt(path, note_id, revision)
        except (OSError, ValueError, Failure, RecursionError):
            # A damaged receipt could hide a later revision. Keep evidence in
            # place and freeze just that record, never issue a blind re-push.
            blocked.add(note_id)
            continue
        known[path.name] = old
        if old["status"] == "published":
            newest[note_id] = max(newest.get(note_id, 0), revision)
    for note_id, revision, path in queue:
        if note_id in blocked:
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        stamp = _stamp(info)
        receipt, claim = receipts / path.name, claims / path.name
        previous = known.get(path.name)
        if previous and (previous["status"] == "published" or previous.get("_job") == stamp):
            continue
        result = {"note_id": note_id, "revision": revision, "_job": stamp, "status": "failed"}
        try:
            require(revision > newest.get(note_id, 0), "A newer revision is already published")
            require(
                not claim.exists() or json.loads(claim.read_text()) != stamp,
                "Interrupted publication. Verify remote state and retry explicitly.",
            )
            record = _load(path, stamp, note_id, revision)
            _atomic_write(claim, stamp, 0o600)
            result.update(publish(home, record))
            newest[note_id] = revision
        except Failure as exc:
            result["reason"] = str(exc)
        except Exception:
            result["reason"] = "Publication failed. Verify inputs and GitHub availability."
        try:
            _atomic_write(receipt, result)
            if result["status"] == "published":
                (home / "refresh").touch()
        except OSError:
            blocked.add(note_id)
            print("Publication receipt or refresh needs review", flush=True)
            continue
        print("Journal publication", result["status"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    once = parser.parse_args().once
    if not os.geteuid() or not os.environ.get("GIT_SSH_COMMAND"):
        raise SystemExit(
            "Requires the dedicated unprivileged publisher and a configured Git SSH command"
        )
    os.umask(0o077)
    with repository_lock(HOME):
        pass  # Provision and verify the repository lock even when initially idle.
    with (HOME / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            scan()
            if once:
                break
            time.sleep(2)


if __name__ == "__main__":
    main()
