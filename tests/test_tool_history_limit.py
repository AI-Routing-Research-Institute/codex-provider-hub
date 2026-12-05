import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from local_proxy import claude_profile, codex_profile
from local_proxy.core import ProviderRouter, RetryPolicy, create_proxy_app
from local_proxy.protocols.deepseek_dsml import DeepSeekDSMLProtocol
from local_proxy.protocols.responses_history import limit_tool_history
from local_proxy.request_debug import RequestDebugStore
from local_proxy.server import ProxyProfile
from local_proxy.shared_settings import (
    SharedRuntimeCoordinator, SharedSettingsStore, load_protocol_settings, save_protocol_settings,
)
from tests import test_reasoning_history_limit as reasoning_tests


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def history(count=97, reasoning_count=0):
    body = reasoning_tests.history(reasoning_count)
    # The reasoning fixture contains an extra tool pair when reasoning_count > 0.
    body["input"] = [x for x in body["input"] if x.get("type") not in ("function_call", "function_call_output")]
    pairs = []
    for index in range(count):
        kind = "function_call" if index % 2 == 0 else "custom_tool_call"
        pairs.extend([
            {"type": kind, "id": f"tool_{index}", "call_id": f"call_{index}", "name": "test",
             **({"arguments": "{}"} if kind == "function_call" else {"input": "test"})},
            {"type": kind + "_output", "id": f"out_{index}", "call_id": f"call_{index}", "output": "result"},
        ])
    body["input"][-1:-1] = pairs
    return body


def tool_calls(body):
    return [x for x in body["input"] if isinstance(x, dict) and x.get("type") in ("function_call", "custom_tool_call")]


class ToolHistoryTests(unittest.TestCase):
    def test_boundary_mixed_tools_order_and_other_history(self):
        for count in (0, 85, 86, 97):
            with self.subTest(count=count):
                body = history(count, 320)
                body["input"].extend([
                    {"type": "web_search_call", "id": "web", "status": "completed"},
                    {"type": "additional_tools", "tools": []},
                ])
                before = copy.deepcopy(body)
                result = limit_tool_history(encoded(body), {})
                self.assertEqual(body, before)
                if count <= 85:
                    self.assertIsNone(result)
                    continue
                actual = json.loads(result)
                self.assertEqual(tool_calls(actual), tool_calls(body)[-85:])
                removed_calls = {f"call_{i}" for i in range(count - 85)}
                self.assertEqual(actual["input"], [x for x in body["input"] if x.get("call_id") not in removed_calls])
                self.assertEqual({k: v for k, v in actual.items() if k != "input"}, {k: v for k, v in body.items() if k != "input"})
                self.assertIsNone(limit_tool_history(result, {}))

    def test_parallel_calls_reverse_outputs_and_duplicate_call_id(self):
        body = history()
        calls = tool_calls(body)
        outputs = [x for x in body["input"] if x.get("type", "").endswith("_output")]
        body["input"] = body["input"][:1] + calls + list(reversed(outputs)) + body["input"][-1:]
        actual = json.loads(limit_tool_history(encoded(body), {}))
        self.assertEqual(tool_calls(actual), calls[-85:])
        self.assertEqual([x for x in actual["input"] if x.get("type", "").endswith("_output")], list(reversed(outputs[12:])))
        # Repeated entries with the same call_id stay together and use the latest call position.
        body["input"].extend([copy.deepcopy(calls[0]), copy.deepcopy(outputs[0])])
        actual = json.loads(limit_tool_history(encoded(body), {}))
        self.assertEqual(sum(x.get("call_id") == "call_0" for x in actual["input"]), 4)
        self.assertFalse(any(x.get("call_id") == "call_12" for x in actual["input"]))
        self.assertTrue(any(x.get("call_id") == "call_13" for x in actual["input"]))

    def test_pending_orphans_invalid_items_and_tool_type_namespaces(self):
        body = history()
        extras = [
            {"type": "function_call", "call_id": "pending", "name": "pending", "arguments": "{}"},
            {"type": "custom_tool_call_output", "call_id": "orphan", "output": "orphan"},
            {"type": "function_call", "call_id": "mismatch"},
            {"type": "custom_tool_call_output", "call_id": "mismatch"},
            {"type": "function_call", "call_id": []}, {"type": [], "call_id": "bad"},
            None, 1, "invalid",
        ]
        body["input"].extend(extras)
        actual = json.loads(limit_tool_history(encoded(body), {}))
        self.assertEqual(actual["input"][-len(extras):], extras)
        # A function and custom tool with the same call_id are separate groups.
        body = history(85)
        body["input"].extend([
            {"type": "custom_tool_call", "call_id": "call_0", "input": "other kind"},
            {"type": "custom_tool_call_output", "call_id": "call_0", "output": "other result"},
        ])
        actual = json.loads(limit_tool_history(encoded(body), {}))
        self.assertEqual(len(tool_calls(actual)), 85)
        self.assertFalse(any(x.get("id") == "tool_0" for x in actual["input"]))
        self.assertTrue(any(x.get("input") == "other kind" for x in actual["input"]))

    def test_references_to_removed_items_and_shared_retained_ids(self):
        body = history()
        body["input"].extend([
            {"type": "item_reference", "id": "tool_0"},
            {"type": "item_reference", "id": "out_0"},
            {"type": "item_reference", "id": "tool_96"},
            {"type": "item_reference", "id": "external"},
            {"type": "message", "id": "tool_0", "role": "assistant", "content": "retained"},
        ])
        actual = json.loads(limit_tool_history(encoded(body), {}))
        self.assertEqual([x["id"] for x in actual["input"] if x.get("type") == "item_reference"], ["tool_0", "tool_96", "external"])

    def test_compaction_all_metadata_forms_and_malformed_payloads(self):
        for mode in ("header", "body", "direct"):
            with self.subTest(mode=mode):
                body = history()
                headers = {}
                raw = json.dumps({"request_kind": "compaction"})
                if mode == "header":
                    headers["X-Codex-Turn-Metadata"] = raw
                elif mode == "body":
                    body["client_metadata"]["x-codex-turn-metadata"] = raw
                else:
                    body["client_metadata"]["request_kind"] = "compaction"
                self.assertIsNone(limit_tool_history(encoded(body), headers))
        for raw in (b"invalid", b"\xff", b"null", b"[]", b'{"input":"text"}', b'{"input":[null,3,{}]}'):
            self.assertIsNone(limit_tool_history(raw, {}))
        self.assertIsNotNone(limit_tool_history(encoded(history()), {"x-codex-turn-metadata": "invalid"}))


