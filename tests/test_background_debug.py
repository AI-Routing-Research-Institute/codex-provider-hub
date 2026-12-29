import asyncio
import base64
import contextlib
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx

from local_proxy.background_debug import BackgroundRequestDebugStore
from local_proxy.request_debug import RequestDebugStore
from local_proxy.core import ProviderRouter, ProxyProvider, UsageStore, create_proxy_app
from local_proxy.protocols.deepseek_dsml import DeepSeekDSMLProtocol
from local_proxy.server import ProxyProfile
from local_proxy import codex_profile, claude_profile
from local_proxy.shared_settings import SharedRuntimeCoordinator, SharedSettingsStore, load_protocol_settings


def session(store, request_id=1):
    return store.start_request(run_id=store.run_id, request_id=request_id, started_at=100.0+request_id,
                               method="POST", path="/v1/responses", query="", thread_id="thread",
                               session_name="test", headers={"Authorization": "secret"})


def attempt(s):
    return s.attempt(attempt=1, provider_id="test", url="https://offline.invalid/responses",
                     headers={"Authorization": "secret"}, body=b'{"model":"test"}')


class BackgroundDebugTests(unittest.TestCase):
    def make_store(self, root, **kwargs):
        store = BackgroundRequestDebugStore(root / "debug.sqlite3", **kwargs)
        self.addCleanup(store.close)
        return store

    def test_complete_ordered_bodies_close_and_legacy_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "debug.sqlite3"
            legacy = RequestDebugStore(path)
            old = session(legacy)
            a = attempt(old)
            # Recreate the pre-chunks database representation, including TEXT concatenation.
            with contextlib.closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE debug_attempts SET response_body=?,response_bytes=? WHERE request_key=?",
                           ("旧响应", len("旧响应".encode()), old.key))
            old.finish(finished_at=102, state="succeeded")
            store = self.make_store(Path(tmp))
            sessions = [session(store, i) for i in (2, 3, 4)]
            raw = "中文响应".encode() * 12000
            for s in sessions:
                s.body(b"original request")
                a = attempt(s)
                a.set_response(status_code=200, headers={"set-cookie": "secret"})
                for index in range(0, len(raw), 13):
                    a.response(raw[index:index+13])
                    a.forwarded(raw[index:index+13])
                    if a.should_flush():
                        a.flush()
                a.finish(state="succeeded")
                s.finish(finished_at=106, state="succeeded", outcome="succeeded")
            store.close()
            self.assertEqual(store.status()["pending_bytes"], 0)
            for s in sessions:
                detail = store.get(s.key)
                self.assertEqual(detail["state"], "succeeded")
                self.assertIsNone(detail["capture_error"])
                row = detail["attempts"][0]
                self.assertEqual(base64.b64decode(row["response_body"]["base64"]), raw)
                self.assertEqual(base64.b64decode(row["forwarded_body"]["base64"]), raw)
                self.assertEqual(row["response_headers"]["set-cookie"], "<redacted>")
                self.assertEqual(detail["request_headers"]["Authorization"], "<redacted>")
            self.assertEqual(store.get(old.key)["attempts"][0]["response_body"]["text"], "旧响应")
            with contextlib.closing(sqlite3.connect(path)) as db, db:
                self.assertGreater(db.execute("SELECT count(*) FROM debug_body_chunks").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM debug_body_chunks WHERE typeof(data)!='blob'").fetchone()[0], 0)

    def test_request_body_and_failure_metadata_are_flushed(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = self.make_store(Path(tmp))
            s = session(store)
            s.body(b'{"partial":"request"}')
            s.update(body_capture_state="partial")
            s.update(exception_type="TypeError", exception_message="safe diagnostic")
            s.finish(finished_at=102, state="failed", outcome="failed")
            store.drain()

            detail = store.get(s.key)
            self.assertEqual(detail["body_capture_state"], "partial")
            self.assertEqual(detail["exception_type"], "TypeError")
            self.assertEqual(detail["exception_message"], "safe diagnostic")
            self.assertEqual(detail["request_body"]["text"], '{"partial":"request"}')

    def test_per_body_limit_and_pagination_preserve_older_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = self.make_store(Path(tmp), max_body_bytes=1024, page_limit=2)
            for index in (1, 2, 3):
                s = session(store, index)
                s.body(b"q"*1100)
                a = attempt(s)
                for _ in range(5):
                    a.response("中文".encode()*100)
                    a.forwarded(b"x"*600)
                    a.flush()
                a.finish(state="succeeded")
                s.finish(state="succeeded")
            store.drain()
            self.assertEqual(len(store.list()), 2)
            d = store.get(s.key)
            self.assertTrue(d["request_body"]["truncated"])
            for direction in ("response_body", "forwarded_body"):
                self.assertEqual(d["attempts"][0][direction]["bytes"], 1024)
                self.assertTrue(d["attempts"][0][direction]["truncated"])
            with contextlib.closing(sqlite3.connect(store.path)) as db, db:
                self.assertGreater(db.execute("SELECT count(*) FROM debug_body_chunks WHERE request_key=?",
                                              (store.run_id+":1",)).fetchone()[0], 0)
            store.clear()
            with contextlib.closing(sqlite3.connect(store.path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM debug_body_chunks").fetchone()[0], 0)

    def test_capacity_is_no_longer_an_automatic_deletion_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = self.make_store(Path(tmp))
            for index in (1, 2, 3):
                s = session(store, index)
                a = attempt(s)
                a.response(b"x"*220000)
                a.forwarded(b"y"*220000)
                a.finish(state="succeeded")
                s.finish(state="succeeded")
            store.drain()
            self.assertEqual([x["request_id"] for x in store.list()], [3, 2, 1])
            with contextlib.closing(sqlite3.connect(store.path)) as db, db:
                self.assertGreater(db.execute("SELECT sum(body_bytes+response_bytes+forwarded_bytes) FROM debug_attempts").fetchone()[0], 1024*1024)

    def test_queue_overflow_and_failed_write_are_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = self.make_store(Path(tmp), max_queue_bytes=32)
            s = session(store)
            store.drain()
            with self.assertLogs("local_proxy.background_debug", level="WARNING"):
                s.body(b"x"*100)
            self.assertEqual(store.status()["dropped_events"], 1)
            self.assertTrue(store.status()["last_error"])
            # Even an idle queue persists the overflow warning without another request.
            store.drain()
            self.assertTrue(store.get(s.key)["capture_error"])
            other = session(store, 2)
            other.finish(state="succeeded")
            store.drain()
            with mock.patch.object(store._store, "update_request", side_effect=sqlite3.OperationalError("test")):
                with self.assertLogs("local_proxy.background_debug", level="ERROR"):
                    other.update(phase="test")
                    store.drain()
            self.assertIn("后台写入失败", store.status()["last_error"])

    def test_rollback_stops_stale_attempt_writes_and_recovers_for_new_requests(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = self.make_store(Path(tmp))
            first = session(store)
            failed_attempt = attempt(first)
            store.drain()
            original_write = store._store.write_batch
            calls = 0

            @contextlib.contextmanager
            def fail_commit_once():
                nonlocal calls
                calls += 1
                with original_write():
                    yield
                    if calls == 1:
                        raise sqlite3.OperationalError("simulated transaction rollback")

            with mock.patch.object(store._store, "write_batch", side_effect=fail_commit_once):
                with self.assertLogs("local_proxy.background_debug", level="ERROR"):
                    failed_attempt.response(b"rolled back")
                    failed_attempt.flush()
                    store.drain()
            failed_attempt.response(b"must not be stored")
            failed_attempt.finish(state="succeeded")
            first.finish(state="succeeded")
            second = session(store, 2)
            good_attempt = attempt(second)
            good_attempt.response(b"new request only")
            good_attempt.finish(state="succeeded")
            second.finish(state="succeeded")
            store.drain()
            detail = store.get(first.key)
            self.assertEqual(detail["state"], "incomplete")
            self.assertTrue(detail["capture_error"])
            self.assertEqual(detail["attempts"][0]["response_body"]["bytes"], 0)
            self.assertEqual(store.get(second.key)["attempts"][0]["response_body"]["text"], "new request only")
            self.assertEqual(store.status()["write_failures"], 1)

    def test_legacy_schema_migrates_text_byte_counts_and_accepts_new_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "debug.sqlite3"
            old_store = RequestDebugStore(path)
            old = session(old_store)
            a = attempt(old)
            a.finish(state="succeeded")
            old.finish(state="succeeded")
            with contextlib.closing(sqlite3.connect(path)) as db, db:
                db.execute("DROP TABLE debug_body_chunks")
                db.execute("DROP INDEX IF EXISTS debug_requests_retention_meta")
                db.execute("DROP INDEX IF EXISTS debug_attempts_retention_meta")
                for table, fields in (("debug_requests", ("body_bytes", "capture_error")),
                                      ("debug_attempts", ("body_bytes", "response_bytes", "forwarded_bytes"))):
                    for field in fields:
                        db.execute(f"ALTER TABLE {table} DROP COLUMN {field}")
                db.execute("UPDATE debug_requests SET request_body=?", ("中文",))
                db.execute("UPDATE debug_attempts SET response_body=?,forwarded_body=?", ("旧响应", "转发"))
            store = RequestDebugStore(path)
            store.append_attempt_response(old.key, a.attempt_id, b"+new")
            detail = store.get(old.key)
            self.assertEqual(detail["request_body_bytes"], len("中文".encode()))
            self.assertEqual(detail["attempts"][0]["response_body"]["text"], "旧响应+new")
            with contextlib.closing(sqlite3.connect(path)) as db:
                row = db.execute("SELECT body_bytes,response_bytes,forwarded_bytes FROM debug_attempts").fetchone()
            self.assertEqual(row, (len(b'{"model":"test"}'), len("旧响应+new".encode()), len("转发".encode())))


class BackgroundForwardingTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_conversion_failure_keeps_emitted_identity_and_sequence(self):
        roots = [
            {"id": "chatcmpl_upstream", "choices": [{"delta": {"content": "hello"}}]},
            {"id": "chatcmpl_upstream", "choices": [{"delta": {"tool_calls": [{"index": -1}]}}]},
        ]
        async def stream():
            for root in roots:
                yield b"data: " + json.dumps(root).encode() + b"\n\n"
        output = b"".join([part async for part in DeepSeekDSMLProtocol().transform_stream(
            b"", stream(), request_body=b'{"model":"deepseek-test","input":[]}', model="deepseek-test")])
        events = [json.loads(line[6:]) for line in output.splitlines()
                  if line.startswith(b"data: ") and line != b"data: [DONE]"]
        self.assertEqual(events[-1]["type"], "response.failed")
        self.assertEqual(events[-1]["response"]["id"], events[0]["response"]["id"])
        self.assertTrue(events[-1]["response"]["id"].startswith("resp_chat_"))
        sequences = [event["sequence_number"] for event in events]
        self.assertEqual(sequences, sorted(set(sequences)))

    async def test_both_application_shutdown_paths_flush_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            for unified in (False, True):
                store = BackgroundRequestDebugStore(Path(tmp) / f"{unified}.sqlite3")
                async with httpx.AsyncClient() as upstream:
                    if unified:
                        profiles = [ProxyProfile(service_id=service, service_name=service,
                            router=ProviderRouter(()), upstream_client=upstream,
                            request_debug_store=store if service == "codex" else None,
                            owns_client=False) for service in ("codex", "claude")]
                        app = create_proxy_app(codex_profile=profiles[0], claude_profile=profiles[1])
                    else:
                        app = create_proxy_app(ProviderRouter(()), client=upstream, request_debug_store=store)
                    async with app.router.lifespan_context(app):
                        s = session(store)
                        a = attempt(s)
                        a.response(b"tail before shutdown")
                        a.finish(state="succeeded")
                        s.finish(state="succeeded")
                    self.assertEqual(store.status()["pending_events"], 0)
                    self.assertEqual(store.get(s.key)["attempts"][0]["response_body"]["text"], "tail before shutdown")

    async def test_sse_crlf_split_and_first_chunk_not_held_for_next_network_read(self):
        from local_proxy.protocols.deepseek_dsml import _sse_events
        raw=b'data: {"type":"response.created"}\r\n\r\ndata: {"type":"response.completed"}\r\n\r\n'
        for index in range(1,len(raw)):
            async def rest():
                yield raw[index:]
            self.assertEqual(b"".join([x async for x in _sse_events(raw[:index],rest())]),raw.replace(b"\r\n",b"\n"))
        waiting=asyncio.Event()
        async def stalled():
            await waiting.wait()
            yield b""
        output=_sse_events(b'data: first\n\n',stalled())
        self.assertEqual(await asyncio.wait_for(anext(output),1),b'data: first\n\n')
        await output.aclose()

    async def test_runtime_toggle_default_persistence_and_protocol_independence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/"source.sqlite3"
            source.touch()
            def build():
                with mock.patch.object(codex_profile,"load_local_proxy_providers",return_value=()), \
                     mock.patch.object(claude_profile,"load_claude_proxy_providers",return_value=()), \
                     mock.patch.object(codex_profile.httpx,"AsyncClient"), \
                     mock.patch.object(codex_profile,"CurlClient"), \
                     mock.patch.object(claude_profile,"ClaudeCurlClient"):
                    return (codex_profile.build_codex_profile(database=source,port=17890,data_root=root),
                            claude_profile.build_claude_profile(database=source,port=17890,data_root=root))
            codex,claude=build()
            for profile in (codex,claude):
                profile.load_runtime_database=lambda _:()
                profile.apply_runtime_database=lambda *_:None
                self.assertFalse(profile.runtime_metadata()["full_request_logging_enabled"])
            shared=SharedSettingsStore(path=root/"shared.json")
            SharedRuntimeCoordinator(shared,(codex,claude),active_port=17890)
            app=create_proxy_app(codex_profile=codex,claude_profile=claude)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://testserver") as client:
                for protocol in ("codex","claude"):
                    config=(await client.get(f"/control/{protocol}/api/ui-config")).json()
                    self.assertTrue(config["features"]["full_request_logging"])
                    for enabled in (True,False,True):
                        payload={"port":17890,"database_path":str(source),"full_request_logging_enabled":enabled}
                        response=await client.post(f"/control/{protocol}/api/runtime-settings",json=payload,headers={"X-Local-Proxy-Control":"1"})
                        self.assertEqual(response.status_code,200)
                        self.assertIs(response.json()["full_request_logging_enabled"],enabled)
                        self.assertIs(load_protocol_settings(root/f"{protocol}-settings.json")["full_request_logging_enabled"],enabled)
                    before=shared.snapshot()
                    for invalid in ("false",0,1,None):
                        response=await client.post(f"/control/{protocol}/api/runtime-settings",
                            json={**payload,"port":18888,"full_request_logging_enabled":invalid},headers={"X-Local-Proxy-Control":"1"})
                        self.assertEqual(response.status_code,422)
                        self.assertEqual(shared.snapshot(),before)
                    if protocol=="codex":
                        self.assertFalse(claude.runtime_metadata()["full_request_logging_enabled"])
                reloaded=build()
                self.assertTrue(all(p.runtime_metadata()["full_request_logging_enabled"] for p in reloaded))

    async def test_slow_writer_never_blocks_reply_and_snapshot_keeps_full_log(self):
        started, release = threading.Event(), threading.Event()
        raw = b'data: {"type":"response.completed","response":{"status":"completed","model":"gpt-test","usage":{"input_tokens":1,"output_tokens":2,"total_tokens":3}}}\n\n'
        with tempfile.TemporaryDirectory() as tmp:
            store = BackgroundRequestDebugStore(Path(tmp)/"debug.sqlite3")
            original = store._store.start_request
            def slow(*args, **kwargs):
                started.set()
                release.wait(5)
                return original(*args, **kwargs)
            store._store.start_request = slow
            settings = {"full_request_logging_enabled": True}
            usage = UsageStore(Path(tmp)/"usage.sqlite3")
            def handle(request):
                settings["full_request_logging_enabled"] = False
                return httpx.Response(200, headers={"content-type":"text/event-stream"}, content=raw)
            try:
                async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as upstream:
                    app = create_proxy_app(ProviderRouter((ProxyProvider("mock","Mock","https://offline.invalid",True,api_key="test"),)),
                        client=upstream, usage_store=usage, request_debug_store=store,
                        runtime_settings_snapshot=lambda:dict(settings))
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://testserver") as client:
                        response = await asyncio.wait_for(client.post("/v1/responses",json={"model":"gpt-test","input":[]}),1)
                        self.assertEqual(response.content,raw)
                        response_finished_at = time.time()
                        self.assertTrue(await asyncio.to_thread(started.wait, 1))
                        self.assertEqual(usage.request_history()["total_count"],1)
                        self.assertGreater(store.status()["pending_events"],0)
                        release.set()
                        await asyncio.to_thread(store.drain)
                        detail=store.get(store.list()[0]["debug_id"])
                        self.assertEqual(detail["state"],"succeeded")
                        self.assertLessEqual(detail["attempts"][0]["started_at"], round(response_finished_at * 1000))
                        self.assertLessEqual(detail["attempts"][0]["finished_at"], round(response_finished_at * 1000))
                        self.assertEqual(detail["attempts"][0]["forwarded_body"]["text"],raw.decode())
                        # Disabled requests keep usage but never call the debug producer.
                        with mock.patch.object(store,"start_request",side_effect=AssertionError("must be off")):
                            self.assertEqual((await client.post("/v1/responses",json={"model":"gpt-test","input":[]})).content,raw)
                        self.assertEqual(usage.request_history()["total_count"],2)
            finally:
                release.set()
                await asyncio.to_thread(store.close)

    async def test_gpt_deltas_skip_redundant_adapter_parsing_and_stream_immediately(self):
        adapter=DeepSeekDSMLProtocol()
        created=b'data: {"type":"response.created","response":{"id":"resp_native","model":"gpt-test"}}\n\n'
        delta=b'data: {"type":"response.output_text.delta","delta":"hello"}\n\n'
        terminal=b'data: {"type":"response.completed","response":{"id":"resp_native","status":"completed","model":"gpt-test"}}\n\n'
        release=asyncio.Event()
        async def source():
            yield delta*100
            await release.wait()
            yield terminal
        output=adapter.transform_stream(created,source(),request_body=b'{"model":"gpt-test","input":[]}',model="gpt-test")
        from local_proxy.protocols import deepseek_dsml
        original=deepseek_dsml._event_parts
        with mock.patch.object(deepseek_dsml,"_event_parts",wraps=original) as parse:
            first=await asyncio.wait_for(anext(output),1)
            self.assertEqual(first,created)
            chunks=[first]
            for _ in range(100):chunks.append(await asyncio.wait_for(anext(output),1))
            release.set()
            chunks.extend([x async for x in output])
        self.assertEqual(b"".join(chunks),created+delta*100+terminal)
        self.assertLess(parse.call_count,110)
