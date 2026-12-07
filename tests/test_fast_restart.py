import asyncio
import contextlib
import http.client
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from types import SimpleNamespace

import httpx

from local_proxy import application, startup
from local_proxy.core import LocalProxyServer, ProviderRouter, ProxyProvider, UsageStore, create_proxy_app
from local_proxy.shutdown import RestartShutdown, close_resource


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class RestartForwardingTests(unittest.TestCase):
    def run_slow_request(self, streaming, claude=False):
        with tempfile.TemporaryDirectory() as directory:
            entered, upstream_closed, downstream_started = threading.Event(), threading.Event(), threading.Event()
            upstream_calls = []
            result = {}

            class SlowStream(httpx.AsyncByteStream):
                async def __aiter__(self):
                    yield b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n'
                    entered.set()
                    try:
                        await asyncio.sleep(120)
                    finally:
                        upstream_closed.set()
                async def aclose(self):
                    upstream_closed.set()

            async def upstream(request):
                upstream_calls.append(request.url.path)
                if streaming:
                    return httpx.Response(200, headers={"Content-Type":"text/event-stream"}, stream=SlowStream())
                entered.set()
                try:
                    await asyncio.sleep(120)
                finally:
                    upstream_closed.set()
                return httpx.Response(200, json={"output":[]})

            provider = ProxyProvider(provider_id="fixture", name="Fixture", base_url="https://offline.invalid/v1", api_key="fixture", is_cc_switch_current=True)
            router = ProviderRouter((provider,))
            usage = UsageStore(Path(directory) / "usage.db")
            upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
            if claude:
                from local_proxy.server import ProxyProfile
                app = create_proxy_app(
                    codex_profile=ProxyProfile(service_id="codex", service_name="codex", router=ProviderRouter(()), upstream_client=upstream_client, owns_client=False),
                    claude_profile=ProxyProfile(service_id="claude", service_name="claude", router=router, upstream_client=upstream_client, usage_store=usage,
                        allowed_proxy_paths=frozenset({"messages", "messages/count_tokens"}), owns_client=False))
            else:
                app = create_proxy_app(router, client=upstream_client, usage_store=usage)
            server = LocalProxyServer(port=free_port(), application=app)
            server.start()

            def client_request():
                connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=4)
                try:
                    connection.request("POST", "/v1/messages" if claude else "/v1/responses", body=b'{"model":"test","input":"fixture"}', headers={"Content-Type":"application/json"})
                    response = connection.getresponse()
                    result["status"] = response.status
                    result["retry_after"] = response.getheader("Retry-After")
                    if streaming:
                        result["first_byte"] = response.read(1)
                        downstream_started.set()
                    result["body"] = response.read()
                except (OSError, http.client.HTTPException) as exc:
                    result["error"] = type(exc).__name__
                finally:
                    connection.close()

            client = threading.Thread(target=client_request)
            client.start()
            try:
                self.assertTrue(entered.wait(3), result)
                if streaming:
                    self.assertTrue(downstream_started.wait(3), result)
                with mock.patch("local_proxy.core._finalize_stream_captures", side_effect=AssertionError("restart must not estimate tokens")):
                    started = time.perf_counter()
                    server.request_stop(fast=True)
                    self.assertTrue(server.stop(timeout=1.5))
                    elapsed = time.perf_counter() - started
                client.join(timeout=2)
                self.assertFalse(client.is_alive())
                self.assertTrue(upstream_closed.is_set())
                self.assertLess(elapsed, 1.5)
                self.assertEqual(len(upstream_calls), 1)
                if streaming:
                    self.assertEqual(result["status"], 200)
                    self.assertEqual(result["first_byte"], b"d")
                    self.assertIn("error", result)
                else:
                    self.assertEqual(result["status"], 503)
                    self.assertEqual(result["retry_after"], "1")
                with contextlib.closing(sqlite3.connect(usage.path)) as db:
                    rows = db.execute("SELECT outcome,error_kind FROM request_history").fetchall()
                    active = db.execute("SELECT COUNT(*) FROM inflight_requests").fetchone()[0]
                self.assertEqual(rows, [("interrupted", "process_restarted")])
                self.assertEqual(active, 0)
                self.assertEqual(router.status().active_by_provider, {})
                # Match the listener policy; TIME_WAIT is not an active listener.
                with socket.socket() as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind(("127.0.0.1", server.port))
            finally:
                server.request_stop(fast=True)
                server.stop(timeout=2)
                client.join(timeout=5)

    def test_restart_cancels_waiting_response_headers_and_returns_retryable_503(self):
        self.run_slow_request(False)

    def test_restart_interrupts_started_sse_without_success_or_token_estimation(self):
        self.run_slow_request(True)

    def test_unified_claude_headers_and_stream_requests_share_restart_cancellation(self):
        self.run_slow_request(False, claude=True)
        self.run_slow_request(True, claude=True)