class ToolForwardingTests(unittest.IsolatedAsyncioTestCase):
    make_client = reasoning_tests.ReasoningForwardingTests.make_client

    async def test_independent_live_toggles_unified_and_claude_isolation(self):
        for unified in (False, True):
            captured = []
            def handle(request):
                captured.append(request.content)
                return httpx.Response(200, content=b"ok")
            settings = {}
            client = await self.make_client(handle, settings=settings, unified=unified)
            raw = encoded(history(reasoning_count=320))
            for reason, tool in ((False, False), (False, True), (True, False), (True, True), (False, False)):
                settings.update(reasoning_history_limit_enabled=reason, tool_history_limit_enabled=tool)
                response = await client.post("/v1/responses", content=raw)
                self.assertEqual(response.status_code, 200)
                sent = json.loads(captured[-1])
                self.assertEqual(len(tool_calls(sent)), 85 if tool else 97)
                self.assertEqual(sum(x.get("type") == "reasoning" for x in sent["input"]), 300 if reason else 320)
                if not reason and not tool:
                    self.assertEqual(captured[-1], raw)
            if unified:
                settings.update(reasoning_history_limit_enabled=True, tool_history_limit_enabled=True)
                await client.post("/v1/messages", content=raw)
                self.assertEqual(captured[-1], raw)

    async def test_compaction_paths_and_non_post_preserve_complete_history(self):
        captured = []
        def handle(request):
            captured.append(request.content)
            return httpx.Response(200, content=b"ok")
        client = await self.make_client(handle, settings={"reasoning_history_limit_enabled": True, "tool_history_limit_enabled": True})
        for path, method, metadata in (
            ("/v1/responses/compact", "POST", None),
            ("/v1/responses", "POST", "header"),
            ("/v1/responses", "POST", "body"),
            ("/v1/responses", "PUT", None),
        ):
            body, headers = history(reasoning_count=320), {}
            if metadata == "header":
                headers["x-codex-turn-metadata"] = json.dumps({"request_kind": "compaction"})
            elif metadata == "body":
                body["client_metadata"]["request_kind"] = "compaction"
            raw = encoded(body)
            response = await client.request(method, path, content=raw, headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(captured[-1], raw)

    async def test_retry_snapshot_and_id_repair_after_both_limits(self):
        captured = []
        settings = {"reasoning_history_limit_enabled": True, "tool_history_limit_enabled": True}
        def handle(request):
            captured.append(json.loads(request.content))
            if len(captured) == 1:
                settings.update(reasoning_history_limit_enabled=False, tool_history_limit_enabled=False)
                return httpx.Response(503, content=b"retry")
            if len(captured) == 2:
                self.assertEqual(captured[0], captured[1])
                return httpx.Response(400, json={"error": {
                    "type": "invalid_request_error", "code": "invalid_value", "param": "input[301].id"}})
            return httpx.Response(200, content=b"ok")
        client = await self.make_client(handle, settings=settings,
            retry_policy=RetryPolicy(max_attempts=3, delay_seconds=0), protocol_adapter=DeepSeekDSMLProtocol())
        response = await client.post("/v1/responses", json=history(reasoning_count=320))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(captured), 3)
        self.assertEqual(captured[1]["input"][301]["id"], "tool_12")
        self.assertNotIn("id", captured[2]["input"][301])
        self.assertEqual(captured[1]["input"][:301], captured[2]["input"][:301])
        self.assertTrue(all(len(tool_calls(body)) == 85 for body in captured))

    async def test_debug_original_and_mapped_sending_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RequestDebugStore(Path(directory) / "debug.sqlite3")
            captured = []
            def handle(request):
                captured.append(request.content)
                return httpx.Response(200, content=b"ok")
            client = await self.make_client(handle, settings={"tool_history_limit_enabled": True}, debug=store,
                                            model_mappings={"gpt-test": "gpt-mapped"})
            raw = encoded(history(reasoning_count=320))
            self.assertEqual((await client.post("/v1/responses", content=raw)).status_code, 200)
            sent = json.loads(captured[0])
            self.assertEqual(sent["model"], "gpt-mapped")
            self.assertEqual(len(tool_calls(sent)), 85)
            item = store.get(store.list()[0]["debug_id"])
            self.assertEqual(json.loads(item["request_body"]["text"]), json.loads(raw))
            self.assertEqual(json.loads(item["attempts"][0]["request_body"]["text"]), sent)


