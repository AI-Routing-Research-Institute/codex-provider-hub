import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from local_proxy.core import (
    ProviderRouter, RetryPolicy, SSE_RETRY_PREFLIGHT_BYTES, UsageStore, _await_cancellation_safe, create_proxy_app,
)
from local_proxy.protocols.claude_messages import ClaudeMessagesProtocol
from local_proxy.protocols.deepseek_dsml import DeepSeekDSMLProtocol
from local_proxy.protocols.responses_reasoning import defer_reasoning
from local_proxy.server import ProxyProfile
from tests.test_server import claude_provider, codex_provider


def wire(obj):
    return json.dumps(obj, separators=(",", ":")).encode()


def event(kind, **fields):
    return b"data: " + wire(dict(type=kind, **fields)) + b"\n\n"


def reasoning(index, size=64):
    return event("response.output_item.done", item={
        "type": "reasoning", "id": f"rs_{index}", "summary": [], "encrypted_content": "a" * size,
    })


REQUEST = wire({"model": "test", "stream": True, "input": [{"role": "user", "content": "hello"}]})
FAILED = event("response.failed", response={
    "status": "failed", "error": {"type": "upstream_error", "message": "Upstream request failed"},
})
TEXT = event("response.output_text.delta", delta="Here is the answer.")
DONE = event("response.completed", response={"status": "completed", "id": "resp_1"})


class Stream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    async def __aiter__(self):
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


