"""Bounded, local reuse of masking decisions. No text or originals on disk."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import tempfile
import time
from collections import OrderedDict
from contextlib import closing, suppress
from pathlib import Path
from typing import Callable


Span = tuple[int, int, str]
MAX_TEXTS = 4096
MAX_SCOPES = 8
MAX_ROWS = 32768
MAX_POSITIONS = 32
TTL = 7 * 86400
# Change when the meaning of a text, field or match changes. A ruleset change
# invalidates decisions without changing the stable labels of existing values.
FORMAT = b"mask-spans-v2"


def _local_key(path: Path) -> bytes:
    """Publish a complete key atomically, including on concurrent first use."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with f:
                f.write(secrets.token_bytes(32))
                f.flush()
                os.fsync(f.fileno())
            with suppress(FileExistsError):
                os.link(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)
    with path.open("rb") as f:
        key = f.read(33)
    if len(key) != 32:
        raise ValueError("invalid local masking key")
    return key


def _mac(key: bytes, data: bytes) -> bytes:
    return hmac.digest(key, data, "sha256")


class TextMemory:
    """One request. Only a known session can reuse a previous text prefix."""

    def __init__(self, key: bytes | None = None, *, persistent: bool = False,
                 rule_signature: bytes = b"", session_scope: bytes | None = None) -> None:
        self._key = key or secrets.token_bytes(32)
        self.scope = _mac(self._key, b"scope")[:16] if key else None
        self.session_scope = session_scope
        self.persistent = persistent
        self.warning = False
        self._prefix = FORMAT + hashlib.sha256(rule_signature).digest()[:16]
        self.previous: dict[bytes, tuple[Span, ...]] = {}
        self.pending: dict[bytes, tuple[Span, ...]] = {}
        self.checked = self.reused = self.leading = 0

    def token(self, value: str) -> str:
        # A value can appear first as a credential and later in free text.
        # Neither the order of discovery nor a field name changes its label.
        tag = _mac(self._key, b"value\0" + value.encode("utf-8", "surrogatepass"))
        return "__MASK_" + tag[:16].hex() + "__"

    def spans(self, text: str, field: str, find: Callable[[], list[Span]]) -> tuple[Span, ...]:
        self.checked += 1
        if self.scope is None or self.checked > MAX_TEXTS:
            return tuple(find())
        # Include the preceding readable texts. A new occurrence after a tool
        # disclosed a credential must not inherit an earlier clean decision.
        field_bytes = field.encode("utf-8", "surrogatepass")
        digest = hmac.new(self._key, b"text\0" + self._prefix, "sha256")
        digest.update(len(field_bytes).to_bytes(4, "big") + field_bytes)
        digest.update(text.encode("utf-8", "surrogatepass"))
        self._prefix = digest.digest()[:16]
        saved = self.previous.get(self._prefix)
        if saved is not None and (not saved or saved[-1][1] <= len(text)):
            self.reused += 1
            if self.leading == self.checked - 1:
                self.leading += 1
            # Keep the prefix as this route saw it, even if a later turn
            # identified another secret. Rebuild mappings from current text.
            return saved
        found = tuple(find())
        if len(found) <= MAX_POSITIONS:
            self.pending[self._prefix] = found
        return found

    def pack(self, fingerprint: bytes, spans: tuple[Span, ...]) -> bytes:
        raw = json.dumps(spans, separators=(",", ":")).encode("ascii")
        return _mac(self._key, b"spans\0" + fingerprint + raw)[:16] + raw

    def unpack(self, fingerprint: bytes, data: bytes, kinds: frozenset[str]) -> tuple[Span, ...] | None:
        if not isinstance(data, bytes) or len(data) > 2048:
            return None
        tag, raw = data[:16], data[16:]
        if not hmac.compare_digest(tag, _mac(self._key, b"spans\0" + fingerprint + raw)[:16]):
            return None
        try:
            spans = tuple((a, b, kind) for a, b, kind in json.loads(raw))
            end = 0
            for a, b, kind in spans:
                if type(a) is not int or type(b) is not int or not end <= a < b or kind not in kinds:
                    return None
                end = b
            return spans if len(spans) <= MAX_POSITIONS else None
        except (TypeError, ValueError):
            return None


