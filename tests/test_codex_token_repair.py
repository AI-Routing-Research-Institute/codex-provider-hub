import asyncio
import json
import os
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest import mock

import httpx

from local_proxy import codex_rollout_repair as rollout
from local_proxy import codex_token_repair as queue
from local_proxy.core import REQUEST_HISTORY_HOURS, ProviderRouter, ProxyProvider, TokenUsage, UsageStore, create_proxy_app
from local_proxy.protocols.responses_compaction import CompactionAdjustment, CompactionSignal, response_hash
from local_proxy.server import ProxyProfile
from tests.test_codex_session_tokens import OTHER, THREAD, count, line


RETENTION = REQUEST_HISTORY_HOURS * 3600
FIRST = CompactionAdjustment(response_hash("resp-1"), 504, 20, 244276)
SECOND = CompactionAdjustment(response_hash("resp-2"), 504, 20, 400)
META = line("session_meta", id=THREAD, instructions="私有内容")
TOTAL = 245848


def record(response="resp-1", *, logged=244800, actual=524, output=20, raised=244800, thread=THREAD):
    values = {"input_tokens": actual - output, "output_tokens": output, "total_tokens": logged}
    return {
        "thread_id": thread, "response_id": response,
        "usage": {"input_tokens": 504, "output_tokens": 20, "total_tokens": raised},
        "turn_token_usage": dict(values), "thread_token_usage": values,
    }


