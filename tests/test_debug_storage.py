"""Storage and disk-pressure behavior of the optional request debug log."""

import asyncio
import errno
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx

from local_proxy import debug_storage
from local_proxy.background_debug import BackgroundRequestDebugStore
from local_proxy.core import ProviderRouter, ProxyProvider, UsageStore, create_proxy_app
from local_proxy.debug_storage import GIB
from local_proxy.request_debug import RequestDebugStore
from local_proxy.server import ProxyProfile
from tests.test_background_debug import attempt, session


def retry(capture, index, body):
    return capture.attempt(attempt=index, provider_id=f"provider-{index}",
                           url="https://offline.invalid/v1/responses", headers={}, body=body)


class DebugStorageTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "debug.sqlite3"
        space = mock.patch.object(debug_storage, "free_space", return_value=20 * GIB)
        self.free = space.start()
        self.addCleanup(space.stop)

    def background(self):
        store = BackgroundRequestDebugStore(self.path)
        self.addCleanup(store.close)
        return store

    def test_storage_poll_uses_only_metadata_and_includes_sidecars(self):
        store = self.background()
        with mock.patch.object(store._store, "_open", side_effect=AssertionError("must stay unopened")):
            self.assertFalse(store.storage_status()["can_clear"])
            self.assertFalse(self.path.exists())
            for suffix, length in (("", 500), ("-wal", 200), ("-shm", 100), ("-journal", 25)):
                self.path.with_name(self.path.name + suffix).write_bytes(b"x" * length)
            data = store.storage_status()
            self.assertEqual(data["size_bytes"], 825)
            self.assertTrue(data["last_write_at"])
            self.assertTrue(data["can_clear"])
            self.assertEqual(data["max_body_bytes"], 16 * 1024 * 1024)
            self.assertEqual(data["max_queue_bytes"], 64 * 1024 * 1024)
        for size, expected in ((GIB - 1, "normal"), (GIB, "warning"), (5 * GIB, "high"), (10 * GIB, "critical")):
            with self.subTest(size=size), mock.patch.object(
                Path, "stat", side_effect=[SimpleNamespace(st_size=size, st_mtime=1), *[FileNotFoundError()] * 3]
            ):
                self.assertEqual(debug_storage.file_status(self.path)["size_level"], expected)

    def test_no_automatic_eviction_by_count_or_total_after_restart(self):
        store = RequestDebugStore(self.path)
        with store.write_batch():
            for i in range(1, 303):
                session(store, i).finish(state="succeeded")
        # Cross the old accounting threshold without allocating half a gigabyte.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE debug_requests SET body_bytes=2097152")
        again = RequestDebugStore(self.path)
        session(again, 303).finish(state="succeeded")
        page = again.page(limit=9999)
        self.assertEqual(len(page["items"]), 300)
        self.assertEqual(page["next_offset"], 300)
        last = again.page(offset=page["next_offset"])
        self.assertEqual([item["request_id"] for item in last["items"]], [3, 2, 1])
        self.assertIsNone(last["next_offset"])
        self.assertEqual(again.get(store.run_id + ":1")["state"], "succeeded")

    def test_attempt_reuse_is_request_local_and_preserves_each_response(self):
        store = RequestDebugStore(self.path)
        with store.write_batch():
            first = session(store, 1)
            retry(first, 1, b"original").finish(state="failed")
            retry(first, 1, b"changed")  # Duplicate notification must not alter digest lookup.
            for index in range(2, 54):
                a = retry(first, index, b"changed" if index % 2 == 0 else b"original")
                a.set_response(status_code=400 + index, headers={"trace": str(index)})
                a.response(str(index).encode())
                a.finish(state="failed")
            first.finish(state="failed")
            retry(session(store, 2), 1, b"original")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(request_body), count(request_body_ref) FROM debug_attempts")
                             .fetchone(), (3, 51))
            self.assertEqual(db.execute("SELECT count(*) FROM debug_request_payloads").fetchone()[0], 3)
        page = store.get(first.key)
        self.assertEqual(page["next_attempt_offset"], 50)
        last = store.get(first.key, attempt_offset=50)
        self.assertIsNone(last["next_attempt_offset"])
        for index, row in enumerate((page["attempts"] + last["attempts"])[1:], 2):
            self.assertEqual(row["request_body"]["text"], "changed" if index % 2 == 0 else "original")
            self.assertEqual(row["provider_id"], f"provider-{index}")
            self.assertEqual(row["response_status_code"], 400 + index)
            self.assertEqual(row["response_body"]["text"], str(index))
            self.assertEqual(row["response_headers"]["trace"], str(index))
        with mock.patch("local_proxy.request_debug.ATTEMPT_PAGE_BYTES", 9):
            small = store.get(first.key)
            self.assertEqual(small["next_attempt_offset"], 1)
            self.assertEqual(len(small["attempts"]), 1)

    def test_legacy_attempts_and_finished_timestamps_survive_migration(self):
        old = RequestDebugStore(self.path)
        capture = session(old)
        a = attempt(capture)
        a.finish(state="failed", finished_at=123)
        retry(capture, 2, b"other")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TABLE debug_request_payloads")
            db.execute("ALTER TABLE debug_attempts DROP COLUMN request_body_ref")
        current = RequestDebugStore(self.path)
        rows = current.get(capture.key)["attempts"]
        self.assertEqual(rows[0]["request_body"]["text"], '{"model":"test"}')
        self.assertEqual(rows[0]["finished_at"], 123000)
        self.assertEqual(rows[0]["state"], "failed")
        self.assertEqual(rows[1]["state"], "interrupted")
        self.assertEqual(rows[1]["request_body"]["text"], "other")

    def test_online_clear_reclaims_space_and_discards_old_and_queued_writes(self):
        store = self.background()
        old = session(store, 1)
        old.body(b"a" * 1024 ** 2)
        active = retry(old, 1, b"b" * 1024 ** 2)
        active.response(b"old response")
        active.flush()
        store.drain()
        with store._io_lock:
            queued = session(store, 2)
            queued.body(b"pending")
            cleared = store.clear()
            self.assertGreater(cleared["released_bytes"], 1024 ** 2)
            self.assertFalse(cleared["can_clear"])
            self.assertIsNone(cleared["last_write_at"])
        active.finish(state="succeeded")
        retry(old, 2, b"late").finish(state="failed")
        old.finish(state="succeeded")
        queued.finish(state="failed")
        store.drain()
        self.assertEqual(store.list(), [])
        self.assertEqual(store.status()["pending_bytes"], 0)
        with closing(sqlite3.connect(self.path)) as db:
            for table in ("debug_attempts", "debug_requests", "debug_request_payloads", "debug_body_chunks"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")
        fresh = session(store, 3)
        attempt(fresh).finish(state="succeeded")
        store.drain()
        self.assertEqual([row["request_id"] for row in store.list()], [3])
        self.assertTrue(store.storage_status()["can_clear"])

    def test_restart_distinguishes_empty_schema_from_small_orphaned_log(self):
        first = self.background()
        capture = session(first)
        attempt(capture).finish(state="failed")
        first.close()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM debug_requests")
        second = self.background()
        self.assertTrue(second.storage_status()["can_clear"])
        second.clear()
        second.close()
        third = self.background()
        with mock.patch.object(third._store, "_initialize", side_effect=AssertionError("no migrations")):
            self.assertFalse(third.storage_status()["can_clear"])
            self.assertIsNone(third.storage_status()["last_write_at"])
        session(third, 2).finish(state="succeeded")
        third.drain()
        self.assertTrue(third.storage_status()["can_clear"])

    def test_failed_clear_does_not_invalidate_inflight_or_replace_unrelated_data(self):
        store = self.background()
        active = session(store)
        store.drain()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN")
            db.execute("SELECT * FROM debug_requests").fetchone()
            with self.assertRaises(sqlite3.OperationalError):
                store.clear()
        attempt(active).finish(state="succeeded")
        active.finish(state="succeeded")
        store.drain()
        self.assertEqual(store.get(active.key)["state"], "succeeded")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE unrelated(value INTEGER)")
            db.execute("INSERT INTO unrelated VALUES (42)")
        with self.assertRaises(sqlite3.DatabaseError):
            store.clear()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT value FROM unrelated").fetchone()[0], 42)

    def test_external_file_removal_reinitializes_without_orphans(self):
        store = self.background()
        old = session(store, 1)
        a = attempt(old)
        store.drain()
        self.path.unlink()
        self.assertEqual(store.list(), [])
        self.assertIsNone(store.get(old.key))
        self.assertFalse(self.path.exists())
        a.response(b"late")
        a.finish(state="failed")
        retry(old, 2, b"orphan").finish(state="failed")
        fresh = session(store, 2)
        attempt(fresh).finish(state="succeeded")
        fresh.finish(state="succeeded")
        store.drain()
        self.assertEqual(store.status()["write_failures"], 0)
        self.assertIsNone(store.get(old.key))
        self.assertEqual(store.get(fresh.key)["state"], "succeeded")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT request_key FROM debug_attempts").fetchall(), [(fresh.key,)])
            self.assertEqual(db.execute("SELECT count(*) FROM debug_body_chunks").fetchone()[0], 0)

    def test_space_boundaries_skip_and_recover_only_new_captures(self):
        store = self.background()
        self.free.return_value = 10 * GIB + 1
        self.assertFalse(store.storage_status()["low_space"])
        self.free.return_value = 10 * GIB
        self.assertTrue(store.storage_status()["low_space"])
        self.free.return_value = 5 * GIB
        self.assertFalse(store.storage_status()["paused"])
        old = session(store)
        a = attempt(old)
        store.drain()
        with store._io_lock:
            queued = session(store, 2)
            queued.body(b"pending")
            self.free.return_value -= 1
            data = store.storage_status()
        store.drain()
        self.assertTrue(data["paused"])
        self.assertTrue(data["paused_at"])
        self.assertEqual(data["pause_reason"], "low_space")
        self.assertEqual(data["interrupted_requests"], 1)
        self.assertIsNone(session(store, 3))
        self.free.return_value = 8 * GIB - 1
        held = store.storage_status()
        self.assertTrue(held["paused"])
        self.assertEqual(held["paused_at"], data["paused_at"])
        self.assertEqual(held["skipped_requests"], 2)
        self.assertEqual(held["pending_events"], 0)
        self.free.return_value += 1
        restored = store.storage_status()
        self.assertFalse(restored["paused"])
        self.assertTrue(restored["low_space"])
        a.response(b"late")
        a.finish(state="succeeded")
        old.finish(state="succeeded")
        retry(old, 2, b"late retry")
        session(store, 4).finish(state="succeeded")
        store.drain()
        detail = store.get(old.key)
        self.assertEqual(detail["state"], "incomplete")
        self.assertIn("磁盘", detail["capture_error"])
        self.assertEqual(len(detail["attempts"]), 1)
        self.assertEqual(detail["attempts"][0]["state"], "incomplete")
        self.assertEqual([item["request_id"] for item in store.list()], [4, 1])

    def test_writer_detects_space_without_dashboard_and_recovers_when_idle(self):
        with mock.patch.object(debug_storage, "SPACE_CHECK_SECONDS", 0.03):
            store = self.background()
            self.free.return_value = 0
            s = session(store)
            s.finish(state="succeeded")
            store.drain()
            self.assertTrue(store.status()["paused"])
            self.assertEqual(store.status()["skipped_requests"], 1)
            self.assertFalse(self.path.exists())
            self.free.return_value = 8 * GIB
            with store._condition:
                self.assertTrue(store._condition.wait_for(lambda: not store.status()["paused"], timeout=2))
            session(store, 2).finish(state="succeeded")
            store.drain()
            self.assertEqual(store.list()[0]["request_id"], 2)

    def test_space_check_failure_resumes_only_after_interruption_marker_succeeds(self):
        store = self.background()
        self.free.return_value = None
        self.assertEqual(store.storage_status()["pause_reason"], "unavailable")
        self.assertIsNone(session(store))
        self.free.return_value = 20 * GIB
        with mock.patch.object(store._store, "interrupt_captures", side_effect=sqlite3.OperationalError("busy")):
            self.assertEqual(store.storage_status()["pause_reason"], "write_error")
            self.assertIsNone(session(store, 2))
        self.assertFalse(store.storage_status()["paused"])
        self.assertEqual(store.status()["skipped_requests"], 2)
        self.assertFalse(self.path.exists())

    def test_sqlite_full_rolls_back_and_rechecks_space_before_writing(self):
        store = self.background()
        old = session(store)
        store.drain()
        original = store._store._open

        def constrained_database():
            db = original()
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={pages}")
            return db

        with mock.patch.object(store._store, "_open", side_effect=constrained_database):
            with store._io_lock, store._condition:
                failed = session(store, 2)
                failed.body(b"x" * 1024 ** 2)
            store.drain()
        status = store.status()
        self.assertTrue(status["paused"])
        self.assertEqual(status["pause_reason"], "disk_full")
        self.assertEqual(status["write_failures"], 1)
        self.assertEqual(status["skipped_requests"], 1)
        self.assertIsNone(session(store, 3))
        self.assertTrue(store.storage_status()["paused"])
        with mock.patch.object(store, "_retry_space_at", 0):
            self.assertFalse(store.storage_status()["paused"])
        self.assertEqual(store.get(old.key)["state"], "incomplete")
        self.assertIsNone(store.get(failed.key))
        session(store, 4).finish(state="succeeded")
        store.drain()
        self.assertEqual([item["request_id"] for item in store.list()], [4, 1])
        self.assertTrue(debug_storage.disk_full(OSError(errno.ENOSPC, "full")))
        self.assertFalse(debug_storage.disk_full(sqlite3.OperationalError("busy")))


class DebugControlTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        space = mock.patch.object(debug_storage, "free_space", return_value=20 * GIB)
        self.free = space.start()
        self.addCleanup(space.stop)

    def store(self, service):
        store = BackgroundRequestDebugStore(self.root / f"{service}.db", service_id=service)
        self.addCleanup(store.close)
        return store

    async def test_clear_is_local_confirmed_and_scoped_to_one_service(self):
        stores = {key: self.store(key) for key in ("codex", "claude")}
        for store in stores.values():
            session(store).finish(state="succeeded")
            await asyncio.to_thread(store.drain)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as upstream:
            profiles = [ProxyProfile(service_id=key, service_name=key, router=ProviderRouter(()),
                                     upstream_client=upstream, request_debug_store=store, owns_client=False)
                        for key, store in stores.items()]
            app = create_proxy_app(codex_profile=profiles[0], claude_profile=profiles[1])
            path = "/control/codex/api/request-debug"
            headers = {"X-Local-Proxy-Control": "1"}
            remote = httpx.ASGITransport(app=app, client=("192.168.1.2", 12345))
            async with httpx.AsyncClient(transport=remote, base_url="http://testserver") as client:
                self.assertEqual((await client.get(path + "/storage")).status_code, 403)
                self.assertEqual((await client.post(path + "/clear", headers=headers, json={"confirm": True})).status_code, 403)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                status = await client.get(path + "/storage")
                self.assertEqual(status.status_code, 200)
                self.assertEqual(status.headers["cache-control"], "no-store")
                self.assertTrue(status.json()["can_clear"])
                self.assertNotIn(str(self.root), status.text)
                self.assertNotIn("Authorization", status.text)
                self.assertEqual((await client.post(path + "/clear", json={"confirm": True})).status_code, 403)
                for payload in ({}, {"confirm": "true"}, {"confirm": 1}, {"confirm": False},
                                {"confirm": True, "path": "claude.db"}):
                    result = await client.post(path + "/clear", headers=headers, json=payload)
                    self.assertEqual(result.status_code, 422)
                self.assertEqual(len((await client.get(path)).json()["items"]), 1)
                result = await client.post(path + "/clear", headers=headers, json={"confirm": True})
                self.assertEqual(result.status_code, 200)
                self.assertFalse(result.json()["can_clear"])
                self.assertEqual((await client.get(path)).json()["items"], [])
                self.assertEqual(len((await client.get(path.replace("codex", "claude"))).json()["items"]), 1)

    async def test_standalone_forwarding_usage_and_debug_paging_during_pause_and_clear(self):
        store = self.store("codex")
        usage = UsageStore(self.root / "usage.sqlite3")
        settings = {"full_request_logging_enabled": True}
        raw = b'data: {"type":"response.completed","response":{"status":"completed","model":"gpt-test","usage":{"input_tokens":1,"output_tokens":2,"total_tokens":3}}}\n\n'
        def respond(_):
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=raw)

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as upstream:
            provider = ProxyProvider("test", "Test", "https://offline.invalid", True, api_key="test")
            app = create_proxy_app(ProviderRouter((provider,)), client=upstream, usage_store=usage,
                                   request_debug_store=store, runtime_settings_snapshot=lambda: dict(settings))
            path = "/control/api/request-debug"
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                for number, free in enumerate((4, 7, 8, 15), 1):
                    self.free.return_value = free * GIB
                    self.assertEqual((await client.get(path + "/storage")).json()["paused"], free < 8)
                    response = await client.post("/v1/responses", json={"model": "gpt-test", "input": []})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.content, raw)
                    self.assertEqual(usage.request_history()["total_count"], number)
                await asyncio.to_thread(store.drain)
                first = (await client.get(path + "?limit=1")).json()
                self.assertEqual(first["next_offset"], 1)
                self.assertIsNone(first["retention"])
                last = (await client.get(path + "?limit=1&offset=1")).json()
                self.assertIsNone(last["next_offset"])
                detail = path + "/" + last["items"][0]["debug_id"]
                self.assertEqual((await client.get(detail)).json()["attempts"][0]["response_status_code"], 200)
                self.assertEqual((await client.get(detail + "?attempt_offset=1")).json()["attempts"], [])
                self.assertEqual((await client.get(path + "?offset=-1")).status_code, 422)
                self.assertEqual((await client.get(detail + "?attempt_offset=-1")).status_code, 422)
                status = (await client.get(path + "/storage")).json()
                self.assertEqual(status["skipped_requests"], 2)
                cleared = await client.post(path + "/clear", headers={"X-Local-Proxy-Control": "1"}, json={"confirm": True})
                self.assertEqual(cleared.status_code, 200)
                self.assertEqual((await client.get(detail)).status_code, 404)
                self.assertEqual(usage.request_history()["total_count"], 4)
                self.assertTrue(settings["full_request_logging_enabled"])
