import asyncio
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

import httpx

from local_proxy.core import (
    ProviderRouter, ProxyProvider, RecoveryHistoryStore, RetryPolicy, UpstreamResponseHeadersTimeout, UsageStore, create_proxy_app,
)


class RequestTimelineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "usage.sqlite3"
        self.store = UsageStore(self.path)
        self.events = RecoveryHistoryStore(self.path)
        self.router = ProviderRouter((
            ProxyProvider("a", "First", "https://a.test/v1", True, api_key="fixture"),
            ProxyProvider("b", "Second", "https://b.test/v1", False, api_key="fixture"),
        ))

    def client(self, handle, sleep, attempts=-1):
        upstream = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(upstream.aclose)
        app = create_proxy_app(
            self.router, client=upstream, usage_store=self.store,
            retry_policy=RetryPolicy(max_attempts=attempts, delay_seconds=5, strategy="fixed"),
            retry_sleep=sleep,
        )
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_waiting_to_active_to_success_without_debug_logging(self):
        waiting, resume, sending, finish = (asyncio.Event() for _ in range(4))

        async def sleep(seconds):
            self.assertEqual(seconds, 5)
            waiting.set()
            await resume.wait()

        async def handle(request):
            if not waiting.is_set():
                return httpx.Response(503, json={"error": {"message": "Busy Bearer private-example-token"}})
            sending.set()
            await finish.wait()
            return httpx.Response(200, content=b"recovered")

        client = self.client(handle, sleep)
        task = asyncio.create_task(client.post("/v1/responses", json={"model": "test"}))
        base = "/control/api/requests"
        try:
            await asyncio.wait_for(waiting.wait(), 3)
            rows = (await client.get(base, params={"status": "retrying"})).json()
            item, = rows["active"]
            key = item["timeline_key"]
            self.assertEqual(item["phase"], "retrying")
            self.assertIsNone(item["attempt_started_at"])
            self.assertGreater(item["retry_at"], item["started_at"])
            self.assertEqual(item["retry_count"], 1)
            url = f"{base}/{key}/attempts"
            detail = await client.get(url)
            self.assertNotIn("private-example-token", detail.text)
            failure, = detail.json()["events"]
            self.assertEqual(failure["response_status"], 503)
            self.assertEqual(failure["attempt"], 1)
            self.assertLessEqual(failure["attempt_started_at"], failure["recorded_at"])
            self.assertEqual(detail.json()["planned_delay_ms"], 5000)
            resume.set()
            await asyncio.wait_for(sending.wait(), 3)
            active = (await client.get(url)).json()["current"]
            self.assertEqual(active["phase"], "connecting")
            self.assertIsNone(active["retry_at"])
            self.assertGreaterEqual(active["attempt_started_at"], failure["recorded_at"])
        finally:
            resume.set()
            finish.set()
            response = await asyncio.wait_for(task, 3)
        self.assertEqual(response.content, b"recovered")
        rows = (await client.get(base, params={"status": "recovered", "query": "503"})).json()
        row, = rows["items"]
        self.assertEqual(row["timeline_key"], key)
        self.assertEqual(row["attempt_started_at"], active["attempt_started_at"])
        data = (await client.get(url)).json()
        self.assertTrue(data["current"]["succeeded"])
        self.assertEqual(data["counts"], {"http_503": 1})
        self.assertEqual(data["events"], [failure])
        self.assertEqual(self.store.request_history(status="first_success")["items"], [])

    async def test_timeout_and_finite_retries_keep_actual_provider(self):
        async def handle(request):
            if request.url.host == "a.test":
                self.router.select("b")
                raise UpstreamResponseHeadersTimeout("timeout")
            return httpx.Response(503, content=b"busy")

        client = self.client(handle, lambda _: asyncio.sleep(0), attempts=2)
        response = await client.post("/v1/responses", json={"model": "test"})
        self.assertGreaterEqual(response.status_code, 400)
        item, = self.store.request_history(status="failed")["items"]
        data = self.store.request_timeline(item["timeline_key"], self.router)
        self.assertEqual(data["current"]["retry_count"], 1)
        self.assertEqual([e["provider_name"] for e in data["events"]], ["Second", "First"])
        self.assertEqual(data["events"][0]["outcome"], "exhausted")
        self.assertEqual(data["events"][1]["kind"], "connection_timeout")

    def history(self, started, request_id=None, cancelled=False):
        self.store.record_request(
            started_at=started, finished_at=started + 70, request_id=request_id,
            provider_id="a", thread_id=None, session_name="test", model="test",
            status_code=None if cancelled else 200, successful=not cancelled,
            error_kind="client_disconnected" if cancelled else None,
            outcome="cancelled" if cancelled else "succeeded", retry_count=92,
        )

    def failure(self, started, request_id, attempt=1):
        self.events.record(
            request_started_at=started, recorded_at=started + attempt / 2, request_id=request_id,
            provider_id="a", attempt=attempt, max_attempts=-1, delay_seconds=0.1,
            kind="http_503", summary="busy", stage="before_output", outcome="retrying",
        )

    def test_legacy_pagination_retention_and_ambiguous_start(self):
        started = time.time() - 2 * 86400
        self.history(started)
        for attempt in range(1, 93):
            self.failure(started, 3, attempt)
        self.assertEqual(self.events.history()["total_count"], 0)
        row, = self.store.request_history(window="7d", status="slow", query="503")["items"]
        self.assertIsNone(row["attempt_started_at"])
        key = row["timeline_key"]
        page = self.store.request_timeline(key, self.router)
        self.assertEqual(page["counts"], {"http_503": 92})
        self.assertEqual(len(page["events"]), 5)
        attempts = [e["attempt"] for e in page["events"]]
        while page["before"]:
            page = self.store.request_timeline(key, self.router, page["before"])
            attempts.extend(e["attempt"] for e in page["events"])
        self.assertEqual(attempts, list(range(92, 0, -1)))
        self.failure(started, 4)
        self.assertFalse(self.store.request_timeline(key, self.router)["events"])
        self.assertFalse(self.store.request_history(window="7d", query="503")["items"])
        self.events.history(now=time.time() + 6 * 86400)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM recovery_events").fetchone()[0], 0)

    def test_same_start_isolated_by_id_and_cancelled_filter(self):
        started = time.time() - 90
        self.history(started, 1)
        self.history(started, 2, cancelled=True)
        self.failure(started, 2)
        cancelled, = self.store.request_history(status="cancelled")["items"]
        self.assertEqual(self.store.request_history(status="failed")["items"], [])
        self.assertEqual(len(self.store.request_history(status="retried")["items"]), 2)
        self.assertFalse(self.store.request_history(status="recovered", query="503")["items"])
        data = self.store.request_timeline(cancelled["timeline_key"], self.router)
        self.assertEqual(data["counts"], {"http_503": 1})