def history():
    return (META + line("token_usage_record", **record()) + count(504, 20, 244800)
            + line("compacted", latest_token_usage_record=record())
            + line("response_item", text='私有内容 "total_tokens":245848')
            + line("token_usage_record", **record("last", logged=TOTAL, actual=1572, output=72, raised=524))
            + count() + line("event_msg", type="token_count", info=None))


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home)}))
        self.locks = self.home / "thread-writer-locks"
        self.locks.mkdir()
        self.coord = self.locks / ".coordination.lock"
        self.coord.touch()
        self.path = self.home / "sessions" / f"rollout-2026-12-29T10-30-00-{THREAD}.jsonl"
        self.path.parent.mkdir()
        self.path.write_bytes(history())
        self.index = self.home / "state_5.sqlite"
        with closing(sqlite3.connect(self.index)) as db, db:
            db.execute("CREATE TABLE threads(id TEXT PRIMARY KEY, rollout_path TEXT, tokens_used INTEGER)")
            db.execute("INSERT INTO threads VALUES (?,?,?)", (THREAD, str(self.path), TOTAL))

    def repair(self):
        return rollout.repair_rollout(THREAD, [FIRST])

    def test_only_two_effective_fields_change_and_byte_offsets_survive(self):
        before = self.path.read_bytes()
        expected = before.replace(
            b'"thread_token_usage": {"input_tokens": 1500, "output_tokens": 72, "total_tokens": 245848',
            b'"thread_token_usage": {"input_tokens": 1500, "output_tokens": 72, "total_tokens":   1572',
        ).replace(b'"total_tokens": 245848, "cached_input_tokens"', b'"total_tokens":   1572, "cached_input_tokens"')
        index = self.index.read_bytes()
        self.assertEqual(self.repair(), "succeeded")
        self.assertEqual(self.path.read_bytes(), expected)
        self.assertEqual(len(before), len(expected))
        self.assertEqual(self.repair(), "unneeded")
        self.assertEqual(self.path.read_bytes(), expected)
        self.assertEqual(self.index.read_bytes(), index)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_compacted_snapshot_is_authoritative_even_when_empty(self):
        old = META + line("token_usage_record", **record()) + count(504, 20, 244800)
        self.path.write_bytes(old + line("compacted", latest_token_usage_record=record()) + count(504, 20, 244800))
        self.assertEqual(self.repair(), "succeeded")
        self.assertTrue(self.path.read_bytes().startswith(old))
        snapshot, regular = [json.loads(row)["payload"] for row in self.path.read_bytes().splitlines()[-2:]]
        independent = snapshot["latest_token_usage_record"]
        self.assertEqual(independent["thread_token_usage"]["total_tokens"], 524)
        self.assertEqual(independent["turn_token_usage"]["total_tokens"], 244800)
        self.assertEqual(regular["info"]["total_token_usage"]["total_tokens"], 524)
        for empty in ({}, {"latest_token_usage_record": None}):
            source = old + line("compacted", **empty)
            self.path.write_bytes(source)
            self.assertEqual(self.repair(), "skipped")
            self.assertEqual(self.path.read_bytes(), source)

    def test_multiple_signals_are_deducted_once_and_only_when_all_are_proven(self):
        source = (META + line("token_usage_record", **record()) + count(504, 20, 244800)
                  + line("token_usage_record", **record("resp-2", logged=245724, actual=1048, raised=924))
                  + count(1028, 20, 245724))
        self.path.write_bytes(source)
        for signals in ([], [FIRST], [SECOND], [FIRST, FIRST], [FIRST, SECOND, SECOND]):
            self.assertEqual(rollout.repair_rollout(THREAD, signals), "skipped")
            self.assertEqual(self.path.read_bytes(), source)
        self.assertEqual(rollout.repair_rollout(THREAD, [FIRST, SECOND]), "succeeded")
        after = self.path.read_bytes()
        self.assertEqual(after.count(b'"total_tokens":   1048'), 2)
        self.assertEqual(rollout.repair_rollout(THREAD, [FIRST, SECOND]), "unneeded")
        self.assertEqual(after, self.path.read_bytes())

    def test_unsafe_or_unrelated_history_never_writes(self):
        original = history()
        for invalid in (
            original.replace(META, line("session_meta", id=OTHER)),
            original.replace(META, line("session_meta", id=THREAD, history_base={"thread_id": OTHER})),
            original.replace(META, line("session_meta", id=THREAD, forked_from_id=OTHER)),
            original + META,
            original.replace(b"resp-1", b"unknown"),
            original.replace(line("token_usage_record", **record()), b""),
            META + count(504, 20, 244800) + line("token_usage_record", **record()),
            original.replace(b'"total_tokens": 244800', b'"total_tokens": 244799', 1),
            original.replace(b'"total_tokens": 245848', b'"total_tokens": 245849'),
            original.replace(b'"input_tokens": 1500', b'"input_tokens": true'),
            original.replace(b'"input_tokens": 1500', b'"input_tokens": 1501'),
            original + count(total=245847),
            original + line("token_usage_record", **record(thread=OTHER)),
            original + line("token_usage_record", **record()),
            original + line("event_msg", type="thread_rolled_back"),
            original.replace(b'"input_tokens": 1500', b'"input_tokens": 1, "input_tokens": 1500'),
            original + b"{", original + b"\xff\n", original.rstrip(), META + count(),
        ):
            with self.subTest(length=len(invalid)):
                self.path.write_bytes(invalid)
                with mock.patch.object(rollout, "_publish") as publish:
                    self.assertEqual(self.repair(), "skipped")
                    publish.assert_not_called()
                self.assertEqual(self.path.read_bytes(), invalid)

    def test_nonblocking_native_locks_and_unknown_lock_protocol(self):
        for lock in (self.coord, self.locks / f"{THREAD}.lock"):
            with lock.open("a+b") as owner, mock.patch.object(rollout, "_locate") as scan:
                rollout._try_exclusive(owner)
                self.assertEqual(self.repair(), "pending")
                scan.assert_not_called()
                self.assertEqual(self.path.read_bytes(), history())
        self.coord.unlink()
        self.assertEqual(self.repair(), "skipped")
        self.assertFalse(self.coord.exists())
        self.coord.touch()
        self.assertEqual(self.repair(), "succeeded")  # an unlocked leftover is harmless

    def test_changed_source_or_new_writer_before_publication_preserves_latest_bytes(self):
        prepare = rollout._prepare
        for busy in (False, True):
            with (self.locks / f"{THREAD}.lock").open("a+b") as writer:
                def interrupt(*args):
                    prepare(*args)
                    if busy:
                        rollout._try_exclusive(writer)
                    else:
                        with self.path.open("ab") as stream:
                            stream.write(line("event_msg", type="task_complete"))
                self.path.write_bytes(history())
                with mock.patch.object(rollout, "_prepare", side_effect=interrupt):
                    self.assertEqual(self.repair(), "pending")
                extra = b"" if busy else line("event_msg", type="task_complete")
                self.assertEqual(self.path.read_bytes(), history() + extra)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_io_errors_and_failed_readback_preserve_original(self):
        for function in ("fsync", "link", "replace"):
            with mock.patch.object(os, function, side_effect=OSError("simulated")):
                self.assertEqual(self.repair(), "failed")
            self.assertEqual(self.path.read_bytes(), history())
            self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        replace = os.replace
        def bad_copy(src, dst):
            replace(src, dst)
            if Path(src).suffix == ".tmp":
                Path(dst).write_bytes(b"wrong content")
        with mock.patch.object(os, "replace", side_effect=bad_copy):
            self.assertEqual(self.repair(), "failed")
        self.assertEqual(self.path.read_bytes(), history())
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_failed_rollback_keeps_original_in_private_directory(self):
        replace = os.replace

        def interrupt(src, dst):
            if Path(src).suffix == ".original":
                raise OSError("rollback unavailable")
            replace(src, dst)
            Path(dst).write_bytes(b"wrong content")

        with mock.patch.object(os, "replace", side_effect=interrupt):
            self.assertEqual(self.repair(), "failed")
        backup, = self.path.parent.glob(".token-repair-*/rollout.original")
        self.assertEqual(backup.read_bytes(), history())
        self.assertEqual(list(backup.parent.iterdir()), [backup])

    def test_parent_thread_unsupported_size_and_fallback_database_are_read_only(self):
        with mock.patch.object(rollout, "_MAX_FILE", 20):
            self.assertEqual(self.repair(), "skipped")
        with mock.patch.object(rollout, "_MAX_LINE", 32):
            self.assertEqual(self.repair(), "skipped")
        newer = self.home / "state_6.sqlite"
        newer.write_bytes(b"broken")
        self.assertEqual(self.repair(), "skipped")
        newer.unlink()
        with closing(sqlite3.connect(self.index)) as db, db:
            db.execute("CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT)")
            db.execute("INSERT INTO thread_spawn_edges VALUES (?, ?)", (THREAD, OTHER))
        self.assertEqual(self.repair(), "skipped")
        self.assertEqual(self.path.read_bytes(), history())


class QueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, {"CODEX_HOME": str(root)}))
        self.path = root / "usage.sqlite"
        self.store = UsageStore(self.path)
        self.now = time.time()

    def enqueue(self, thread=THREAD, *, adjustment=FIRST, offset=0, successful=True):
        self.store.record_request(
            started_at=self.now + offset - 1, finished_at=self.now + offset, thread_id=thread,
            provider_id="test", session_name="test", model="test", status_code=200, successful=successful,
            outcome="succeeded" if successful else "failed", retry_count=0, usage=TokenUsage(504, 20, 524),
            adjustment=adjustment,
        )

    def tick(self, offset):
        with mock.patch.object(queue.time, "time", return_value=self.now + offset):
            return queue.repair_next(self.path, RETENTION)

    def rows(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT thread_id, token_repair_status, token_repair_due, compaction_response_hash, "
                "compaction_delta, total_tokens FROM request_history ORDER BY id"
            ).fetchall()

    def test_global_throttle_merges_only_one_ready_thread_per_minute_even_on_restart(self):
        self.enqueue()
        self.enqueue(OTHER, offset=3)
        self.enqueue(adjustment=SECOND, offset=2)
        with mock.patch.object(queue, "repair_rollout", return_value="succeeded") as repair:
            self.tick(61)
            repair.assert_not_called()
            self.tick(62)
            repair.assert_called_once_with(THREAD, [FIRST, SECOND])
            self.assertEqual([r[1] for r in self.rows()], ["succeeded", "pending", "succeeded"])
            self.store = UsageStore(self.path)
            self.tick(63)
            self.tick(121.999)
            self.assertEqual(repair.call_count, 1)
            self.tick(122)
            repair.assert_called_with(OTHER, [FIRST])
            self.tick(8000)
            self.assertEqual(repair.call_count, 2)
            self.assertTrue(all(r[1:3] == ("succeeded", None) for r in self.rows()))

    def test_concurrent_workers_share_throttle_while_first_worker_is_in_file_io(self):
        for i in range(10):
            self.enqueue(THREAD[:-1] + str(i))
        entered, release = Event(), Event()

        def check(*args):
            entered.set()
            if not release.wait(timeout=5):
                raise TimeoutError
            return "succeeded"

        with mock.patch.object(queue, "repair_rollout", side_effect=check) as repair:
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(self.tick, 60)
                try:
                    self.assertTrue(entered.wait(timeout=5))
                    self.assertEqual(self.tick(61), 59)
                    self.assertEqual(repair.call_count, 1)
                finally:
                    release.set()
                first.result(timeout=5)
            for minute in range(2, 11):
                self.tick(minute * 60 - 1)
                self.assertEqual(repair.call_count, minute - 1)
                self.tick(minute * 60)
                self.assertEqual(repair.call_count, minute)
            self.assertEqual(len({call.args[0] for call in repair.call_args_list}), 10)
            self.assertTrue(all(row[1] == "succeeded" for row in self.rows()))

    def test_busy_thread_steps_back_while_another_thread_can_proceed(self):
        self.enqueue()
        self.enqueue(OTHER)
        with mock.patch.object(queue, "repair_rollout", side_effect=["pending", "skipped", "pending",
                                                                       "pending", "pending", "succeeded"]) as repair:
            for due in (60, 120, 360, 1260, 4860, 8460):
                previous = repair.call_count
                self.tick(due - 1)
                self.assertEqual(repair.call_count, previous)
                self.tick(due)
                self.assertEqual(repair.call_count, previous + 1)
            self.assertEqual([c.args[0] for c in repair.call_args_list], [THREAD, OTHER] + [THREAD] * 4)
        self.assertEqual([r[1] for r in self.rows()], ["succeeded", "skipped"])

    def test_new_signal_during_repair_survives_and_failed_job_does_not_block_queue(self):
        self.enqueue()
        def during(thread, evidence):
            self.enqueue(adjustment=SECOND, offset=61)
            raise OSError("fixture")
        with mock.patch.object(queue, "repair_rollout", side_effect=during):
            self.tick(60)
        self.assertEqual([r[1] for r in self.rows()], ["failed", "pending"])
        with mock.patch.object(queue, "repair_rollout", return_value="unneeded") as repair:
            self.tick(121)
            repair.assert_called_once_with(THREAD, [SECOND])
        self.assertEqual([r[1] for r in self.rows()], ["failed", "unneeded"])

    def test_stale_failed_and_unproven_requests_never_queue(self):
        self.enqueue()
        with mock.patch.object(queue, "repair_rollout") as repair:
            self.tick(RETENTION + 1)
            repair.assert_not_called()
        self.enqueue(OTHER, successful=False, offset=RETENTION + 2)
        self.enqueue("not-a-thread", offset=RETENTION + 3)
        self.enqueue(OTHER, adjustment=None, offset=RETENTION + 4)
        self.enqueue(OTHER, adjustment=CompactionAdjustment(FIRST.response_hash, 500, 24, 5), offset=RETENTION + 5)
        rows = self.rows()
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r[1:5] == (None,) * 4 for r in rows))

    def test_only_single_proven_rewrite_has_evidence(self):
        for response_id, total, incoming, outgoing, times, valid in (
            ("resp-1", 524, 504, 20, 1, True), ("resp-1", 524, 504, 20, 2, False),
            ("resp-1", 524, True, 523, 1, False), ("resp-1", 525, 504, 20, 1, False),
            ("", 524, 504, 20, 1, False), (None, 524, 504, 20, 1, False),
            ("resp-1", 244800, 244780, 20, 1, False),
        ):
            signal = CompactionSignal(244800, sse=True, max_bytes=4096)
            payload = {"type": "response.completed", "response": {"id": response_id, "usage": {
                "input_tokens": incoming, "output_tokens": outgoing, "total_tokens": total}}}
            frame = b"data: " + json.dumps(payload).encode() + b"\n\n"
            result = signal.feed(frame[:22]) + signal.feed(frame[22:] + frame * (times - 1))
            self.assertIn(b"244800", result)
            self.assertEqual(signal.adjustment, FIRST if valid else None)

    async def test_recorded_response_and_detail_are_private_and_upstream_usage_is_unchanged(self):
        upstream_response = {"id": "resp-1", "usage": {"input_tokens": 504, "output_tokens": 20, "total_tokens": 524}}
        def handle(request):
            if request.headers.get("accept") == "text/event-stream":
                event = {"type": "response.completed", "response": upstream_response}
                return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n",
                                      headers={"content-type": "text/event-stream"})
            return httpx.Response(200, json=upstream_response)

        upstream = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(upstream.aclose)
        router = ProviderRouter((ProxyProvider("test", "Test", "https://test.invalid/v1", True, api_key="fixture"),))
        settings = {"conversation_turn_limit_enabled": True, "conversation_turn_limit_count": 1,
                    "conversation_turn_limit_mode": "compact"}
        def profile(name):
            return ProxyProfile(service_id=name, service_name=name + "-local-proxy", router=router,
                                upstream_client=upstream, usage_store=self.store, owns_client=False,
                                runtime_settings_snapshot=lambda: settings)
        apps = [
            (create_proxy_app(router, client=upstream, usage_store=self.store, runtime_settings_snapshot=lambda: settings),
             "/control/api/requests", THREAD, "application/json"),
            (create_proxy_app(codex_profile=profile("codex"), claude_profile=profile("claude")),
             "/control/codex/api/requests", OTHER, "text/event-stream"),
        ]
        for app, base, thread, media in apps:
            headers = {"x-codex-turn-metadata": json.dumps({"thread_id": thread}), "accept": media}
            with mock.patch.object(queue, "repair_rollout") as repair:
                async with app.router.lifespan_context(app), httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://testserver"
                ) as client:
                    response = await client.post("/v1/responses", headers=headers,
                                                 json={"model": "gpt-5.4", "input": []})
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("244800", response.text)
                    key = self.store.request_history()["items"][0]["timeline_key"]
                    timeline = (await client.get(f"{base}/{key}/attempts")).json()
                    self.assertEqual(timeline["current"]["session_token_repair"], "pending")
                    for value in (thread, "resp-1", FIRST.response_hash, "compaction_delta"):
                        self.assertNotIn(value, json.dumps(timeline))
                    self.assertNotIn("session_token_repair", (await client.get(base)).text)
                repair.assert_not_called()
        self.assertEqual([r[3:] for r in self.rows()], [(FIRST.response_hash, 244276, 524)] * 2)
        self.assertEqual(self.store.summary("all")["total"]["total_tokens"], 1048)

    async def test_worker_picks_up_an_existing_due_request_and_stops_cleanly(self):
        self.enqueue(offset=-120)
        with mock.patch.object(queue, "repair_rollout", return_value="succeeded") as repair:
            async with queue.repair_worker(self.path, RETENTION):
                async with asyncio.timeout(4):
                    while self.rows()[0][1] != "succeeded":
                        await asyncio.sleep(0.02)
            repair.assert_called_once_with(THREAD, [FIRST])
