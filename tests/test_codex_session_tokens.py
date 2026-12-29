import asyncio
import json
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import httpx

from local_proxy.codex_session_tokens import session_token_summary
from local_proxy.core import ProviderRouter, ProxyProvider, UsageStore, create_proxy_app
from local_proxy.server import ProxyProfile

THREAD = "019c6155-21cf-78db-8816-4bcd8d045256"
OTHER = "019c6155-21cf-78db-8816-4bcd8d045257"


def line(kind, **payload):
    return json.dumps({"type": kind, "payload": payload}, ensure_ascii=False).encode() + b"\r\n"


def count(incoming=1500, outgoing=72, total=245848):
    return line("event_msg", type="token_count", info={
        "total_token_usage": {
            "input_tokens": incoming, "output_tokens": outgoing, "total_tokens": total,
            "cached_input_tokens": 600, "reasoning_output_tokens": 30,
        },
        "last_token_usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 6699},
    })


class SessionTokensTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve() / "隔离 Codex"
        self.home.mkdir()
        env = mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.index = self.home / "state_5.sqlite"
        self.log = self.home / "sessions" / "2026" / "12" / "29" / f"rollout-2026-12-29T09-00-00-{THREAD}.jsonl"
        self.log.parent.mkdir(parents=True)
        self.meta = line("session_meta", id=THREAD, instructions="private fixture")
        self.log.write_bytes(self.meta + count())
        self.index_log(THREAD, self.log)

    def index_log(self, thread, path):
        with closing(sqlite3.connect(self.index)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS threads(id TEXT PRIMARY KEY, rollout_path TEXT)")
            db.execute("INSERT OR REPLACE INTO threads VALUES (?, ?)", (thread, str(path)))

    def test_latest_snapshot_only_without_modifying_any_codex_files(self):
        self.log.write_bytes(
            self.meta + count(504, 20, 244800) * 2
            + line("token_usage_record", thread_token_usage={"total_tokens": 245324})
            + line("compacted", latest_token_usage_record={"usage": {"total_tokens": 524}})
            + count() + line("event_msg", type="token_count", info=None)
            + line("response_item", role="user", text="token_count")
            + b'{"type":"event_msg","payload":{"type":"token_count","info":'
        )

        def files():
            return {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}

        before = files()
        self.assertEqual(session_token_summary(THREAD), {"actual": 1572, "logged": 245848})
        self.assertEqual(files(), before)

    def test_active_wal_and_archived_thread_are_isolated(self):
        archived = self.home / "archived_sessions" / f"rollout-2026-12-28T09-00-00-{OTHER}_{THREAD}.jsonl"
        archived.parent.mkdir()
        archived.write_bytes(line("session_meta", id=OTHER) + count(300, 4, 304).rstrip())
        with closing(sqlite3.connect(self.index)) as writer:
            writer.execute("INSERT INTO threads VALUES (?, ?)", (OTHER, str(archived)))
            writer.commit()
            self.assertEqual(session_token_summary(OTHER), {"actual": 304, "logged": 304})
            self.assertEqual(session_token_summary(THREAD), {"actual": 1572, "logged": 245848})
        self.assertEqual(session_token_summary(OTHER), {"actual": 304, "logged": 304})

    @unittest.skipUnless(os.name == "nt", "Codex resumes with an extended path on Windows")
    def test_windows_resumed_path(self):
        self.index_log(THREAD, "\\\\?\\" + str(self.log))
        self.assertEqual(session_token_summary(THREAD), {"actual": 1572, "logged": 245848})

    def test_large_rows_split_across_read_blocks_and_bounded_tail(self):
        large = line("response_item", text="中" * 32000)
        self.log.write_bytes(self.meta + large * 15 + count() + large)
        with mock.patch("local_proxy.codex_session_tokens._BLOCK", 113):
            self.assertEqual(session_token_summary(THREAD), {"actual": 1572, "logged": 245848})
        self.log.write_bytes(self.meta + count() + large * 15)
        self.assertIsNone(session_token_summary(THREAD))

    def test_missing_unsafe_and_mismatched_sources_are_unavailable(self):
        for thread in (OTHER, "../../wrong", "", None):
            self.assertIsNone(session_token_summary(thread))
        self.log.write_bytes(line("session_meta", id=OTHER) + count())
        self.assertIsNone(session_token_summary(THREAD))
        outside = self.home.parent / self.log.name
        outside.write_bytes(self.meta + count())
        self.index_log(THREAD, outside)
        self.assertIsNone(session_token_summary(THREAD))
        self.index_log(THREAD, self.home / "sessions" / ".." / ".." / outside.name)
        self.assertIsNone(session_token_summary(THREAD))
        self.index.write_bytes(b"not sqlite")
        self.assertIsNone(session_token_summary(THREAD))
        self.index.unlink()
        self.assertIsNone(session_token_summary(THREAD))
        with mock.patch("local_proxy.codex_session_tokens.codex_home", side_effect=RuntimeError):
            self.assertIsNone(session_token_summary(THREAD))

    def test_bad_counters_are_never_reported_as_zero_or_unsafe_integers(self):
        invalid = (count(-1), count(True), count(42, 0.5), count(total="123"), count(total=None),
                   count(total=2**53), count(2**53 - 1, 1), line("event_msg", type="token_count", info={}))
        for row in invalid:
            with self.subTest(row=row):
                self.log.write_bytes(self.meta + row)
                self.assertIsNone(session_token_summary(THREAD))
        self.log.write_bytes(self.meta + count(0, 0, 0))
        self.assertEqual(session_token_summary(THREAD), {"actual": 0, "logged": 0})

    def client(self, handler, *, unified=False):
        self.store = UsageStore(self.home.parent / "proxy.sqlite")
        upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(upstream.aclose)
        self.router = ProviderRouter((ProxyProvider("a", "A", "https://a.test/v1", True, api_key="fixture"),))
        if unified:
            def profile(service):
                return ProxyProfile(service_id=service, service_name=service + "-local-proxy",
                                    router=self.router, upstream_client=upstream, usage_store=self.store)
            app = create_proxy_app(codex_profile=profile("codex"), claude_profile=profile("claude"))
        else:
            app = create_proxy_app(self.router, client=upstream, usage_store=self.store)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_live_and_completed_details_follow_session_not_request_totals(self):
        waiting, finish = asyncio.Event(), asyncio.Event()

        async def handle(request):
            waiting.set()
            await finish.wait()
            return httpx.Response(200, json={"usage": {"input_tokens": 6, "output_tokens": 1, "total_tokens": 7}})

        client = self.client(handle)
        headers = {"x-codex-turn-metadata": json.dumps({"thread_id": THREAD})}
        url = "/control/api/requests"
        with mock.patch("local_proxy.core.session_token_summary", wraps=session_token_summary) as read:
            task = asyncio.create_task(client.post("/v1/responses", headers=headers, json={"model": "test"}))
            try:
                await asyncio.wait_for(waiting.wait(), 3)
                listing = await client.get(url)
                self.assertNotIn("session_tokens", listing.text)
                read.assert_not_called()
                key = listing.json()["active"][0]["timeline_key"]
                detail = f"{url}/{key}/attempts"
                live = (await client.get(detail)).json()["current"]
                self.assertEqual(live["session_tokens"], {"actual": 1572, "logged": 245848})
            finally:
                finish.set()
                response = await asyncio.wait_for(task, 3)
            self.assertEqual(response.json()["usage"]["total_tokens"], 7)
            self.log.write_bytes(self.meta + count(1506, 73, 245855))
            result = await client.get(detail)
            self.assertEqual(result.json()["current"]["session_tokens"], {"actual": 1579, "logged": 245855})
            for private in (THREAD, self.log.name, "private fixture"):
                self.assertNotIn(private, result.text)
            self.assertEqual(self.store.summary("all")["total"]["total_tokens"], 7)
            self.log.unlink()
            result = await client.get(detail)
            self.assertTrue(result.json()["current"]["succeeded"])
            self.assertIsNone(result.json()["current"]["session_tokens"])

    async def test_unified_only_reads_codex_details_while_history_is_retained(self):
        client = self.client(lambda _: httpx.Response(200), unified=True)
        now = time.time()
        self.store.record_request(started_at=now-1, finished_at=now, provider_id="a", thread_id=THREAD,
                                  session_name="test", model="test", status_code=200, successful=True,
                                  outcome="succeeded", retry_count=0)
        key = self.store.request_history()["items"][0]["timeline_key"]
        path = "/control/{}/api/requests/" + key + "/attempts"
        with mock.patch("local_proxy.core.session_token_summary", wraps=session_token_summary) as read:
            claude = await client.get(path.format("claude"))
            self.assertEqual(claude.status_code, 200)
            self.assertNotIn("session_tokens", claude.json()["current"])
            read.assert_not_called()
            data = (await client.get(path.format("codex"))).json()
            self.assertEqual(data["current"]["session_tokens"], {"actual": 1572, "logged": 245848})
            with mock.patch("local_proxy.core.time.time", return_value=now + 7 * 86400 + 1):
                self.assertEqual((await client.get(path.format("codex"))).status_code, 404)
            read.assert_called_once_with(THREAD)