class ResponsesRetryInflationTests(unittest.IsolatedAsyncioTestCase):
    def proxy(self, first, *, retry=True, adapter=None, unified=False, store=None):
        attempts = []

        async def handle(request):
            attempts.append(request.content)
            chunks = first if len(attempts) == 1 else [TEXT, DONE]
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Stream(chunks))

        backend = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(backend.aclose)
        router = ProviderRouter((codex_provider(),))
        policy = RetryPolicy(enabled=retry, max_attempts=2, delay_seconds=0)
        if unified:
            codex = ProxyProfile("codex", "codex-local-proxy", router, upstream_client=backend,
                                 owns_client=False, retry_policy=policy, protocol_adapter=adapter)
            claude = ProxyProfile("claude", "claude-local-proxy", ProviderRouter((claude_provider(),)),
                                  upstream_client=backend, owns_client=False, allowed_proxy_paths=frozenset({"messages"}),
                                  protocol_adapter=ClaudeMessagesProtocol())
            app = create_proxy_app(codex_profile=codex, claude_profile=claude)
        else:
            app = create_proxy_app(router, client=backend, retry_policy=policy, protocol_adapter=adapter,
                                   usage_store=store)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client, attempts

    async def test_large_failed_prefix_does_not_inflate_retry_or_next_client_request(self):
        records = [reasoning(i, 8100) for i in range(1021)]
        self.assertLess(sum(map(len, records[:-1])), SSE_RETRY_PREFLIGHT_BYTES)
        self.assertGreater(sum(map(len, records)), SSE_RETRY_PREFLIGHT_BYTES)
        for together in (False, True):
            with self.subTest(together=together):
                chunks = records[:-1] + [records[-1] + FAILED] if together else records + [FAILED]
                client, attempts = self.proxy(chunks, unified=True)
                response = await client.post("/v1/responses", content=REQUEST)
                # Emulate a client that persists every finished item before a later error.
                following = json.loads(REQUEST)
                for line in response.content.splitlines():
                    if line.startswith(b"data: "):
                        frame = json.loads(line[6:])
                        if frame["type"] == "response.output_item.done":
                            following["input"].append(frame["item"])
                self.assertEqual(len(wire(following)), len(REQUEST))
                self.assertEqual(response.content, TEXT + DONE)
                self.assertEqual(attempts, [REQUEST, REQUEST])
                await client.post("/v1/responses", content=wire(following))
                self.assertEqual(attempts, [REQUEST] * 3)

    async def test_visible_prefix_survives_without_replay_or_failed_reasoning_tail(self):
        tool = event("response.output_item.done", item={"type": "function_call", "call_id": "call_1"})
        prefix = reasoning(0) + TEXT + tool
        tail = reasoning(1) + b": ping\r\n\r\n" + reasoning(2)
        for chunks in ([prefix, tail, FAILED], [prefix + tail + FAILED]):
            with self.subTest(blocks=len(chunks)):
                client, attempts = self.proxy(chunks)
                response = await client.post("/v1/responses", content=REQUEST)
                self.assertEqual(attempts, [REQUEST])
                self.assertEqual(response.content, prefix + FAILED)

    async def test_disabled_retry_still_protects_history(self):
        client, attempts = self.proxy([reasoning(1), FAILED], retry=False)
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertEqual(response.content, FAILED)

    async def test_compatibility_adapter_and_fragmented_events(self):
        added = b'event: response.output_item.added\r\ndata: {"item":{"type":"reasoning"}}\r\n\r\n'
        raw = TEXT + added + reasoning(1).replace(b"\n", b"\r\n") + FAILED
        client, attempts = self.proxy([raw[i:i+1] for i in range(len(raw))], adapter=DeepSeekDSMLProtocol())
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertEqual(response.content, TEXT + FAILED)

    async def test_successful_large_reasoning_is_preserved_in_order(self):
        records = [reasoning(i, 128 * 1024) for i in range(65)]
        chunks = records + [TEXT, reasoning(100), DONE]
        client, attempts = self.proxy(chunks)
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertEqual(len(response.content), sum(map(len, chunks)))
        self.assertEqual(response.content, b"".join(chunks))

    async def test_failure_snapshot_cannot_reintroduce_the_discarded_tail(self):
        message = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Hi"}]}
        old = json.loads(reasoning(0)[6:])["item"]
        tail = json.loads(reasoning(1)[6:])["item"]
        failed = event("response.failed", response={"status": "failed", "output": [old, message, tail]})
        client, attempts = self.proxy([TEXT, reasoning(1), failed])
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertEqual(json.loads(response.content[len(TEXT) + 6:])["response"]["output"], [old, message])

    async def test_invisible_scaffolding_does_not_release_reasoning(self):
        scaffolding = [event("response.in_progress"), event("response.output_text.delta", delta="  "),
                       event("response.output_item.done", item={"type": "message", "content": []})]
        for terminal in (FAILED, event("error", message="busy"), event("response.incomplete"), b""):
            with self.subTest(terminal=terminal):
                client, attempts = self.proxy([TEXT, reasoning(1), *scaffolding, terminal])
                response = await client.post("/v1/responses", content=REQUEST)
                self.assertEqual(attempts, [REQUEST])
                self.assertEqual(response.content, TEXT + terminal)

    async def test_transport_error_closes_spill_before_retry(self):
        original = tempfile.SpooledTemporaryFile
        handles = []

        def spool(**kwargs):
            handles.append(original(**kwargs))
            return handles[-1]

        client, attempts = self.proxy([reasoning(1), reasoning(2), httpx.ReadError("connection lost")])
        with patch("local_proxy.core.SSE_RETRY_PREFLIGHT_BYTES", 100), patch.object(tempfile, "SpooledTemporaryFile", spool):
            response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(response.content, TEXT + DONE)
        self.assertEqual(attempts, [REQUEST, REQUEST])
        self.assertTrue(handles and all(f.closed for f in handles))

    async def test_successful_tool_and_bare_cr_preserve_original_bytes(self):
        tool = event("response.output_item.done", item={"type": "function_call", "call_id": "call_1"})
        raw = (reasoning(1) + tool).replace(b"\n", b"\r") + DONE
        client, attempts = self.proxy([raw[i:i+3] for i in range(0, len(raw), 3)])
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertEqual(response.content, raw)

    async def test_completed_tool_is_not_replayed_and_later_reasoning_is_not_committed(self):
        tool = event("response.output_item.done", item={"type": "custom_tool_call", "call_id": "call_1"})
        client, attempts = self.proxy([reasoning(1), tool, reasoning(2), FAILED])
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertEqual(response.content, reasoning(1) + tool + FAILED)

    async def test_done_only_text_is_not_swallowed_by_a_later_failure(self):
        visible = event("response.output_text.done", text="visible")
        client, attempts = self.proxy([reasoning(1), visible, reasoning(2), FAILED])
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertEqual(response.content, reasoning(1) + visible + FAILED)

    async def test_cancellation_while_spilled_closes_both_stream_and_file(self):
        waiting, closed = asyncio.Event(), asyncio.Event()

        async def stalled():
            try:
                waiting.set()
                await asyncio.Event().wait()
                yield FAILED
            finally:
                closed.set()

        with tempfile.SpooledTemporaryFile(max_size=32) as spool:
            with patch.object(tempfile, "SpooledTemporaryFile", return_value=spool):
                stream = defer_reasoning(reasoning(0), stalled(), memory_limit=32, on_reasoning=None,
                                         wait_for_io=_await_cancellation_safe)
                task = asyncio.create_task(anext(stream))
                try:
                    await asyncio.wait_for(waiting.wait(), 3)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                self.assertTrue(task.cancelled())
                self.assertTrue(closed.is_set())
                self.assertTrue(spool.closed)

    async def test_counts_upstream_bytes_once_including_discarded_frames(self):
        run = [reasoning(1), reasoning(2), FAILED]
        with tempfile.TemporaryDirectory() as temp:
            store = UsageStore(Path(temp) / "usage.sqlite3")
            client, attempts = self.proxy(run, store=store)
            response = await client.post("/v1/responses", content=REQUEST)
            self.assertEqual(response.content, TEXT + DONE)
            self.assertEqual(attempts, [REQUEST, REQUEST])
            item, = store.request_history(status="succeeded")["items"]
            detail = store.request_timeline(item["timeline_key"], ProviderRouter((codex_provider(),)))
            self.assertEqual(detail["traffic"]["attempt_send_bytes"], len(REQUEST) * 2)
            self.assertEqual(detail["traffic"]["response_read_bytes"], sum(map(len, run)) + len(TEXT + DONE))