class ToolRuntimeTests(unittest.IsolatedAsyncioTestCase):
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
            self.assertFalse(codex.runtime_metadata()["tool_history_limit_enabled"])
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
                self.assertTrue(config["features"]["tool_history_limit"])
                self.assertNotIn("tool_history_limit", (await client.get("/control/claude/api/ui-config")).json()["features"])
                payload = {"port": 17890, "database_path": str(source)}
                for enabled in (True, False, True):
                    response = await client.post("/control/codex/api/runtime-settings",
                        json={**payload, "tool_history_limit_enabled": enabled}, headers={"X-Local-Proxy-Control": "1"})
                    self.assertEqual(response.status_code, 200)
                    self.assertIs(response.json()["tool_history_limit_enabled"], enabled)
                    self.assertIs((await client.get("/control/codex/api/runtime-settings")).json()["tool_history_limit_enabled"], enabled)
                    self.assertIs(build().runtime_metadata()["tool_history_limit_enabled"], enabled)
                before = store.snapshot()
                for invalid in ("false", 0, 1, None):
                    response = await client.post("/control/codex/api/runtime-settings",
                        json={**payload, "port": 18888, "tool_history_limit_enabled": invalid},
                        headers={"X-Local-Proxy-Control": "1"})
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(store.snapshot(), before)
                    self.assertTrue(load_protocol_settings(root / "codex-settings.json")["tool_history_limit_enabled"])
                coordinator.apply_runtime_settings("claude", {**payload, "tool_history_limit_enabled": False})
                self.assertTrue(codex.runtime_metadata()["tool_history_limit_enabled"])
            with self.assertRaises(ValueError):
                codex.apply_runtime_preferences({"tool_history_limit_enabled": "false"})
            save_protocol_settings({"tool_history_limit_enabled": "false"}, root / "invalid.json")
            self.assertFalse(load_protocol_settings(root / "invalid.json")["tool_history_limit_enabled"])