class MaskingMemory:
    """Small working set, accessed under the owning MaskingService's lock."""

    def __init__(self, directory: Path, kinds: frozenset[str], rule_signature: bytes = b""):
        self.key_path = directory / "masking.key"
        self.kinds = kinds
        self.rule_signature = rule_signature
        self._key: bytes | None = None
        self._persistent = False
        self._sessions: OrderedDict[bytes, dict[bytes, tuple[float, tuple[Span, ...]]]] = OrderedDict()

    @staticmethod
    def initialize(db: sqlite3.Connection) -> None:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS masking_texts (
                scope BLOB NOT NULL, fingerprint BLOB NOT NULL,
                created REAL NOT NULL, positions BLOB NOT NULL,
                PRIMARY KEY(scope, fingerprint)
            );
            CREATE INDEX IF NOT EXISTS masking_texts_time ON masking_texts(created);
            CREATE INDEX IF NOT EXISTS masking_texts_scope ON masking_texts(scope, created);
        """)

    def begin(self, *, service: str, source: str, session: str, route: tuple[str, ...],
              connect: Callable[[], sqlite3.Connection]) -> TextMemory:
        if not session or not route:
            return TextMemory()
        if self._key is None:
            try:
                self._key = _local_key(self.key_path)
                self._persistent = True
            except (OSError, ValueError):
                self._key = secrets.token_bytes(32)
        session_key = _mac(self._key, json.dumps([service, source, session]).encode("ascii"))
        namespace = json.dumps(sorted(set(route))).encode("ascii")
        memory = TextMemory(_mac(session_key, namespace), persistent=self._persistent,
                            rule_signature=self.rule_signature, session_scope=session_key[:16])
        memory.warning = not self._persistent
        scope = memory.scope
        now = time.time()
        cutoff = now - TTL
        if scope not in self._sessions:
            entries = {}
            if self._persistent:
                try:
                    with closing(connect()) as db:
                        rows = db.execute(
                            "SELECT fingerprint, created, positions FROM masking_texts "
                            "WHERE scope=? AND created>=? ORDER BY created DESC, rowid DESC LIMIT ?",
                            (scope, cutoff, MAX_TEXTS),
                        ).fetchall()
                    for fingerprint, created, data in reversed(rows):
                        if (not isinstance(fingerprint, bytes) or len(fingerprint) != 16
                                or not isinstance(created, (int, float)) or created > now):
                            memory.warning = True
                            continue
                        spans = memory.unpack(fingerprint, data, self.kinds)
                        if spans is not None:
                            entries[fingerprint] = (created, spans)
                        else:
                            memory.warning = True
                except (sqlite3.Error, OSError, ValueError, TypeError):
                    memory.warning = True
            self._sessions[scope] = entries
            if len(self._sessions) > MAX_SCOPES:
                self._sessions.popitem(last=False)
        self._sessions.move_to_end(scope)
        memory.previous = {k: v for k, (t, v) in self._sessions[scope].items() if t >= cutoff}
        return memory

    def save(self, db: sqlite3.Connection, memory: TextMemory) -> None:
        """Called once with the report transaction, never once per message."""
        if not memory.pending:
            return
        now = time.time()
        entries = self._sessions.get(memory.scope)
        if entries is not None:
            entries.update((k, (now, spans)) for k, spans in memory.pending.items())
            if len(entries) > MAX_TEXTS:
                self._sessions[memory.scope] = dict(list(entries.items())[-MAX_TEXTS:])
        if memory.persistent:
            db.executemany(
                "INSERT OR REPLACE INTO masking_texts VALUES(?,?,?,?)",
                ((memory.scope, k, now, memory.pack(k, spans)) for k, spans in memory.pending.items()),
            )
            db.execute("DELETE FROM masking_texts WHERE created < ?", (now - TTL,))
            excess = db.execute("SELECT COUNT(*) FROM masking_texts").fetchone()[0] - MAX_ROWS
            if excess > 0:
                db.execute("DELETE FROM masking_texts WHERE rowid IN "
                           "(SELECT rowid FROM masking_texts ORDER BY created LIMIT ?)", (excess,))
