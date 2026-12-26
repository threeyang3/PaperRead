"""One owner's private, append-only PaperFlow journal. The caller authenticates the owner."""

from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from uuid import uuid4
from zoneinfo import ZoneInfo

MAX_INPUT = 24_000
MAX_NOTE = 200_000
MAX_BYTES = 128 * 1024 * 1024
MAX_ROWS = 25_000
MAX_VERSIONS = 2_000
TZ = ZoneInfo("Asia/Shanghai")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS journal (
    seq INTEGER PRIMARY KEY,
    note_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    request_id TEXT NOT NULL UNIQUE,
    request_hash TEXT NOT NULL,
    paper_uid TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('analysis', 'discussion')),
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    question TEXT NOT NULL,
    source_entry_id TEXT NOT NULL,
    source_revision TEXT NOT NULL,
    model TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('create', 'append', 'replace', 'restore')),
    restored_from INTEGER,
    created_at TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    UNIQUE(note_id, revision)
);
CREATE TRIGGER IF NOT EXISTS history_update BEFORE UPDATE ON journal
BEGIN SELECT RAISE(ABORT, 'immutable'); END;
CREATE TRIGGER IF NOT EXISTS history_delete BEFORE DELETE ON journal
BEGIN SELECT RAISE(ABORT, 'immutable'); END;
"""
_META = ("note_id", "revision", "paper_uid", "kind", "mode", "created_at", "restored_from")
_DETAILS = ("title", "question", "source_entry_id", "source_revision", "model")


def _string(s, max_len, *, required=False):
    if (
        not isinstance(s, str)
        or len(s) > max_len
        or "\0" in s
        or (required and not s.strip())
        or re.search(r"[\ud800-\udfff]", s)
    ):
        raise ValueError("Invalid text or field length")


def _number(i, lo, hi):
    if type(i) is not int or not lo <= i <= hi:
        raise ValueError("Integer outside allowed range")


def _id(note_id):
    if not isinstance(note_id, str) or not re.fullmatch("[0-9a-f]{32}", note_id):
        raise ValueError("Invalid note ID")


def _fingerprint(request_id, *values):
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", request_id):
        raise ValueError("Invalid request ID")
    payload = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def _receipt(row, replayed):
    return {**{k: row[k] for k in _META}, "chars": len(row["text"]), "replayed": replayed}


def _find(db, note_id, revision=None):
    row = db.execute(
        "SELECT * FROM journal WHERE note_id=? AND (? IS NULL OR revision=?) "
        "ORDER BY revision DESC LIMIT 1",
        (note_id, revision, revision),
    ).fetchone()
    if row is None:
        raise ValueError("Unknown note or revision")
    return row


def _retry(db, request_id, fingerprint):
    row = db.execute("SELECT * FROM journal WHERE request_id=?", (request_id,)).fetchone()
    if row is not None:
        if row["request_hash"] != fingerprint:
            raise ValueError("Request ID was already used with different parameters")
        return _receipt(row, True)


def _insert(db, request_id, fingerprint, **row):
    row.update(
        request_id=request_id,
        request_hash=fingerprint,
        created_at=datetime.now(TZ).isoformat(timespec="microseconds"),
    )
    size = len(json.dumps(row, ensure_ascii=False).encode())
    rows, used = db.execute("SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM journal").fetchone()
    if rows >= MAX_ROWS or used + size > MAX_BYTES or row["revision"] > MAX_VERSIONS:
        raise ValueError("Journal quota exceeded")
    db.execute(
        """INSERT INTO journal
           (note_id, revision, request_id, request_hash, paper_uid, kind, title, text, question,
            source_entry_id, source_revision, model, mode, restored_from, created_at, size_bytes)
           VALUES (:note_id, :revision, :request_id, :request_hash, :paper_uid, :kind, :title,
                   :text, :question, :source_entry_id, :source_revision, :model, :mode,
                   :restored_from, :created_at, :size_bytes)""",
        {**row, "size_bytes": size},
    )
    return _receipt(row, False)


def _page(db, sql, params, offset, limit):
    _number(offset, 0, MAX_ROWS)
    _number(limit, 1, 30)
    total = db.execute("SELECT COUNT(*) " + sql, params).fetchone()[0]
    fields = ", ".join(_META)
    rows = db.execute(
        f"SELECT {fields}, title, length(text) AS chars, substr(text, 1, 180) AS snippet "
        + sql
        + " ORDER BY seq DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    items = [dict(r) for r in rows]
    end = offset + len(items)
    return {"items": items, "total": total, "next_offset": end if end < total else None}


class NotesStore:
    """One database per owner. No request supplies a SQL expression or filesystem path."""

    def __init__(self, path: Path, *, read_only=False):
        self.path = Path(path)
        self.read_only = read_only
        try:
            flags = os.O_RDONLY if read_only else os.O_RDWR | os.O_CREAT
            fd = os.open(self.path, flags | os.O_NOFOLLOW, 0o600)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Unsafe journal path")
                if not read_only and stat.S_IMODE(info.st_mode) != 0o600:
                    os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
            with self._transaction(write=not read_only) as db:
                if read_only:
                    db.execute("SELECT seq FROM journal LIMIT 0")
                else:
                    db.executescript(_SCHEMA)
        except OSError:
            raise ValueError("Cannot open journal") from None

    @contextmanager
    def _transaction(self, *, write=False):
        if write and self.read_only:
            raise ValueError("Journal is read-only")
        try:
            # A writer may commit new revisions between calls. Do not use immutable=1.
            source = self.path.absolute().as_uri() + "?mode=ro" if self.read_only else self.path
            db = sqlite3.connect(source, uri=self.read_only, isolation_level=None, timeout=8)
            try:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
                db.commit()
            finally:
                db.close()  # An unsuccessful transaction is rolled back.
        except sqlite3.Error:
            raise ValueError("Journal temporarily unavailable") from None

    def save(
        self,
        paper_uid: str,
        kind: str,
        title: str,
        text: str,
        request_id: str,
        *,
        question: str = "",
        source_entry_id: str = "",
        source_revision: str = "",
        model: str = "",
    ) -> dict:
        _string(paper_uid, 256, required=True)
        if kind not in ("analysis", "discussion"):
            raise ValueError("Invalid note kind")
        _string(title, 240, required=True)
        _string(text, MAX_INPUT, required=True)
        _string(question, 4000)
        _string(source_entry_id, 256)
        _string(source_revision, 128)
        _string(model, 128)
        fp = _fingerprint(
            request_id,
            "create",
            paper_uid,
            kind,
            title,
            text,
            question,
            source_entry_id,
            source_revision,
            model,
        )
        with self._transaction(write=True) as db:
            return _retry(db, request_id, fp) or _insert(
                db,
                request_id,
                fp,
                note_id=uuid4().hex,
                revision=1,
                mode="create",
                paper_uid=paper_uid,
                kind=kind,
                title=title,
                text=text,
                question=question,
                source_entry_id=source_entry_id,
                source_revision=source_revision,
                model=model,
                restored_from=None,
            )

    def edit(
        self,
        note_id: str,
        expected_revision: int,
        mode: str,
        text: str,
        request_id: str,
        *,
        title: str | None = None,
        question: str | None = None,
        restore_revision: int | None = None,
    ) -> dict:
        _id(note_id)
        _number(expected_revision, 1, MAX_VERSIONS)
        if mode not in ("append", "replace", "restore"):
            raise ValueError("Invalid edit mode")
        _string(text, MAX_INPUT, required=mode != "restore")
        if title is not None:
            _string(title, 240, required=True)
        if question is not None:
            _string(question, 4000)
        if mode == "restore":
            _number(restore_revision, 1, expected_revision - 1)
            if text or title is not None or question is not None:
                raise ValueError("Restore only accepts an earlier revision")
        elif restore_revision is not None:
            raise ValueError("Unexpected restore revision")
        fp = _fingerprint(
            request_id, mode, note_id, expected_revision, text, title, question, restore_revision
        )
        with self._transaction(write=True) as db:
            # A retry must still work after later successful revisions.
            if replay := _retry(db, request_id, fp):
                return replay
            current = _find(db, note_id)
            if current["revision"] != expected_revision:
                raise ValueError("Revision conflict. Read the current version before editing.")
            base = _find(db, note_id, restore_revision) if mode == "restore" else current
            content = base["text"] + text if mode != "replace" else text
            _string(content, MAX_NOTE, required=True)
            return _insert(
                db,
                request_id,
                fp,
                note_id=note_id,
                revision=expected_revision + 1,
                mode=mode,
                paper_uid=base["paper_uid"],
                kind=base["kind"],
                source_entry_id=base["source_entry_id"],
                source_revision=base["source_revision"],
                model=base["model"],
                text=content,
                title=base["title"] if title is None else title,
                question=base["question"] if question is None else question,
                restored_from=restore_revision,
            )

    def get(self, note_id: str, revision: int | None = None, offset: int = 0, limit: int = 6000) -> dict:
        _id(note_id)
        if revision is not None:
            _number(revision, 1, MAX_VERSIONS)
        _number(limit, 1, MAX_INPUT)
        with self._transaction() as db:
            row = _find(db, note_id, revision)
            text = row["text"]
            _number(offset, 0, len(text))
            end = offset + limit
            return {
                **{k: row[k] for k in (*_META, *_DETAILS)},
                "chars": len(text),
                "text": text[offset:end],
                "offset": offset,
                "next_offset": end if end < len(text) else None,
            }

    def search(self, paper_uid: str = "", query: str = "", offset: int = 0, limit: int = 10) -> dict:
        _string(paper_uid, 256)
        _string(query, 256)
        sql = """FROM journal WHERE seq IN (SELECT MAX(seq) FROM journal GROUP BY note_id)
                 AND (? = '' OR paper_uid = ?) AND (? = '' OR instr(lower(title), lower(?))
                 OR instr(lower(question), lower(?)) OR instr(lower(text), lower(?)))"""
        with self._transaction() as db:
            return _page(db, sql, (paper_uid, paper_uid, query, query, query, query), offset, limit)

    def history(self, note_id: str, offset: int = 0, limit: int = 10) -> dict:
        _id(note_id)
        with self._transaction() as db:
            _find(db, note_id)
            return _page(db, "FROM journal WHERE note_id=?", (note_id,), offset, limit)

    def revision_record(self, note_id: str, revision: int | None = None) -> dict:
        """Internal full version, with no pagination or request credentials."""
        _id(note_id)
        if revision is not None:
            _number(revision, 1, MAX_VERSIONS)
        with self._transaction() as db:
            row = _find(db, note_id, revision)
            return {k: row[k] for k in (*_META, *_DETAILS, "text")}

    def submitted_record(self, request_id: str) -> dict | None:
        """Recover a committed version across process restarts and lost acknowledgements."""
        _fingerprint(request_id)
        with self._transaction() as db:
            row = db.execute("SELECT * FROM journal WHERE request_id=?", (request_id,)).fetchone()
            if row is not None:
                return {k: row[k] for k in (*_META, *_DETAILS, "text")}

    def export(self) -> dict:
        """Deterministic internal backup. Not an MCP tool or a public export."""
        with self._transaction() as db:
            fields = ", ".join((*_META, *_DETAILS, "text", "request_id"))
            rows = db.execute(f"SELECT {fields} FROM journal ORDER BY seq")
            return {"schema_version": 1, "revisions": [dict(row) for row in rows]}
