import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from local_proxy import claude_profile, codex_profile
from local_proxy.core import ProviderRouter, ProxyProvider, RetryPolicy, create_proxy_app
from local_proxy.protocols.deepseek_dsml import DeepSeekDSMLProtocol
from local_proxy.protocols.responses_history import limit_reasoning_history
from local_proxy.request_debug import RequestDebugStore
from local_proxy.server import ProxyProfile
from local_proxy.shared_settings import (
    SharedRuntimeCoordinator, SharedSettingsStore, load_protocol_settings, save_protocol_settings,
)


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def history(count=514):
    items = [{"type": "message", "id": "msg_first", "role": "user", "content": "原始问题"}]
    for index in range(count):
        items.append({"type": "reasoning", "id": f"rs_{index}",
                      "summary": [{"type": "summary_text", "text": f"摘要 {index}"}],
                      "encrypted_content": f"opaque-{index}"})
        if index == 0:
            items.extend([
                {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "test", "arguments": "{}"},
                {"type": "function_call_output", "call_id": "call_1", "output": "tool result"},
            ])
    items.append({"type": "message", "id": "msg_last", "role": "user", "content": "继续"})
    return {"model": "gpt-test", "input": items, "store": False,
            "reasoning": {"effort": "high", "context": "all_turns"},
            "prompt_cache_key": "cache-original", "client_metadata": {"thread_id": "original"}}


class ReasoningHistoryTests(unittest.TestCase):
    def test_boundary_order_references_and_other_fields(self):
        for count in (0, 260, 261, 514):
            with self.subTest(count=count):
                body = history(count)
                body["input"].extend([
                    {"type": "item_reference", "id": "rs_0"},
                    {"type": "item_reference", "id": f"rs_{count - 1}"},
                    {"type": "item_reference", "id": "external"},
                ])
                before = copy.deepcopy(body)
                raw = encoded(body)
                result = limit_reasoning_history(raw, {})
                self.assertEqual(body, before)
                if count <= 260:
                    self.assertIsNone(result)
                    continue
                actual = json.loads(result)
                reasoning = [x for x in actual["input"] if x["type"] == "reasoning"]
                expected = [x for x in body["input"] if x["type"] == "reasoning"][-260:]
                self.assertEqual(reasoning, expected)
                self.assertEqual({k: v for k, v in actual.items() if k != "input"},
                                 {k: v for k, v in body.items() if k != "input"})
                self.assertEqual([x for x in actual["input"] if x["type"] not in ("reasoning", "item_reference")],
                                 [x for x in body["input"] if x["type"] not in ("reasoning", "item_reference")])
                self.assertEqual([x for x in actual["input"] if x["type"] == "item_reference"], [
                    {"type": "item_reference", "id": f"rs_{count - 1}"},
                    {"type": "item_reference", "id": "external"},
                ])
                self.assertIsNone(limit_reasoning_history(result, {}))

    def test_malformed_unrelated_input_and_duplicate_ids(self):
        for raw in (b"not json", b"\xff", b"null", b"[]", b'{"input":"hello"}', b'{"input":[null,3,"reasoning"]}'):
            with self.subTest(raw=raw):
                self.assertIsNone(limit_reasoning_history(raw, {}))
        body = history(301)
        body["input"][-2]["id"] = "rs_0"
        body["input"].append({"type": "item_reference", "id": "rs_0"})
        self.assertIn({"type": "item_reference", "id": "rs_0"}, json.loads(limit_reasoning_history(encoded(body), {}))["input"])

    def test_compaction_header_and_body_metadata_bypass(self):
        for metadata in ("header", "body", "direct"):
            with self.subTest(metadata=metadata):
                body = history()
                headers = {}
                value = json.dumps({"request_kind": "compaction"})
                if metadata == "header":
                    headers["X-Codex-Turn-Metadata"] = value
                elif metadata == "body":
                    body["client_metadata"]["x-codex-turn-metadata"] = value
                else:
                    body["client_metadata"]["request_kind"] = "compaction"
                self.assertIsNone(limit_reasoning_history(encoded(body), headers))
        self.assertIsNotNone(limit_reasoning_history(encoded(history()), {"x-codex-turn-metadata": "invalid"}))


