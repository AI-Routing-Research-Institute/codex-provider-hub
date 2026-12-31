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

    async def test_unfinished_message_is_visible_but_does_not_commit_reasoning(self):
        for phase in ("commentary", "final_answer"):
            added = event("response.output_item.added", item={
                "id": "m", "type": "message", "role": "assistant", "phase": phase, "content": [],
            })
            prefix = added + event("response.output_text.delta", item_id="m", delta="A")
            for retry in (False, True):
                for terminal in (FAILED, b"data: [DONE]\n\n", b""):
                    with self.subTest(phase=phase, retry=retry, terminal=terminal):
                        chunks = [reasoning(1), prefix, terminal]
                        client, attempts = self.proxy(chunks if retry else [b"".join(chunks)], retry=retry)
                        response = await client.post("/v1/responses", content=REQUEST)
                        self.assertEqual(attempts, [REQUEST])
                        self.assertEqual(response.content, prefix + terminal)

    async def test_live_message_and_reasoning_progress_do_not_wait_for_completion(self):
        progress = [event("response.output_item.added", item={"type": "reasoning", "id": "rs_1"}),
                    event("response.reasoning_summary_part.added", part={"type": "summary_text"}),
                    event("response.reasoning_summary_text.delta", delta="progress")]
        added = event("response.output_item.added", item={"type": "message", "content": []})
        message = event("response.output_item.done", item={
            "type": "message", "status": "completed", "content": [{"type": "output_text", "text": "ok"}],
        })
        frames = progress + [reasoning(1), added, TEXT, message, reasoning(2), FAILED]
        consumed = []

        async def upstream():
            for frame in frames[1:]:
                consumed.append(frame)
                yield frame

        stream = defer_reasoning(frames[0], upstream(), memory_limit=64, on_reasoning=None,
                                 wait_for_io=_await_cancellation_safe)
        self.addAsyncCleanup(stream.aclose)
        for i, expected in enumerate(progress + [added, TEXT]):
            self.assertEqual(await anext(stream), expected)
            self.assertEqual(len(consumed), i if i < len(progress) else i + 1)
        self.assertEqual(b"".join([part async for part in stream]), FAILED)

    async def test_completed_message_does_not_make_a_failed_attempt_durable(self):
        for phase in ("commentary", "final_answer"):
            item = {"type": "message", "role": "assistant", "phase": phase, "status": "completed",
                    "content": [{"type": "output_text", "text": "Here is the answer."}]}
            message = event("response.output_item.done", item=item)
            encrypted = reasoning(1, 1024 * 1024)
            for terminal in (FAILED, b"data: [DONE]\n\n", b"", DONE):
                with self.subTest(phase=phase, terminal=terminal):
                    client, attempts = self.proxy([encrypted, TEXT, message, terminal])
                    response = await client.post("/v1/responses", content=REQUEST)
                    self.assertEqual(attempts, [REQUEST])
                    expected = TEXT + (encrypted + message if terminal == DONE else b"") + terminal
                    self.assertEqual(len(response.content), len(expected))
                    self.assertEqual(response.content, expected)

    async def test_failure_snapshot_including_a_paired_message_does_not_restore_reasoning(self):
        item = {"type": "message", "role": "assistant", "content": [{"text": "hi"}]}
        failed = event("response.failed", response={"output": [json.loads(reasoning(1)[6:])["item"], item]})
        client, attempts = self.proxy([reasoning(1), TEXT, event("response.output_item.done", item=item), failed])
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertNotIn(b"encrypted_content", response.content)
        self.assertTrue(response.content.startswith(TEXT))

    async def test_truncated_function_neither_executes_nor_blocks_safe_retry(self):
        broken = event("response.output_item.done", item={
            "type": "function_call", "id": "fc", "call_id": "call", "name": "example",
            "status": "incomplete", "arguments": '{"value":',
        })
        for retry in (False, True):
            for together in (False, True):
                with self.subTest(retry=retry, together=together):
                    parts = [reasoning(1, SSE_RETRY_PREFLIGHT_BYTES + 1 if together else 128), broken, FAILED]
                    client, attempts = self.proxy([b"".join(parts)] if together else parts, retry=retry, unified=True)
                    response = await client.post("/v1/responses", content=REQUEST)
                    self.assertEqual(attempts, [REQUEST] * (2 if retry else 1))
                    self.assertEqual(response.content, TEXT + DONE if retry else FAILED)
                    # A client persisting every done item has nothing to append to the next request.
                    await client.post("/v1/responses", content=REQUEST)
                    self.assertTrue(all(body == REQUEST for body in attempts))

    async def test_possibly_actionable_calls_are_never_replayed(self):
        for fields in ({"type": "function_call", "arguments": "{}"},
                       {"type": "function_call", "status": "completed", "arguments": "{}"},
                       {"type": "function_call", "status": "incomplete", "arguments": "{}"},
                       {"type": "mcp_call", "status": "incomplete"}):
            with self.subTest(fields=fields):
                tool = event("response.output_item.done", item={"call_id": "call", **fields})
                client, attempts = self.proxy([reasoning(1), tool, FAILED])
                response = await client.post("/v1/responses", content=REQUEST)
                self.assertEqual(attempts, [REQUEST])
                self.assertEqual(response.content.count(tool), 1)
                committed = fields.get("status") != "incomplete"
                self.assertEqual(reasoning(1) in response.content, committed)

    async def test_marker_or_eof_without_completed_recovers_only_before_output(self):
        for terminal in (b"data: [DONE]\n\n", b""):
            for retry, prefix in ((True, b""), (False, b""), (True, TEXT)):
                with self.subTest(retry=retry, terminal=terminal, prefix=prefix), tempfile.TemporaryDirectory() as temp:
                    store = UsageStore(Path(temp) / "usage.sqlite3")
                    client, attempts = self.proxy([prefix + reasoning(1) + terminal], retry=retry, store=store)
                    response = await client.post("/v1/responses", content=REQUEST)
                    recover = retry and not prefix
                    self.assertEqual(attempts, [REQUEST] * (2 if recover else 1))
                    self.assertEqual(response.content, TEXT + DONE if recover else prefix + terminal)
                    status = "succeeded" if recover else "failed"
                    item, = store.request_history(status=status)["items"]
                    self.assertEqual(item["retry_count"], int(recover))
                    if not recover:
                        self.assertEqual(item["error_kind"], "malformed_response")

    async def test_empty_body_and_unterminated_last_frame_cannot_commit(self):
        for chunks in ([], [reasoning(1), DONE.rstrip()], [reasoning(1), DONE[:-1]],
                       [reasoning(1), DONE[:24]]):
            with self.subTest(chunks=chunks):
                client, attempts = self.proxy(chunks)
                response = await client.post("/v1/responses", content=REQUEST)
                self.assertEqual(attempts, [REQUEST, REQUEST])
                self.assertEqual(response.content, TEXT + DONE)
        client, attempts = self.proxy([reasoning(1), TEXT, DONE[:-1]])
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertNotIn(b"encrypted_content", response.content)
        self.assertTrue(response.content.startswith(TEXT))

    async def test_completed_before_marker_keeps_successful_reasoning(self):
        for retry in (True, False):
            raw = reasoning(1) + DONE + b"data: [DONE]\n\n"
            client, attempts = self.proxy([raw], retry=retry)
            response = await client.post("/v1/responses", content=REQUEST)
            self.assertEqual(attempts, [REQUEST])
            self.assertEqual(response.content, reasoning(1) + DONE)

    async def test_live_numbered_frames_remain_monotonic_across_spilled_reasoning(self):
        r = json.loads(reasoning(1)[6:])["item"]
        frames = [event("response.output_item.done", sequence_number=5, item=r),
                  event("response.output_text.delta", sequence_number=6, delta="  abc"),
                  event("response.output_text.done", sequence_number=7, text="  abc"),
                  event("response.output_item.done", sequence_number=8, item={
                      "type": "message", "content": [{"text": "  abc"}], "status": "completed",
                  }), DONE]
        with patch("local_proxy.core.SSE_RETRY_PREFLIGHT_BYTES", 40):
            client, attempts = self.proxy(frames)
            response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        events = [json.loads(line[6:]) for line in response.content.splitlines() if line]
        self.assertEqual([ev.get("sequence_number") for ev in events], [5, 6, 7, 8, None])
        self.assertEqual(events[0]["delta"], "  abc")
        self.assertEqual(events[2]["item"], r)
        self.assertEqual(events[3]["item"]["type"], "message")

    async def test_only_actual_held_activity_produces_non_persisted_progress(self):
        now = 0.0

        async def upstream():
            nonlocal now
            for i in range(3):
                now += 0.6
                yield reasoning(i)
            yield FAILED

        with patch("local_proxy.protocols.responses_reasoning.monotonic", lambda: now):
            stream = defer_reasoning(TEXT, upstream(), memory_limit=64, on_reasoning=lambda: True,
                                     wait_for_io=_await_cancellation_safe)
            body = b"".join([part async for part in stream])
        self.assertTrue(body.startswith(TEXT) and body.endswith(FAILED))
        self.assertNotIn(b"encrypted_content", body)
        self.assertEqual(body.count(b'"type":"response.in_progress"'), 3)

    async def test_held_progress_resumes_after_preflight_ends_in_middle_of_run(self):
        now = 0.0
        preflighting = True

        async def upstream():
            nonlocal now, preflighting
            yield TEXT
            preflighting = False
            now += 0.6
            yield reasoning(2)
            yield FAILED

        with patch("local_proxy.protocols.responses_reasoning.monotonic", lambda: now):
            stream = defer_reasoning(reasoning(1), upstream(), memory_limit=64, on_reasoning=lambda: not preflighting,
                                     wait_for_io=_await_cancellation_safe)
            parts = [part async for part in stream]
        self.assertEqual(parts, [TEXT, event("response.in_progress"), FAILED])

    async def test_partial_function_in_failed_snapshot_does_not_restore_pending_reasoning(self):
        pending = json.loads(reasoning(1)[6:])["item"]
        partial = {"type": "function_call", "status": "incomplete", "arguments": '{"n":'}
        failed = event("response.failed", response={"status": "failed", "output": [pending, partial]})
        client, attempts = self.proxy([TEXT, reasoning(1), failed])
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertEqual(json.loads(response.content[len(TEXT) + 6:])["response"]["output"], [partial])

    async def test_server_tool_already_started_cannot_be_replayed(self):
        added = event("response.output_item.added", item={"type": "mcp_call", "status": "in_progress"})
        client, attempts = self.proxy([reasoning(1), added, FAILED])
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertEqual(response.content, added + FAILED)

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
                # Deltas and comments stay live. The first reasoning item belongs to the
                # tool; the later two items have no completed output to attach to.
                self.assertEqual(response.content, TEXT + reasoning(0) + tool + b": ping\r\n\r\n" + FAILED)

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
        self.assertEqual(response.content, TEXT + added.replace(b"\r\n", b"\n") + FAILED)

    async def test_successful_large_reasoning_preserves_done_order_while_streaming_text(self):
        records = [reasoning(i, 128 * 1024) for i in range(65)]
        chunks = records + [TEXT, reasoning(100), DONE]
        client, attempts = self.proxy(chunks)
        response = await client.post("/v1/responses", content=REQUEST)
        self.assertEqual(attempts, [REQUEST])
        self.assertEqual(len(response.content), sum(map(len, chunks)))
        self.assertEqual(response.content, TEXT + b"".join(records) + reasoning(100) + DONE)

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
                self.assertEqual(response.content, TEXT + b"".join(scaffolding) + terminal)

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
        # output_text.done finishes a content part, not an assistant message.
        self.assertEqual(response.content, visible + FAILED)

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
