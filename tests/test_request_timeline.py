import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

import httpx

from local_proxy.request_debug import RequestDebugStore
from local_proxy.core import (
    ProviderRouter, ProxyProvider, RecoveryHistoryStore, RetryPolicy, TokenUsage,
    UpstreamResponseHeadersTimeout, UsageStore, _public_requests, _request_traffic_parts, create_proxy_app,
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

    def client(self, handle, sleep, attempts=-1, *, policy=None, debug=None):
        upstream = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(upstream.aclose)
        app = create_proxy_app(
            self.router, client=upstream, usage_store=self.store,
            retry_policy=policy or RetryPolicy(max_attempts=attempts, delay_seconds=5, strategy="fixed"),
            request_debug_store=debug,
            retry_sleep=sleep,
        )
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client

    def test_request_body_breakdown_is_numeric_and_adds_to_raw_size(self):
        body = (
            b'{"model":"test","instructions":"system text",'
            b'"tools":[{"name":"lookup"}],"input":[{"role":"user",'
            b'"content":[{"type":"input_text","text":"hello"},'
            b'{"type":"input_image","image_url":"data:image/png;base64,AA=="}]}]}'
        )
        parts = _request_traffic_parts(body)
        self.assertTrue(parts["parsed"])
        self.assertEqual(sum(parts["components"].values()), len(body))
        self.assertEqual(parts["history_items"], 1)
        self.assertEqual(parts["user_messages"], 1)
        self.assertEqual(parts["history_turns"], 0)
        self.assertEqual(parts["image_count"], 1)
        self.assertGreater(parts["components"]["images"], 0)
        self.assertGreater(parts["components"]["conversation"], 0)
        self.assertNotIn("image_bytes_estimate", parts)
        self.assertFalse(_request_traffic_parts(b"not-json")["parsed"])
        chat = _request_traffic_parts(
            b'{"model":"test","messages":[{"role":"system","content":"rules"},'
            b'{"role":"user","content":"hello"}]}'
        )
        self.assertGreater(chat["components"]["system"], 0)
        self.assertGreater(chat["components"]["conversation"], 0)

    async def test_history_turns_use_only_replies_in_each_request(self):
        client = self.client(lambda _: httpx.Response(200, content=b"ok"), lambda _: asyncio.sleep(0))
        question = {"role": "user", "content": "private question"}
        answer = {"role": "assistant", "content": "answer"}
        tools = [{"type": "reasoning"}, {"type": "function_call"}, {"type": "function_call"},
                 {"type": "function_call_output"}, {"type": "function_call_output"}]
        for payload, expected in [
            ({"input": "hello"}, 0),
            ({"input": [question, *tools, answer, question]}, 2),
            ({"messages": [question, answer, question]}, 1),
            ({"input": [question]}, 0),
            ({"model": "test"}, None),
        ]:
            with self.subTest(payload=payload):
                await client.post("/v1/responses", json=payload,
                                  headers={"x-codex-turn-metadata": '{"thread_id":"same-thread"}'})
                response = await client.get("/control/api/requests")
                self.assertNotIn("private question", response.text)
                self.assertNotIn("request_parts", response.text)
                self.assertEqual(response.json()["items"][0]["history_turns"], expected)

    def test_older_metadata_does_not_substitute_message_counts_for_turns(self):
        now = time.time()
        self.store.record_request(
            started_at=now-1, finished_at=now, provider_id="a", thread_id="old",
            session_name="older", model="test", status_code=200, successful=True,
            outcome="succeeded", retry_count=0, request_parts={"history_items": 5, "user_messages": 2},
        )
        row, = self.store.request_history()["items"]
        self.assertIsNone(row["history_turns"])

    def test_image_node_bytes_are_separated_from_conversation_bytes(self):
        image = {
            "type": "input_image",
            "image_url": "data:image/png;base64," + "A" * 1024,
        }
        root = {
            "model": "test",
            "input": [{
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "look"},
                    image,
                ],
            }],
        }
        body = json.dumps(
            root,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        parts = _request_traffic_parts(body, root)
        image_node_bytes = len(
            json.dumps(
                image,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        self.assertEqual(parts["components"]["images"], image_node_bytes)
        self.assertLess(parts["components"]["conversation"], len(body) - image_node_bytes)
        self.assertEqual(sum(parts["components"].values()), len(body))

    def test_non_string_type_fields_do_not_break_image_size_estimation(self):
        root = {
            "model": "test",
            "input": [{
                "role": "user",
                "content": [
                    {"type": ["extension", "array"], "text": "kept as normal content"},
                    {"type": {"extension": "object"}, "text": "also normal content"},
                    {"type": "input_image", "image_url": "data:image/png;base64,AA=="},
                ],
            }],
        }
        body = json.dumps(root, separators=(",", ":")).encode()

        parts = _request_traffic_parts(body, root)

        self.assertTrue(parts["parsed"])
        self.assertEqual(parts["image_count"], 1)
        self.assertGreater(parts["components"]["conversation"], 0)
        self.assertGreater(parts["components"]["images"], 0)
        self.assertEqual(sum(parts["components"].values()), len(body))

    async def test_detail_sums_attempt_traffic_and_exposes_retry_sizes(self):
        body = (
            b'{"model":"test","instructions":"system text",'
            b'"input":[{"role":"user","content":"hello"}]}'
        )
        attempts = []

        async def handle(request):
            attempts.append(request.content)
            if len(attempts) == 1:
                return httpx.Response(503, content=b"temporary")
            return httpx.Response(200, content=b"ok")

        client = self.client(handle, lambda _: asyncio.sleep(0), attempts=2)
        response = await client.post(
            "/v1/responses", content=body, headers={"content-type": "application/json"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(attempts, [body, body])

        item, = self.store.request_history(status="succeeded")["items"]
        detail = self.store.request_timeline(item["timeline_key"], self.router)
        self.assertEqual(detail["current"]["request_body_bytes"], len(body))
        self.assertEqual(
            sum(detail["current"]["request_parts"]["components"].values()), len(body)
        )
        self.assertEqual(detail["traffic"]["attempt_send_bytes"], 2 * len(body))
        self.assertEqual(detail["traffic"]["response_read_bytes"], len(b"temporaryok"))
        self.assertEqual(detail["traffic"]["recorded_attempts"], 2)
        retry, = detail["events"]
        self.assertEqual(retry["attempt_request_bytes"], len(body))
        self.assertEqual(retry["attempt_response_bytes"], len(b"temporary"))
        self.assertTrue(retry["attempt_response_complete"])
        self.assertEqual(detail["current"]["attempt_request_bytes"], len(body))
        self.assertEqual(detail["current"]["attempt_response_bytes"], len(b"ok"))
        with closing(sqlite3.connect(self.path)) as db:
            stored = db.execute(
                "SELECT request_body_bytes, request_parts_json FROM request_history"
            ).fetchone()
        self.assertEqual(stored[0], len(body))
        self.assertNotIn("system text", stored[1])
        self.assertNotIn("hello", stored[1])

    def test_inflight_retry_reset_clears_previous_attempt_size(self):
        started = time.time() - 2
        self.store.start_inflight_request(
            request_id=91, started_at=started, provider_id="a", thread_id=None,
            request_body_bytes=160, attempt_request_bytes=100,
        )
        self.events.record(
            request_id=91, request_started_at=started, provider_id="a", attempt=1,
            max_attempts=-1, delay_seconds=0, kind="http_503", summary="busy",
            stage="before_output", outcome="retrying", request_body_bytes=100,
            response_body_bytes=24, response_complete=True,
        )
        self.store.update_inflight_request(91, attempt_request_bytes=None)
        with closing(sqlite3.connect(self.path)) as db:
            value = db.execute(
                "SELECT attempt_request_bytes FROM inflight_requests WHERE request_id=91"
            ).fetchone()[0]
        self.assertIsNone(value)
        recovered = UsageStore(self.path, run_id="next-run")
        item, = recovered.request_history(status="failed")["items"]
        detail = recovered.request_timeline(item["timeline_key"], self.router)
        self.assertEqual(detail["traffic"]["attempt_send_bytes"], 100)
        self.assertEqual(detail["traffic"]["response_read_bytes"], 24)
        self.assertIsNone(detail["current"]["attempt_request_bytes"])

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
        payload = {"model": "test", "input": [{"role": "assistant", "content": "previous reply"}]}
        task = asyncio.create_task(client.post("/v1/responses", json=payload))
        base = "/control/api/requests"
        try:
            await asyncio.wait_for(waiting.wait(), 3)
            rows = (await client.get(base, params={"status": "retrying"})).json()
            item, = rows["active"]
            key = item["timeline_key"]
            self.assertEqual(item["phase"], "retrying")
            self.assertEqual(item["history_turns"], 1)
            self.assertIsNone(item["attempt_started_at"])
            self.assertIsNone(item["attempt_response_bytes"])
            self.assertIsNone(item["stream_activity"])
            self.assertGreater(item["retry_at"], item["started_at"])
            self.assertEqual(item["retry_count"], 1)
            url = f"{base}/{key}/attempts"
            detail = await client.get(url)
            self.assertNotIn("private-example-token", detail.text)
            failure, = detail.json()["events"]
            self.assertEqual(detail.json()["traffic"]["response_read_bytes"], failure["attempt_response_bytes"])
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
        self.assertEqual(row["history_turns"], 1)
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

    def test_cache_summary_matches_filtered_requests_across_pages(self):
        now = time.time()

        def record(offset, usage, *, provider="a", source="app", name="daily", retries=0):
            finished = now - offset
            self.store.record_request(
                started_at=finished - 1, finished_at=finished, provider_id=provider,
                thread_id=None, session_name=name, model="fixture", session_context={"source_id": source},
                status_code=200, successful=True, outcome="succeeded", retry_count=retries, usage=usage,
            )

        record(10, TokenUsage(100, 10, 110, 80), retries=2)
        record(20, TokenUsage(900, 7, 907, prompt_cache=(0, 900)))
        record(30, TokenUsage(100, 0, 100, 40), source="other")
        record(40, TokenUsage(100, 0, 100, 50), provider="b")
        record(50, TokenUsage(100, 0, 100, 60), name="different")
        record(7200, TokenUsage(100, 0, 100, 70))
        filters = dict(window="1h", provider_id="a", source_id="app", query="daily")
        first = self.store.request_history(**filters, limit=1)
        second = self.store.request_history(**filters, cursor=first["next_cursor"], limit=1)
        expected = {"request_count": 2, "input_tokens": 1000, "cached_tokens": 80}
        for page, read in [(first, 80), (second, 0)]:
            self.assertEqual(page["total_count"], 2)
            self.assertEqual(page["cache_summary"], expected)
            row, = page["items"]
            self.assertTrue(row["cache_reported"])
            self.assertEqual(row["cached_tokens"], read)
            self.assertNotIn("request_parts", row)
        public = _public_requests(self.router, self.store, **filters)
        self.assertEqual(public["cache_summary"], expected)
        self.assertEqual(_public_requests(self.router, self.store, **filters, status_filter="recovered")["cache_summary"],
                         {"request_count": 1, "input_tokens": 100, "cached_tokens": 80})
        self.assertEqual(_public_requests(self.router, self.store, **filters, status_filter="first_success")["cache_summary"],
                         {"request_count": 1, "input_tokens": 900, "cached_tokens": 0})
        for status in ("running", "retrying", "failed"):
            self.assertIsNone(_public_requests(self.router, self.store, status_filter=status)["cache_summary"])

    def test_cache_summary_skips_unknown_invalid_and_estimated_counts_and_deduplicates_legacy(self):
        now = time.time()
        invalid = [
            None, TokenUsage(0, 2, 2), TokenUsage(8, 2, 10), TokenUsage(8, 2, 10, 9),
            TokenUsage(8, 2, 10, 5, source="estimated"), TokenUsage(8, 2, 10, prompt_cache=(0, 10)),
        ]
        for offset, usage in enumerate(invalid):
            self.store.record_request(
                started_at=now - 60, finished_at=now - offset, provider_id="a", thread_id=None,
                session_name="unknown", model="fixture", status_code=503, successful=False,
                outcome="failed", retry_count=0, usage=usage,
            )
        self.store.record(provider_id="a", model="fixture", status_code=200, usage=TokenUsage(8, 2, 10))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE request_history SET request_parts_json = 'broken' WHERE id = 3")
        unknown = self.store.request_history()
        self.assertEqual(unknown["total_count"], len(invalid) + 1)
        self.assertIsNone(unknown["cache_summary"])
        self.assertFalse(any(item["cache_reported"] for item in unknown["items"]))
        usage = TokenUsage(8, 2, 10, 6)
        linked = self.store.record(provider_id="a", model="fixture", status_code=200, usage=usage)
        self.store.record_request(
            started_at=now, provider_id="a", thread_id=None, session_name="linked", model="fixture",
            status_code=200, successful=True, outcome="succeeded", retry_count=0, usage=usage, usage_id=linked,
        )
        self.store.record(provider_id="a", model="legacy", status_code=200, usage=TokenUsage(10, 2, 12, 5))
        self.assertEqual(self.store.request_history()["cache_summary"],
                         {"request_count": 2, "input_tokens": 18, "cached_tokens": 11})

    def test_history_id_search_accepts_visible_number_and_avoids_partial_ids(self):
        self.history(time.time() - 100, request_id=7937)
        self.history(time.time() - 90, request_id=79375)
        for term in ("7937", "#7937"):
            result = self.store.request_history(query=term)
            self.assertEqual(len(result["items"]), 1)
            self.assertTrue(result["items"][0]["timeline_key"].endswith("@7937"))
        self.assertFalse(self.store.request_history(query="#793")["items"])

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
        self.assertIsNone(page["current"]["request_body_bytes"])
        self.assertIsNone(page["traffic"]["attempt_send_bytes"])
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

    async def check_stream_progress(self, *, preflight, debug=None):
        # Inspect each pause through both public endpoints, including incomplete events.
        steps = [
            (b': keepalive\r\n\r\ndata: {"type":"response.created"}\r\n\r\n', "pending"),
            (b'data: {"type":"response.output_item.added","item":{"type":"reas', "pending"),
            (b'oning"}}\r\n\r\n', "reasoning"),
            (b'data: {"type":"response.reasoning_summary_text.delta","delta":"private"}\n\n', "reasoning"),
            (b'data: {"type":"response.output_text.delta","delta":"  "}\n\n', "reasoning"),
            (b'data: {"type":"response.output_text.delta","delta":"hello"}\n\n', "output"),
            (b': ping\n\n', "output"),
        ]
        terminal = b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
        paused = [asyncio.Event() for _ in steps]
        resume = [asyncio.Event() for _ in steps]

        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                for i, (chunk, _) in enumerate(steps):
                    yield chunk
                    paused[i].set()
                    await resume[i].wait()
                yield terminal

        async def handle(request):
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Stream())

        client = self.client(handle, asyncio.sleep, policy=RetryPolicy(enabled=preflight), debug=debug)
        task = asyncio.create_task(client.post("/v1/responses", json={"model": "test", "stream": True}))
        received = b""
        try:
            for i, (chunk, activity) in enumerate(steps):
                await asyncio.wait_for(paused[i].wait(), 5)
                received += chunk
                item, = (await client.get("/control/api/requests")).json()["active"]
                url = f"/control/api/requests/{item['timeline_key']}/attempts"
                detail = (await client.get(url)).json()
                phase = "preflighting_sse" if preflight and activity != "output" else "receiving"
                for row in (item, detail["current"]):
                    self.assertEqual(row["phase"], phase)
                    self.assertEqual(row["stream_activity"], activity)
                    self.assertEqual(row["attempt_response_bytes"], len(received))
                    self.assertGreaterEqual(row["last_activity_at"], row["attempt_started_at"])
                    self.assertNotIn("private", json.dumps(row))
                self.assertEqual(detail["traffic"]["response_read_bytes"], len(received))
                resume[i].set()
            response = await asyncio.wait_for(task, 5)
            self.assertEqual(response.content, received + terminal)
            closed = (await client.get(url)).json()
            self.assertEqual(closed["current"]["attempt_response_bytes"], len(response.content))
            self.assertTrue(closed["current"]["succeeded"])
            self.assertNotIn("stream_activity", closed["current"])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_progress_counts_split_preflight_once_without_debug_logging(self):
        await self.check_stream_progress(preflight=True)

    async def test_progress_counts_once_with_debug_logging(self):
        await self.check_stream_progress(preflight=True, debug=RequestDebugStore(self.path.with_name("debug.sqlite3")))

    async def test_progress_without_retry_preflight(self):
        await self.check_stream_progress(preflight=False)

    async def test_reasoning_before_error_can_fail_over_and_resets_progress(self):
        self.router.set_backup_provider_ids(["b"])
        hosts = []
        reasoning = b'event: response.reasoning_text.delta\ndata: {"delta":"private"}\n\n'
        failure = b'data: {"type":"error","code":"server_error","message":"busy"}\n\n'
        tool = b'data: {"type":"response.function_call_arguments.delta","delta":"{}"}\n\n'
        done = b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
        snapshots = []

        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                if len(hosts) == 1:
                    yield reasoning
                    snapshots.append(router.status().active_request_details[0])
                    yield failure
                else:
                    snapshots.append(router.status().active_request_details[0])
                    yield tool
                    snapshots.append(router.status().active_request_details[0])
                    yield done

        router = self.router

        async def handle(request):
            hosts.append(request.url.host)
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Stream())

        client = self.client(handle, lambda _: asyncio.sleep(0), policy=RetryPolicy(
            max_attempts=2, failover_enabled=True, failover_attempts_per_provider=1,
        ))
        response = await client.post("/v1/responses", json={"model": "test", "stream": True})
        self.assertEqual(hosts, ["a.test", "b.test"])
        self.assertEqual(response.content, tool + done)
        self.assertEqual([s.stream_activity for s in snapshots], ["reasoning", None, "tool"])
        self.assertEqual([s.attempt_response_bytes for s in snapshots], [len(reasoning), 0, len(tool)])
        row, = self.store.request_history(status="succeeded")["items"]
        detail = self.store.request_timeline(row["timeline_key"], self.router)
        self.assertEqual(detail["current"]["attempt_response_bytes"], len(tool + done))
        self.assertEqual(detail["traffic"]["response_read_bytes"], len(reasoning + failure + tool + done))

    async def check_stop(self, phase):
        paused, closed = asyncio.Event(), asyncio.Event()
        calls = []

        class Stalled(httpx.AsyncByteStream):
            async def __aiter__(self):
                if phase == "preflighting_sse":
                    yield b'data: {"type":"response.created"}\n\n'
                elif phase == "receiving":
                    yield b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n'
                paused.set()
                await asyncio.Event().wait()

            async def aclose(self):
                closed.set()

        async def handle(request):
            calls.append(request)
            if phase == "retrying":
                return httpx.Response(503, content=b"temporarily unavailable")
            if phase == "connecting":
                paused.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    closed.set()
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Stalled())

        async def retry_sleep(seconds):
            paused.set()
            try:
                await asyncio.Event().wait()
            finally:
                closed.set()

        client = self.client(handle, retry_sleep)
        task = asyncio.create_task(client.post("/v1/responses", json={"model": "test", "stream": True}))
        headers = {"X-Local-Proxy-Control": "1"}
        try:
            await asyncio.wait_for(paused.wait(), 3)
            item, = (await client.get("/control/api/requests")).json()["active"]
            self.assertEqual(item["phase"], phase)
            key = item["timeline_key"]
            url = f"/control/api/requests/{key}/stop"
            result = await client.post(url, headers=headers)
            self.assertTrue(result.json()["stopping"])
            self.assertEqual(result.status_code, 202)
            if phase == "receiving":
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 3)
            else:
                response = await asyncio.wait_for(task, 3)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["error"]["type"], "request_stopped")
            self.assertTrue(closed.is_set())
            self.assertFalse((await client.post(url, headers=headers)).json()["stopping"])
            self.assertEqual(len(calls), 1)
            self.assertFalse(self.router.status().active_request_details)
            self.assertFalse(self.store.request_history(status="failed")["items"])
            self.assertFalse(self.store.request_history(status="cancelled")["items"])
            item, = self.store.request_history(status="stopped")["items"]
            self.assertFalse(item["succeeded"])
            self.assertEqual(item["error_kind"], "manual_stop")
            self.assertEqual(item["timeline_key"], key)
            detail = self.store.request_timeline(key, self.router)
            self.assertEqual(detail["current"]["outcome"], "cancelled")
            self.assertEqual(detail["counts"], {"http_503": 1} if phase == "retrying" else {})
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_stop_waiting_for_response(self):
        await self.check_stop("connecting")

    async def test_stop_waiting_for_first_chunk(self):
        await self.check_stop("waiting_first_chunk")

    async def test_stop_inspecting_first_sse(self):
        await self.check_stop("preflighting_sse")

    async def test_stop_partial_stream(self):
        await self.check_stop("receiving")

    async def test_stop_backoff_leaves_history_and_no_further_retries(self):
        await self.check_stop("retrying")

    async def test_stop_only_selected_request_even_on_duplicate_click(self):
        arrived, release = asyncio.Event(), asyncio.Event()
        count = 0

        async def handle(request):
            nonlocal count
            count += 1
            if count == 2:
                arrived.set()
            await release.wait()
            return httpx.Response(200, content=b"ok")

        client = self.client(handle, asyncio.sleep, attempts=1)
        tasks = [asyncio.create_task(client.post("/v1/responses", json={"model": str(i)})) for i in range(2)]
        try:
            await asyncio.wait_for(arrived.wait(), 3)
            active = (await client.get("/control/api/requests")).json()["active"]
            target = next(item for item in active if item["model"] == "0")
            url = "/control/api/requests/" + target["timeline_key"] + "/stop"
            headers = {"X-Local-Proxy-Control": "1"}
            await asyncio.gather(*(client.post(url, headers=headers) for _ in range(2)))
            self.assertEqual((await asyncio.wait_for(tasks[0], 3)).status_code, 503)
            self.assertFalse(tasks[1].done())
            release.set()
            self.assertEqual((await asyncio.wait_for(tasks[1], 3)).status_code, 200)
            self.assertEqual(self.store.request_history()["total_count"], 2)
            self.assertEqual(self.store.request_history(status="stopped")["total_count"], 1)
            self.assertEqual(self.store.request_history(status="succeeded")["total_count"], 1)
        finally:
            release.set()
            await asyncio.gather(*tasks, return_exceptions=True)