class ReasoningForwardingTests(unittest.IsolatedAsyncioTestCase):
    async def make_client(self, handler, *, settings=None, unified=False, debug=None, model_mappings=None, **kwargs):
        upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(upstream.aclose)
        router = ProviderRouter((ProxyProvider("relay", "Relay", "https://relay.test/v1", True,
                                api_key="test-key", model_mappings=model_mappings or {}),))
        settings = settings if settings is not None else {"reasoning_history_limit_enabled": True}
        if unified:
            codex = ProxyProfile(service_id="codex", service_name="codex-local-proxy", router=router,
                                 upstream_client=upstream, runtime_settings_snapshot=lambda: dict(settings))
            claude = ProxyProfile(service_id="claude", service_name="claude-local-proxy", router=router,
                                  upstream_client=upstream, runtime_settings_snapshot=lambda: dict(settings),
                                  allowed_proxy_paths=frozenset({"messages"}))
            app = create_proxy_app(codex_profile=codex, claude_profile=claude)
        else:
            app = create_proxy_app(router, client=upstream, runtime_settings_snapshot=lambda: dict(settings),
                                   request_debug_store=debug, **kwargs)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_live_toggle_off_preserves_exact_bytes_and_unified_claude_isolation(self):
        for unified in (False, True):
            with self.subTest(unified=unified):
                captured = []
                def handle(request):
                    captured.append(request.content)
                    return httpx.Response(200, content=b"ok")
                settings = {"reasoning_history_limit_enabled": False}
                client = await self.make_client(handle, settings=settings, unified=unified)
                raw = encoded(history())
                for enabled in (False, True, False):
                    settings["reasoning_history_limit_enabled"] = enabled
                    response = await client.post("/v1/responses", content=raw)
                    self.assertEqual(response.status_code, 200)
                    count = sum(x.get("type") == "reasoning" for x in json.loads(captured[-1])["input"])
                    self.assertEqual(count, 260 if enabled else 514)
                    if not enabled:
                        self.assertEqual(captured[-1], raw)
                if unified:
                    settings["reasoning_history_limit_enabled"] = True
                    response = await client.post("/v1/messages", content=raw)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(captured[-1], raw)

    async def test_compaction_and_non_post_requests_preserve_bytes(self):
        captured = []
        def handle(request):
            captured.append(request.content)
            return httpx.Response(200, content=b"ok")
        client = await self.make_client(handle)
        raw = encoded(history())
        for path, method, headers in (
            ("/v1/responses", "POST", {"x-codex-turn-metadata": json.dumps({"request_kind": "compaction"})}),
            ("/v1/responses/compact", "POST", {}),
            ("/v1/responses", "PUT", {}),
        ):
            response = await client.request(method, path, content=raw, headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(captured[-1], raw)

    async def test_retry_keeps_snapshot_and_id_repair_uses_trimmed_indexes(self):
        captured = []
        settings = {"reasoning_history_limit_enabled": True}
        def handle(request):
            captured.append(json.loads(request.content))
            if len(captured) == 1:
                settings["reasoning_history_limit_enabled"] = False
                return httpx.Response(503, content=b"retry")
            if len(captured) == 2:
                self.assertEqual(captured[0], captured[1])
                return httpx.Response(400, json={"error": {
                    "type": "invalid_request_error", "code": "invalid_value", "param": "input[3].id"}})
            return httpx.Response(200, content=b"ok")
        client = await self.make_client(handle, settings=settings,
            retry_policy=RetryPolicy(max_attempts=3, delay_seconds=0), protocol_adapter=DeepSeekDSMLProtocol())
        response = await client.post("/v1/responses", json=history())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(captured), 3)
        self.assertEqual(captured[1]["input"][3]["id"], "rs_254")
        self.assertNotIn("id", captured[2]["input"][3])
        self.assertEqual(captured[1]["input"][:3], captured[2]["input"][:3])
        self.assertTrue(all(sum(x.get("type") == "reasoning" for x in b["input"]) == 260 for b in captured))

    async def test_debug_preserves_original_and_mapped_upstream_body(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RequestDebugStore(Path(directory) / "debug.sqlite3")
            captured = []
            def handle(request):
                captured.append(request.content)
                return httpx.Response(200, content=b"ok")
            client = await self.make_client(handle, debug=store, model_mappings={"gpt-test": "gpt-mapped"})
            raw = encoded(history())
            response = await client.post("/v1/responses", content=raw)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(json.loads(captured[0])["model"], "gpt-mapped")
            item = store.get(store.list()[0]["debug_id"])
            self.assertEqual(json.loads(item["request_body"]["text"]), json.loads(raw))
            self.assertEqual(json.loads(item["attempts"][0]["request_body"]["text"]), json.loads(captured[0]))


class ReasoningRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_api_persistence_reload_validation_and_capability(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.db"
            source.touch()
            def build():
                with mock.patch.object(codex_profile, "load_local_proxy_providers", return_value=()), \
                     mock.patch.object(codex_profile.httpx, "AsyncClient"), mock.patch.object(codex_profile, "CurlClient"):
                    return codex_profile.build_codex_profile(database=source, port=17890, data_root=root)
            codex = build()
            self.assertFalse(codex.runtime_metadata()["reasoning_history_limit_enabled"])
            claude = ProxyProfile(service_id="claude", service_name="claude-local-proxy", router=ProviderRouter(()),
                upstream_client=codex.upstream_client, runtime_metadata=lambda: {},
                ui_config=lambda: claude_profile.claude_ui_config(17890))
            for profile in (codex, claude):
                profile.load_runtime_database = lambda _: ()
                profile.apply_runtime_database = lambda _source, _providers: None
            store = SharedSettingsStore(path=root / "shared.json")
            coordinator = SharedRuntimeCoordinator(store, (codex, claude), active_port=17890)
            app = create_proxy_app(codex_profile=codex, claude_profile=claude)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                config = (await client.get("/control/codex/api/ui-config")).json()
                self.assertTrue(config["features"]["reasoning_history_limit"])
                other = (await client.get("/control/claude/api/ui-config")).json()
                self.assertNotIn("reasoning_history_limit", other["features"])
                payload = {"port": 17890, "database_path": str(source)}
                for enabled in (True, False, True):
                    response = await client.post("/control/codex/api/runtime-settings",
                        json={**payload, "reasoning_history_limit_enabled": enabled}, headers={"X-Local-Proxy-Control": "1"})
                    self.assertEqual(response.status_code, 200)
                    self.assertIs(response.json()["reasoning_history_limit_enabled"], enabled)
                    loaded = (await client.get("/control/codex/api/runtime-settings")).json()
                    self.assertIs(loaded["reasoning_history_limit_enabled"], enabled)
                    self.assertIs(build().runtime_metadata()["reasoning_history_limit_enabled"], enabled)
                before = store.snapshot()
                for invalid in ("false", 0, 1, None):
                    response = await client.post("/control/codex/api/runtime-settings",
                        json={**payload, "port": 18888, "reasoning_history_limit_enabled": invalid},
                        headers={"X-Local-Proxy-Control": "1"})
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(store.snapshot(), before)
                    self.assertTrue(load_protocol_settings(root / "codex-settings.json")["reasoning_history_limit_enabled"])
                coordinator.apply_runtime_settings("claude", {**payload, "reasoning_history_limit_enabled": False})
                self.assertTrue(codex.runtime_metadata()["reasoning_history_limit_enabled"])
            with self.assertRaises(ValueError):
                codex.apply_runtime_preferences({"reasoning_history_limit_enabled": "false"})
            save_protocol_settings({"reasoning_history_limit_enabled": "false"}, root / "invalid.json")
            self.assertFalse(load_protocol_settings(root / "invalid.json")["reasoning_history_limit_enabled"])
