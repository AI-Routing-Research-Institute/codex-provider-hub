"""Correct the two resume counters of an idle local Codex rollout, or leave it alone."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from local_proxy.codex_session_tokens import _THREAD, _rollout
from local_proxy.codex_sessions import codex_home
from local_proxy.protocols.responses_compaction import CompactionAdjustment, response_hash


_MAX_FILE = 256 * 1024 * 1024
_MAX_LINE = 16 * 1024 * 1024


def _try_exclusive(file: BinaryIO) -> None:
    # Same nonblocking primitives as Rust File::try_lock. Closing releases the lock.
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        lock = ctypes.WinDLL("kernel32", use_last_error=True).LockFileEx
        lock.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                         wintypes.DWORD, ctypes.c_void_p)
        lock.restype = wintypes.BOOL
        # LOCKFILE_FAIL_IMMEDIATELY | LOCKFILE_EXCLUSIVE_LOCK, zeroed OVERLAPPED.
        if not lock(msvcrt.get_osfhandle(file.fileno()), 3, 0, 0xFFFFFFFF, 0xFFFFFFFF,
                    ctypes.create_string_buffer(32)):
            error = ctypes.get_last_error()
            if error == 33:  # ERROR_LOCK_VIOLATION
                raise BlockingIOError
            raise ctypes.WinError(error)
    elif os.name == "posix":
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        raise ValueError("unsupported lock primitive")


@contextmanager
def _idle_thread(home: Path, thread: str):
    # Mirror WriterLockCoordinator::try_acquire_for_publication. Exclusive home
    # coordination prevents any new writer opening a thread lock during publication.
    directory = home / "thread-writer-locks"
    coordination = directory / ".coordination.lock"
    if not coordination.is_file() or coordination.resolve() != coordination:
        raise ValueError("unknown writer protocol")
    with coordination.open("r+b") as guard:
        _try_exclusive(guard)
        writer = directory / f"{thread}.lock"
        if writer.is_symlink() or writer.resolve() != writer:
            raise ValueError("unsafe lock path")
        try:
            handle = writer.open("r+b")
        except FileNotFoundError:
            pass  # Codex removes the thread lock on normal shutdown.
        else:
            with handle:
                _try_exclusive(handle)
        yield


def _unique_object(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("ambiguous JSON")
    return result


def _counters(usage: dict) -> tuple[int, int, int]:
    incoming, outgoing, total = usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]
    if not all(type(n) is int and 0 <= n < 2**53 for n in (incoming, outgoing, total)):
        raise ValueError("invalid counters")
    return incoming, outgoing, total


@dataclass(frozen=True)
class _Counter:
    position: int
    key: str
    values: tuple[int, int, int]


def _locate(stream: BinaryIO, thread: str, evidence: list[CompactionAdjustment]) -> list[_Counter]:
    expected = {entry.response_hash: entry for entry in evidence}
    if not expected or len(expected) != len(evidence) or any(
        not re.fullmatch(r"[0-9a-f]{64}", item.response_hash)
        or any(type(n) is not int or n < 0 for n in (item.input_tokens, item.output_tokens, item.delta))
        or item.delta == 0 for item in evidence
    ):
        raise ValueError("ambiguous signals")
    seen = set()
    last_signal = -1
    ordinary = independent = None
    while True:
        start = stream.tell()
        line = stream.readline(_MAX_LINE + 1)
        if not line:
            break
        if not line.endswith(b"\n") or len(line) > _MAX_LINE or stream.tell() > _MAX_FILE:
            raise ValueError("incomplete or oversized rollout")
        item = json.loads(line, object_pairs_hook=_unique_object)
        kind, payload = item["type"], item["payload"]
        if start == 0:
            if (kind != "session_meta" or payload["id"] != thread
                    or any(payload.get(k) for k in ("history_base", "forked_from_id", "attached_thread",
                                                    "parent_thread_id", "forked_from_thread_id"))):
                raise ValueError("unverified history")
        elif kind == "session_meta" or (kind == "event_msg" and payload["type"] == "thread_rolled_back"):
            raise ValueError("ambiguous history")
        elif kind == "event_msg" and payload["type"] == "token_count":
            if payload.get("info") is not None:
                values = _counters(payload["info"]["total_token_usage"])
                ordinary = _Counter(start, "total_token_usage", values)
        elif kind in ("token_usage_record", "compacted"):
            # An empty compaction snapshot also supersedes the prior record.
            record = payload if kind == "token_usage_record" else payload.get("latest_token_usage_record")
            independent = None
            if record is None:
                continue
            if record["thread_id"] != thread:
                raise ValueError("foreign record")
            values = _counters(record["thread_token_usage"])
            independent = _Counter(start, "thread_token_usage", values)
            digest = response_hash(record.get("response_id"))
            if digest in expected:
                entry = expected[digest]
                raised = entry.input_tokens + entry.output_tokens + entry.delta
                if _counters(record["usage"]) != (entry.input_tokens, entry.output_tokens, raised):
                    raise ValueError("response does not match")
                # Compacted can repeat the preceding record, never charge it twice.
                if kind == "token_usage_record":
                    if digest in seen:
                        raise ValueError("duplicate response")
                    seen.add(digest)
                    last_signal = start
    if (not ordinary or not independent or ordinary.values != independent.values
            or seen != expected.keys() or ordinary.position <= last_signal):
        raise ValueError("unconfirmed counters")
    incoming, outgoing, logged = ordinary.values
    if logged == incoming + outgoing:
        return []  # Already reconciled, including a restart between publication and status update.
    if logged - sum(item.delta for item in evidence) != incoming + outgoing:
        raise ValueError("unexplained discrepancy")
    return sorted((ordinary, independent), key=lambda counter: counter.position)


def _edit(stream: BinaryIO, counter: _Counter) -> tuple[int, bytes]:
    """Return a byte edit verified against the exact JSON object Codex restores."""
    stream.seek(counter.position)
    line = stream.readline(_MAX_LINE + 1)
    item = json.loads(line, object_pairs_hook=_unique_object)
    payload = item["payload"]
    if item["type"] == "event_msg":
        payload = payload["info"]
    elif item["type"] == "compacted":
        payload = payload["latest_token_usage_record"]
    usage = payload[counter.key]
    incoming, outgoing, total = counter.values
    if _counters(usage) != counter.values:
        raise ValueError("counter changed")
    pattern = rb'"' + counter.key.encode() + rb'"\s*:\s*\{[^{}]*?"total_tokens"\s*:\s*(\d+)'
    match, = re.finditer(pattern, line)
    start, end = match.span(1)
    # Keep every rollout byte offset valid for Codex's history indexes.
    replacement = str(incoming + outgoing).encode().rjust(end - start)
    usage["total_tokens"] = incoming + outgoing
    if (match[1] != str(total).encode() or len(replacement) != end - start
            or json.loads(line[:start] + replacement + line[end:]) != item):
        raise ValueError("unsafe edit")
    return counter.position + start, replacement


def _revision(path: Path) -> tuple:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_FILE
            or not info.st_mode & stat.S_IWUSR):
        raise ValueError("unsupported file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _prepare(source: BinaryIO, target: Path, edits: list[tuple[int, bytes]]) -> None:
    # Copy in bounded blocks, substituting only the validated digit spans.
    source.seek(0)
    digest = hashlib.sha256()
    with target.open("xb") as output:
        if os.name == "posix":
            os.fchmod(output.fileno(), stat.S_IMODE(os.fstat(source.fileno()).st_mode) & 0o777)
        for position, replacement in [*edits, (os.fstat(source.fileno()).st_size, b"")]:
            if not source.tell() <= position <= _MAX_FILE:
                raise ValueError("invalid file position")
            while source.tell() < position:
                block = source.read(min(position - source.tell(), 1024 * 1024))
                if not block:
                    raise BlockingIOError
                digest.update(block)
                output.write(block)
            source.seek(len(replacement), os.SEEK_CUR)
            digest.update(replacement)
            output.write(replacement)
        output.flush()
        os.fsync(output.fileno())
    with target.open("rb") as check:
        if hashlib.file_digest(check, "sha256").digest() != digest.digest():
            raise OSError("copy verification failed")


def _publish(path: Path, target: Path, backup: Path, edits: list[tuple[int, bytes]]) -> None:
    # Keep a temporary hard link to the original until read-back succeeds.
    prepared = target.stat()
    os.link(path, backup)
    try:
        os.replace(target, path)
    except OSError:
        backup.unlink()
        raise
    try:
        with path.open("rb") as check:
            current = os.fstat(check.fileno())
            if (not os.path.samestat(current, prepared) or current.st_size != prepared.st_size
                    or current.st_mtime_ns != prepared.st_mtime_ns):
                raise OSError("unexpected replacement")
            for offset, value in edits:
                check.seek(offset)
                if check.read(len(value)) != value:
                    raise OSError("replacement verification failed")
    except OSError:
        os.replace(backup, path)
        raise
    backup.unlink()


def repair_rollout(thread: str, evidence: list[CompactionAdjustment]) -> str:
    """The sole write path. Unknown formats and missing evidence are terminal skips."""
    try:
        if not _THREAD.fullmatch(thread):
            return "skipped"
        home = codex_home().resolve(strict=True)
        path = _rollout(home, thread, for_repair=True)
        if path is None:
            return "skipped"
        with _idle_thread(home, thread):
            original = _revision(path)

        # Keep potentially expensive transcript I/O outside the coordination lock.
        directory = Path(tempfile.mkdtemp(dir=path.parent, prefix=".token-repair-"))
        target = directory / "rollout.tmp"
        backup = directory / "rollout.original"
        try:
            with path.open("rb") as source:
                counters = _locate(source, thread, evidence)
                if not counters:
                    return "unneeded"
                edits = [_edit(source, counter) for counter in counters]
                _prepare(source, target, edits)
            prepared = _revision(target)
            if prepared[2] != original[2]:
                return "pending"
            with _idle_thread(home, thread):
                if (_revision(path) != original or _revision(target) != prepared
                        or _rollout(home, thread, for_repair=True) != path):
                    return "pending"
                _publish(path, target, backup, edits)
        finally:
            target.unlink(missing_ok=True)
            # If even rollback failed, keep the only remaining original.
            if not backup.exists():
                directory.rmdir()
        return "succeeded"
    except BlockingIOError:
        return "pending"
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return "skipped"
    except OSError:
        return "failed"
