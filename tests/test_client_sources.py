import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import httpx

from local_proxy.client_sources import ClientSourceStore, source_usage_snapshot
from local_proxy.core import LocalProxyServer, ProviderRouter, ProxyProvider, TokenUsage, UsageStore, create_proxy_app
from local_proxy.network_access import is_lan_address
from local_proxy.protocols.claude_messages import ClaudeMessagesProtocol
from local_proxy.request_debug import RequestDebugStore
from local_proxy.server import ProxyProfile
from local_proxy.session_attribution import display_attribution, request_context
from local_proxy.shared_settings import SharedRuntimeCoordinator, SharedSettingsStore, load_shared_settings

KEY = "lp_test_" + "a" * 40
OTHER = "lp_test_" + "b" * 40


class SourceStoreTests(unittest.TestCase):
    def test_hashed_storage_crud_rotation_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sources.json"
            store = ClientSourceStore(path)
            item = store.put({"name": "Cherry Studio", "key": KEY})
            self.assertNotIn(KEY, path.read_text(encoding="utf8"))
            self.assertNotIn("key_hash", item)
            self.assertTrue(item["key_available"])
            self.assertEqual(ClientSourceStore(path).copy_key(item["id"]), KEY)
            self.assertEqual(ClientSourceStore(path).match(KEY)["source_name"], "Cherry Studio")
            for enabled in (False, True):
                store.put({"name": "手机", "enabled": enabled}, item["id"])
                self.assertEqual(bool(store.match(KEY)), enabled)
                self.assertEqual(ClientSourceStore(path).copy_key(item["id"]), KEY)
            store.put({"name": "手机", "key": OTHER}, item["id"])
            self.assertIsNone(store.match(KEY))
            self.assertTrue(store.match(OTHER))
            self.assertEqual(ClientSourceStore(path).copy_key(item["id"]), OTHER)
            store.delete(item["id"])
            self.assertIsNone(ClientSourceStore(path).match(OTHER))

    def test_legacy_hash_can_be_supplemented_without_changing_the_key(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sources.json"
            store = ClientSourceStore(path)
            item = store.put({"name": "旧应用", "key": KEY})
            rows = json.loads(path.read_text(encoding="utf8"))
            rows[0].pop("encrypted_key")
            path.write_text(json.dumps(rows), encoding="utf8")
            store = ClientSourceStore(path)
            self.assertFalse(store.list()[0]["key_available"])
            self.assertTrue(store.match(KEY))
            with self.assertRaisesRegex(ValueError, "旧记录未保留"):
                store.copy_key(item["id"])
            store.put({"name": "旧应用", "key": KEY}, item["id"])
            self.assertEqual(store.list()[0]["fingerprint"], item["fingerprint"])
            self.assertEqual(ClientSourceStore(path).copy_key(item["id"]), KEY)

    def test_ciphertext_is_bound_to_source_and_missing_master_does_not_break_auth(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sources.json"
            store = ClientSourceStore(path)
            first = store.put({"name": "A", "key": KEY})
            second = store.put({"name": "B", "key": OTHER})
            rows = json.loads(path.read_text(encoding="utf8"))
            rows[0]["encrypted_key"] = rows[1]["encrypted_key"]
            path.write_text(json.dumps(rows), encoding="utf8")
            reopened = ClientSourceStore(path)
            with self.assertRaisesRegex(ValueError, "无法读取"):
                reopened.copy_key(first["id"])
            self.assertTrue(reopened.match(KEY))
            self.assertNotIn(KEY, json.dumps(reopened.list()))
            self.assertNotIn("encrypted_key", json.dumps(reopened.list()))
            path.with_suffix(".key").unlink()
            reopened = ClientSourceStore(path)
            with self.assertRaisesRegex(ValueError, "无法读取"):
                reopened.copy_key(second["id"])
            self.assertTrue(reopened.match(OTHER))

    def test_invalid_duplicate_and_failed_save_leave_registry_unchanged(self):
        store = ClientSourceStore()
        store.put({"name": "应用", "key": KEY})
        before = store.list()
        for payload in ({"name": "重复", "key": KEY}, {"name": "", "key": OTHER},
                        {"name": "bad\n", "key": OTHER}, {"name": "应用", "key": "short"},
                        {"name": "应用", "key": "中文" * 16}, {"name": "应用", "key": OTHER, "enabled": 1}):
            with self.assertRaises(ValueError):
                store.put(payload)
            self.assertEqual(store.list(), before)
        with self.assertRaises(KeyError):
            store.put({"name": "missing"}, "missing")
        with mock.patch.object(store, "_save", side_effect=OSError("read only")), self.assertRaises(OSError):
            store.put({"name": "new", "key": OTHER})
        self.assertEqual(store.list(), before)

    def test_broken_registry_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sources.json"
            for raw in ("oops", "{}", '[{"name":"x"}]'):
                path.write_text(raw, encoding="utf8")
                with self.assertRaises(ValueError):
                    ClientSourceStore(path)


class SourceProxyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ClientSourceStore(self.root / "sources.json")
        self.source = self.store.put({"name": "Cherry Studio", "key": KEY})
        self.captured = []
        self.upstream_handler = None
        async def handler(request):
            self.captured.append(request)
            if self.upstream_handler:
                return await self.upstream_handler(request)
            return httpx.Response(200, json={"id": "r", "model": "gpt-test", "output": []})
        self.upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(self.upstream.aclose)

    def app(self, *, lan=True, unified=False, debug=None):
        provider = ProxyProvider("relay", "Relay", "https://relay.test/v1", True, api_key="supplier-secret")
        self.router = ProviderRouter((provider,))
        self.usage = UsageStore(self.root / ("unified.db" if unified else "single.db"))
        if unified:
            codex = ProxyProfile(service_id="codex", service_name="codex-local-proxy", router=self.router,
                                 upstream_client=self.upstream, usage_store=self.usage,
                                 session_name_resolver=lambda _: {"real-thread": "代码重构"})
            claude = ProxyProfile(service_id="claude", service_name="claude-local-proxy", router=self.router,
                                  upstream_client=self.upstream, usage_store=self.usage,
                                  protocol_adapter=ClaudeMessagesProtocol(), allowed_proxy_paths=frozenset({"messages"}))
            return create_proxy_app(codex_profile=codex, claude_profile=claude, allow_lan_access=lan, client_source_store=self.store)
        return create_proxy_app(self.router, client=self.upstream, usage_store=self.usage, allow_lan_access=lan,
                                client_source_store=self.store, request_debug_store=debug,
                                session_name_resolver=lambda _: {"real-thread": "代码重构"})

    async def client(self, app, peer="127.0.0.1", host="127.0.0.1"):
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(peer, 1000)), base_url=f"http://{host}")
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_network_policy_uses_actual_peer_and_blocks_remote_administration(self):
        app = self.app()
        local = await self.client(app)
        remote = await self.client(app, "192.168.2.10", "192.168.2.20")
        body = {"model": "gpt-test", "input": "hi"}
        for headers in ({}, {"Authorization": "Bearer wrong"}, {"X-Forwarded-For": "127.0.0.1"},
                        {"Authorization": f"Bearer {KEY}", "x-api-key": OTHER},
                        [("Authorization", f"Bearer {KEY}"), ("Authorization", f"Bearer {KEY}")]):
            self.assertEqual((await remote.post("/v1/responses", json=body, headers=headers)).status_code, 401)
        self.assertEqual(len(self.captured), 0)
        for peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            loopback = await self.client(app, peer)
            for headers in ({}, {"Authorization": "Bearer old-placeholder"}):
                self.assertEqual((await loopback.post("/v1/responses", json=body, headers=headers)).status_code, 200)
        for path in ("/control", "/control/api/client-sources", "/healthz", "/control/static/app.js", "/control/api/requests"):
            self.assertEqual((await remote.get(path, headers={"Authorization": f"Bearer {KEY}"})).status_code, 403)
        public = await self.client(app, "8.8.8.8", "192.168.2.20")
        self.assertEqual((await public.post("/v1/responses", json=body, headers={"x-api-key": KEY})).status_code, 403)
        self.assertEqual((await local.get("/healthz", headers={"Host": "evil.example"})).status_code, 400)
        disabled = await self.client(self.app(lan=False), "192.168.2.10", "127.0.0.1")
        self.assertEqual((await disabled.post("/v1/responses", json=body, headers={"x-api-key": KEY})).status_code, 403)

    async def test_source_crud_is_shared_and_immediate_without_plaintext_responses(self):
        app = self.app(unified=True)
        local = await self.client(app)
        remote = await self.client(app, "192.168.1.10", "192.168.1.20")
        prefix = "/control/codex/api/client-sources"
        payload = {"name": "手机", "key": OTHER}
        self.assertEqual((await local.post(prefix, json=payload)).status_code, 403)
        added = await local.post(prefix, json=payload, headers={"X-Local-Proxy-Control": "1"})
        self.assertEqual(added.status_code, 200)
        self.assertNotIn(OTHER, added.text)
        listing = await local.get("/control/claude/api/client-sources")
        self.assertEqual(len(listing.json()["items"]), 2)
        self.assertNotIn(OTHER, listing.text)
        body = {"model": "claude-test", "messages": []}
        self.assertEqual((await remote.post("/v1/messages", json=body, headers={"x-api-key": OTHER})).status_code, 200)
        source_id = added.json()["id"]
        path = prefix + "/" + source_id
        for enabled, status in ((False, 401), (True, 200)):
            response = await local.put(path, json={"name": "手机", "enabled": enabled}, headers={"X-Local-Proxy-Control": "1"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual((await remote.post("/v1/messages", json=body, headers={"x-api-key": OTHER})).status_code, status)
        self.assertEqual((await local.post(prefix, json={"name": "重复", "key": KEY}, headers={"X-Local-Proxy-Control": "1"})).status_code, 422)
        self.assertEqual((await local.post(prefix, content=b"x" * 17000, headers={"X-Local-Proxy-Control": "1"})).status_code, 413)
        self.assertEqual((await local.delete(path, headers={"X-Local-Proxy-Control": "1"})).status_code, 200)
        self.assertEqual((await remote.post("/v1/messages", json=body, headers={"x-api-key": OTHER})).status_code, 401)

    async def test_source_route_control_api_reads_saves_validates_and_clears(self):
        providers = (
            ProxyProvider(
                "relay",
                "Relay",
                "https://relay.test/v1",
                True,
                api_key="supplier-secret",
            ),
            ProxyProvider(
                "incompatible",
                "Incompatible",
                "https://incompatible.test/v1",
                False,
                api_key="supplier-secret-2",
            ),
        )
        router = ProviderRouter(providers)
        saved = []
        usage = UsageStore(self.root / "source-route.db")
        app = create_proxy_app(
            router,
            client=self.upstream,
            usage_store=usage,
            client_source_store=self.store,
            provider_selectable=lambda item: item.provider_id != "incompatible",
            on_source_provider_override_changed=lambda source_id, provider_id: saved.append(
                (source_id, provider_id)
            ),
        )
        client = await self.client(app)
        route = "/control/api/source-routes"
        control = {"X-Local-Proxy-Control": "1"}

        initial = await client.get(route)
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json()["items"][0]["provider_id"], None)
        self.assertEqual((await client.post(route + "/" + self.source["id"], json={"provider_id": "relay"})).status_code, 403)
        self.assertEqual(
            (await client.post(route + "/" + self.source["id"], headers=control, json={"provider_id": "missing"})).status_code,
            404,
        )
        self.assertEqual(
            (await client.post(route + "/" + self.source["id"], headers=control, json={"provider_id": "incompatible"})).status_code,
            409,
        )
        saved_route = await client.post(
            route + "/" + self.source["id"],
            headers=control,
            json={"provider_id": "relay"},
        )
        self.assertEqual(saved_route.status_code, 200)
        self.assertEqual(router.source_provider_override(self.source["id"]), "relay")
        self.assertEqual(saved[-1], (self.source["id"], "relay"))
        listed = await client.get(route)
        self.assertEqual(listed.json()["items"][0]["provider_id"], "relay")

        deleted = await client.delete(
            "/control/api/client-sources/" + self.source["id"],
            headers=control,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertIsNone(router.source_provider_override(self.source["id"]))
        self.assertEqual(saved[-1], (self.source["id"], None))

    async def test_copy_key_requires_local_control_request_and_never_caches(self):
        app = self.app(unified=True)
        local = await self.client(app)
        remote = await self.client(app, "192.168.1.10", "192.168.1.20")
        path = f'/control/codex/api/client-sources/{self.source["id"]}/copy-key'
        self.assertEqual((await local.post(path)).status_code, 403)
        self.assertEqual((await local.get(path)).status_code, 405)
        headers = {"X-Local-Proxy-Control": "1", "Authorization": f"Bearer {KEY}"}
        self.assertEqual((await remote.post(path, headers=headers)).status_code, 403)
        response = await local.post(path, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["key"], KEY)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual((await local.post(path.replace(self.source["id"], "missing"), headers=headers)).status_code, 404)
        rows = json.loads(self.store.path.read_text(encoding="utf8"))
        rows[0].pop("encrypted_key")
        self.store.path.write_text(json.dumps(rows), encoding="utf8")
        legacy = ClientSourceStore(self.store.path)
        self.store._items = legacy._items
        response = await local.post(path, headers=headers)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn(KEY, response.text)

    async def test_source_listing_returns_stats_and_reports_database_errors(self):
        app = self.app(unified=True)
        local = await self.client(app)
        for path in ("/v1/responses", "/v1/messages"):
            response = await local.post(path, json={"model": "test", "input": "hi", "messages": []}, headers={"x-api-key": KEY})
            self.assertEqual(response.status_code, 200)
        response = await local.get("/control/claude/api/client-sources")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["usage"]["request_count"], 2)
        self.assertTrue(response.json()["items"][0]["usage"]["last_requested_at"])
        self.assertEqual(len(response.json()["items"][0]["usage"]["token_trend"]), 12)
        window = response.json()["trend_window"]
        self.assertEqual(window["end_at"] - window["start_at"], 86400000)
        self.assertEqual(window["bucket_seconds"], 7200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        with mock.patch.object(self.usage, "source_usage", side_effect=sqlite3.OperationalError("private database path")):
            response = await local.get("/control/codex/api/client-sources")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private database", response.text)

    async def test_attribution_snapshot_search_codex_identity_and_upstream_credentials(self):
        app = self.app(unified=True)
        local = await self.client(app)
        remote = await self.client(app, "192.168.1.10", "192.168.1.20")
        for path, headers, expected in (
            ("/v1/responses", {"Authorization": f"Bearer {KEY}"}, "Cherry Studio"),
            ("/v1/messages", {"x-api-key": KEY}, "Cherry Studio"),
            ("/v1/responses", {"x-api-key": KEY, "x-codex-turn-metadata": json.dumps({"thread_id": "real-thread", "thread_source": "user"})}, "代码重构 · Cherry Studio"),
        ):
            self.assertEqual((await remote.post(path, json={"model": "gpt-test", "input": "hi"}, headers=headers)).status_code, 200)
            request = self.captured[-1]
            self.assertNotIn(KEY, str(request.headers))
            if path.endswith("messages"):
                self.assertEqual(request.headers["x-api-key"], "supplier-secret")
            else:
                self.assertEqual(request.headers["authorization"], "Bearer supplier-secret")
                self.assertNotIn("x-api-key", request.headers)
            response = await local.get("/control/codex/api/requests?window=24h")
            self.assertEqual(response.status_code, 200, response.text)
            items = response.json()["items"]
            self.assertEqual(items[0]["session_display_name"], expected)
        results = self.usage.request_history(window="24h", query="Cherry Studio")
        self.assertEqual(results["total_count"], 3)
        rows = results["items"]
        self.assertEqual(sum(row["_thread_id"] == "real-thread" for row in rows), 1)
        self.assertEqual(sum(row["_thread_id"] is None for row in rows), 2)
        self.store.put({"name": "改名后"}, self.source["id"])
        items = (await local.get("/control/codex/api/requests?window=24h")).json()["items"]
        self.assertEqual(items[0]["source_name"], "Cherry Studio")
        self.assertEqual(request_context({"x-codex-turn-metadata": '{"source_name":"injected"}'}), {})

    async def test_request_source_filter_matches_live_history_and_all_control_routes(self):
        other = self.store.put({"name": "Cherry Studio", "key": OTHER, "enabled": False})
        for unified in (False, True):
            with self.subTest(unified=unified):
                client = await self.client(self.app(unified=unified))
                now = time.time()
                contexts = [{"source_id": self.source["id"], "source_name": "Original"},
                            {"source_id": other["id"], "source_name": "Original"}, {}]
                for index, context in enumerate(contexts + contexts[:2]):
                    self.usage.record_request(started_at=now - 20 + index, finished_at=now - 19 + index,
                        provider_id="relay", thread_id=None, session_name="needle", model=f"gpt-test-{index % 3}",
                        status_code=500 if index == 3 else 200, successful=index != 3,
                        outcome="failed" if index == 3 else "completed", retry_count=0,
                        usage=TokenUsage(10, 2, 12), session_context=context)
                for index, context in enumerate(contexts):
                    snapshot = self.router.begin_request()
                    self.router.update_request_model(snapshot, f"gpt-test-{index}")
                    self.router.set_request_session_context(snapshot, context)
                prefixes = ("/control/codex", "/control/claude") if unified else ("/control",)
                for prefix in prefixes:
                    endpoint = prefix + "/api/requests"
                    self.assertEqual((await client.get(endpoint)).json()["total_count"], 8)
                    for source_id, expected in ((self.source["id"], 3), (other["id"], 3), ("__none__", 2)):
                        response = await client.get(endpoint, params={"source_id": source_id})
                        self.assertEqual(response.status_code, 200, response.text)
                        payload = response.json()
                        self.assertEqual(payload["total_count"], expected)
                        self.assertEqual(len(payload["active"]), 1)
                        rows = payload["items"] + payload["active"]
                        self.assertEqual({row["model"] for row in rows}, {f"gpt-test-{0 if source_id == self.source["id"] else 1 if source_id == other["id"] else 2}"})
                        self.assertNotIn(KEY, response.text)
                        self.assertNotIn(OTHER, response.text)
                        running = (await client.get(endpoint, params={"source_id": source_id, "status": "running"})).json()
                        self.assertEqual(running["total_count"], 1)
                        self.assertEqual(running["items"], [])
                    filtered = (await client.get(endpoint, params={"source_id": self.source["id"],
                        "provider_id": "relay", "status": "failed", "query": "needle"})).json()
                    self.assertEqual(filtered["total_count"], 1)
                    self.assertEqual(len(filtered["items"]), 1)
                    self.assertEqual((await client.get(endpoint, params={"source_id": "missing' OR 1=1 --"})).json()["total_count"], 0)

    async def test_same_source_concurrent_requests_do_not_supersede_each_other(self):
        app = self.app(unified=True)
        client = await self.client(app)
        started, release = asyncio.Event(), asyncio.Event()
        count = 0
        async def handler(request):
            nonlocal count
            count += 1
            if count == 2:
                started.set()
            await release.wait()
            return httpx.Response(200, json={"output": []})
        self.upstream_handler = handler
        async def send():
            return await client.post("/v1/responses", json={"model": "gpt-test", "input": "hi"}, headers={"x-api-key": KEY})
        tasks = [asyncio.create_task(send()) for _ in range(2)]
        try:
            await asyncio.wait_for(started.wait(), 3)
            self.assertTrue(all(not task.done() for task in tasks))
            response = await client.get("/control/codex/api/requests?window=24h")
            self.assertEqual(response.status_code, 200, response.text)
            active = response.json()["active"]
            self.assertEqual([row["session_display_name"] for row in active], ["Cherry Studio", "Cherry Studio"])
            release.set()
            self.assertEqual([r.status_code for r in await asyncio.gather(*tasks)], [200, 200])
        finally:
            release.set()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def test_debug_logs_mask_both_credential_headers_and_rejections_do_not_log_body(self):
        debug = RequestDebugStore(self.root / "debug.db")
        app = self.app(debug=debug)
        remote = await self.client(app, "192.168.1.10", "192.168.1.20")
        body = {"model": "test", "input": "ordinary content"}
        self.assertEqual((await remote.post("/v1/responses", json=body)).status_code, 401)
        self.assertEqual(debug.list(), [])
        for headers in ({"Authorization": f"Bearer {KEY}"}, {"x-api-key": KEY}):
            self.assertEqual((await remote.post("/v1/responses", json=body, headers=headers)).status_code, 200)
        rows = debug.list()
        self.assertEqual(len(rows), 2)
        for row in rows:
            detail = debug.get(row["debug_id"])
            self.assertNotIn(KEY, json.dumps(detail))
            self.assertNotIn("supplier-secret", json.dumps(detail))


class SourceUsageTests(unittest.TestCase):
    source = "a" * 32

    def complete(self, store, *, started=100.0, request_id=None, usage=None, successful=True, retries=0):
        store.record_request(request_id=request_id, started_at=started, provider_id="relay", thread_id=None,
                             session_name="source", model="test", status_code=200 if successful else 500,
                             successful=successful, outcome="completed" if successful else "failed", retry_count=retries,
                             usage=usage, finished_at=started + 2, session_context={"source_id": self.source, "source_name": "App"})

    def test_source_filter_applies_before_cursor_count_and_includes_legacy_as_unmarked(self):
        with tempfile.TemporaryDirectory() as directory:
            store = UsageStore(Path(directory) / "usage.db")
            for index, source_id in enumerate((self.source, "other", self.source, "other", self.source)):
                store.record_request(started_at=100 + index, finished_at=101 + index, provider_id="relay",
                    thread_id=None, session_name="needle", model="gpt-test", status_code=200,
                    successful=True, outcome="completed", retry_count=0, usage=TokenUsage(10, 2, 12),
                    session_context={"source_id": source_id})
            store.record(provider_id="relay", model="legacy", usage=TokenUsage(10, 2, 12), status_code=200, recorded_at=106)
            cursor, seen = None, []
            for _ in range(3):
                page = store.request_history(source_id=self.source, limit=1, cursor=cursor, now=110)
                self.assertEqual(page["total_count"], 3)
                self.assertEqual(page["items"][0]["_session_context"]["source_id"], self.source)
                seen.append(page["items"][0]["started_at"])
                cursor = page["next_cursor"]
            self.assertIsNone(cursor)
            self.assertEqual(seen, [104000, 102000, 100000])
            unmarked = store.request_history(source_id="__none__", now=110)
            self.assertEqual(unmarked["total_count"], 1)
            self.assertEqual(unmarked["items"][0]["model"], "legacy")
            self.assertEqual(store.request_history(source_id="", now=110)["total_count"], 6)
            self.assertEqual(store.request_history(source_id=self.source, window="custom", start_at=100, end_at=102, now=110)["total_count"], 1)

    def test_live_to_completed_totals_survive_history_cleanup_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "usage.db"
            store = UsageStore(path)
            store.start_inflight_request(request_id=1, started_at=100, provider_id="relay", thread_id=None,
                                         session_context={"source_id": self.source})
            self.assertEqual(store.source_usage()[self.source]["request_count"], 1)
            self.complete(store, request_id=1, usage=TokenUsage(100, 30, 130), retries=3)
            self.complete(store, started=120, successful=False)
            expected = {"request_count": 2, "input_tokens": 100, "output_tokens": 30,
                        "total_tokens": 130, "last_requested_at": 120000}
            self.assertEqual(store.source_usage()[self.source], expected)
            # Simulate clearing retained history; cumulative data must remain.
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("DELETE FROM request_history")
            self.assertEqual(UsageStore(path).source_usage()[self.source], expected)

    def test_backfill_and_interrupted_recovery_run_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "usage.db"
            store = UsageStore(path)
            self.complete(store, usage=TokenUsage(10, 20, 30))
            store.start_inflight_request(request_id=9, started_at=140, provider_id="relay", thread_id=None,
                                         session_context={"source_id": self.source})
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("DROP TABLE client_source_usage")
            recovered = UsageStore(path).source_usage()[self.source]
            self.assertEqual(recovered["request_count"], 2)
            self.assertEqual(recovered["total_tokens"], 30)
            self.assertEqual(recovered["last_requested_at"], 140000)
            self.assertEqual(UsageStore(path).source_usage()[self.source], recovered)

    def test_protocol_totals_merge_and_shared_database_is_not_counted_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            codex = UsageStore(Path(directory) / "codex.db")
            claude = UsageStore(Path(directory) / "claude.db")
            self.complete(codex, usage=TokenUsage(10, 20, 30))
            self.complete(claude, started=200, usage=TokenUsage(50, 60, 110))
            merged = source_usage_snapshot((codex, claude, codex))[self.source]
            self.assertEqual(merged["request_count"], 2)
            self.assertEqual(merged["total_tokens"], 140)
            self.assertEqual(merged["last_requested_at"], 200000)

    def test_real_trend_obeys_two_hour_buckets_and_excludes_outside_window(self):
        with tempfile.TemporaryDirectory() as directory:
            store = UsageStore(Path(directory) / "trend.db")
            end = 2000000000.0
            start = end - 86400
            for finished, tokens in ((start - 1, 9), (start, 30), (start + 7200, 70),
                                     (end - 1, 110), (end, 130)):
                self.complete(store, started=finished - 2, usage=TokenUsage(tokens, 0, tokens))
            store.start_inflight_request(request_id=8, started_at=start, provider_id="relay", thread_id=None,
                                         session_context={"source_id": self.source})
            expected = [30, 70] + [0] * 9 + [110]
            self.assertEqual(store.source_usage_trend(end_at=end)[self.source], expected)
            self.assertEqual(store.source_usage()[self.source]["request_count"], 6)

    def test_trend_merge_aligns_protocol_windows_and_preserves_cumulative_totals(self):
        with tempfile.TemporaryDirectory() as directory:
            codex = UsageStore(Path(directory) / "codex.db")
            claude = UsageStore(Path(directory) / "claude.db")
            end = 2000000000.0
            self.complete(codex, started=end - 12, usage=TokenUsage(10, 20, 30))
            self.complete(claude, started=end - 22, usage=TokenUsage(50, 60, 110))
            self.complete(claude, started=end - 86402, usage=TokenUsage(70, 10, 80))
            before = codex.source_usage()[self.source]
            merged = source_usage_snapshot((codex, claude, codex), now=end)[self.source]
            self.assertEqual(merged["token_trend"], [80] + [0] * 10 + [140])
            self.assertEqual(merged["total_tokens"], 220)
            self.assertEqual(merged["request_count"], 3)
            self.assertEqual(codex.source_usage()[self.source], before)


class LanSettingsTests(unittest.TestCase):
    def test_lan_setting_validation_persistence_and_restart_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "cc.db"
            database.touch()
            store = SharedSettingsStore(path=root / "shared.json")
            profiles = [mock.Mock(service_id=service, load_runtime_database=lambda _: (), runtime_metadata=lambda: {}) for service in ("codex", "claude")]
            coordinator = SharedRuntimeCoordinator(store, profiles, active_port=17890)
            self.assertFalse(coordinator.snapshot("codex")["lan_access_enabled"])
            payload = {"port": 17890, "database_path": str(database), "lan_access_enabled": True}
            self.assertTrue(coordinator.apply_runtime_settings("codex", payload)["restart_required"])
            self.assertTrue(load_shared_settings(store.path)["lan_access_enabled"])
            before = store.path.read_bytes()
            for bad in (1, "true", None):
                with self.assertRaises(ValueError):
                    coordinator.apply_runtime_settings("claude", {**payload, "lan_access_enabled": bad})
                self.assertEqual(store.path.read_bytes(), before)
            self.assertTrue(coordinator.snapshot("claude")["lan_access_enabled"])

    def test_network_ranges_listener_optin_and_proxy_headers_disabled(self):
        self.assertTrue(is_lan_address("192.168.1.2"))
        self.assertTrue(is_lan_address("::ffff:192.168.1.2"))
        for address in ("8.8.8.8", "127.0.0.1", "100.64.1.1"):
            self.assertFalse(is_lan_address(address))
        with self.assertRaises(ValueError):
            LocalProxyServer(host="0.0.0.0", application=object())
        server = LocalProxyServer(host="0.0.0.0", allow_lan_access=True, application=object())
        self.assertEqual(server.host, "0.0.0.0")
        fake_server = mock.Mock(started=True)
        with mock.patch("local_proxy.core.uvicorn.Config") as config, \
             mock.patch("local_proxy.shutdown.ManagedUvicornServer", return_value=fake_server), \
             mock.patch("local_proxy.core.threading.Thread"):
            server.start()
        self.assertFalse(config.call_args.kwargs["proxy_headers"])


if __name__ == "__main__":
    unittest.main()