class RestartHandoffTests(unittest.TestCase):
    def test_cleanup_timeout_keeps_lock_until_self_exit_and_child_waits_for_parent(self):
        server = mock.Mock()
        server.stop.return_value = False
        force_exit = mock.Mock(side_effect=SystemExit(0))
        release = mock.Mock()
        context = {"fast_restart":True, "restart_started_at":123.0, "force_exit":force_exit, "release_instance":release}
        with mock.patch.object(application, "_run_tray", return_value=True), mock.patch.object(application, "launch_replacement_process") as launch:
            with self.assertRaises(SystemExit):
                application.run_local_proxy_server(server, codex_control_url="codex", claude_control_url="claude", open_browser=False, tray=True, tray_holder=context)
        server.stop.assert_called_once_with(timeout=1.0)
        launch.assert_called_once_with(restart_started_at=123.0, wait_pid=os.getpid())
        release.assert_not_called()
        force_exit.assert_called_once_with()

    def test_timed_out_stop_preserves_server_reference(self):
        provider = ProxyProvider(provider_id="fixture", name="Fixture", base_url="https://offline.invalid", api_key="fixture", is_cc_switch_current=True)
        server = LocalProxyServer(ProviderRouter((provider,)))
        thread, uvicorn = mock.Mock(), mock.Mock()
        thread.is_alive.return_value = True
        server._thread, server._server = thread, uvicorn
        self.assertFalse(server.stop(timeout=0.01))
        self.assertIs(server._thread, thread)
        self.assertIs(server._server, uvicorn)

    def test_child_waits_for_its_parent_and_does_not_kill_a_timed_out_parent(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(.3)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        reap = threading.Thread(target=child.wait)
        reap.start()
        try:
            with self.assertRaises(RuntimeError):
                startup.wait_for_restart_parent(child.pid, timeout=0.02)
            self.assertIsNone(child.poll())
            startup.wait_for_restart_parent(child.pid, timeout=2)
        finally:
            child.wait(timeout=3)
            reap.join()

    def test_restart_trace_includes_total_elapsed_across_process_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            trace = startup.StartupTrace(Path(directory), time.time() - 2)
            trace.mark("tray_ready")
            row = json.loads(trace.path.read_text().strip())
            self.assertGreaterEqual(row["restart_elapsed_ms"], 1990)
            self.assertIn("timestamp", row)
            started = trace.begin_restart()
            self.assertEqual(trace.restart_started_at, started)


class RestartGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_proxy_requests_are_rejected_but_health_and_control_still_work(self):
        seen = []
        async def inner(scope, receive, send):
            seen.append(scope["path"])
        shutdown = RestartShutdown(inner)
        shutdown.loop = asyncio.get_running_loop()
        shutdown.begin()
        messages = []
        async def send(message): messages.append(message)
        async def receive(): return {"type":"http.request", "body":b""}
        await shutdown({"type":"http", "path":"/v1/responses", "method":"POST", "headers":[]}, receive, send)
        self.assertEqual(messages[0]["status"], 503)
        self.assertEqual(seen, [])
        await shutdown({"type":"http", "path":"/healthz"}, receive, send)
        self.assertEqual(seen, ["/healthz"])

    async def test_restart_cancels_concurrent_codex_and_claude_requests(self):
        entered = 0
        ready, cancelled = asyncio.Event(), []
        async def inner(scope, receive, send):
            nonlocal entered
            entered += 1
            if entered == 2: ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(scope["path"])
        shutdown = RestartShutdown(inner)
        shutdown.loop = asyncio.get_running_loop()
        async def request(path):
            messages = []
            async def send(message): messages.append(message)
            async def receive(): return {"type":"http.request", "body":b""}
            await shutdown({"type":"http", "path":path, "method":"POST", "headers":[]}, receive, send)
            return messages[0]["status"]
        tasks = [asyncio.create_task(request(path)) for path in ("/v1/responses", "/v1/messages")]
        await asyncio.wait_for(ready.wait(), 1)
        shutdown.begin()
        self.assertEqual(await asyncio.gather(*tasks), [503, 503])
        self.assertEqual(len(cancelled), 2)
        self.assertEqual(shutdown.requests, set())

    async def test_resource_cleanup_honors_remaining_restart_budget(self):
        cancelled = asyncio.Event()
        async def blocked():
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        shutdown = RestartShutdown(None)
        shutdown.begin()
        shutdown.deadline = time.monotonic() + .02
        app = SimpleNamespace(state=SimpleNamespace(proxy_shutdown=shutdown))
        await close_resource(app, blocked)
        await asyncio.wait_for(cancelled.wait(), 1)
        self.assertTrue(shutdown.cleanup_timed_out)
