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
from local_proxy.protocols.responses_history import (
    CONVERSATION_TURN_LIMIT, count_conversation_turns, limit_conversation_history,
)
from local_proxy.request_debug import RequestDebugStore
from local_proxy.server import ProxyProfile
from local_proxy.shared_settings import (
    SharedRuntimeCoordinator, SharedSettingsStore, load_protocol_settings, save_protocol_settings,
)


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode("utf8")


def message(role, text):
    return {"type": "message", "role": role, "content": text}


def history(count=103):
    items = [message("system", "系统约束"), message("user", "原始问题")]
    for index in range(count):
        items.extend([
            {"type": "reasoning", "id": f"r{index}", "encrypted_content": f"opaque-{index}"},
            {"type": "function_call", "id": f"f{index}", "call_id": f"c{index}", "name": "run", "arguments": "{}"},
            {"type": "function_call_output", "call_id": f"c{index}", "output": f"结果 {index}"},
        ])
    items.append(message("user", "继续当前任务"))
    return {"model": "gpt-test", "input": items, "instructions": "顶层约束", "tools": []}


class ConversationHistoryTests(unittest.TestCase):
    def trim(self, body):
        before = copy.deepcopy(body)
        result = limit_conversation_history(encoded(body), {})
        self.assertEqual(body, before)
        self.assertIsNotNone(result)
        actual = json.loads(result)
        self.assertLessEqual(count_conversation_turns(actual["input"]), 99)
        self.assertIsNone(limit_conversation_history(result, {}))
        return actual

    def test_boundary_keeps_latest_99_complete_runs_and_current_question(self):
        self.assertEqual(CONVERSATION_TURN_LIMIT, 99)
        for count in (0, 1, 98, 99):
            self.assertIsNone(limit_conversation_history(encoded(history(count)), {}))
        for count in (100, 103, 500):
            with self.subTest(count=count):
                actual = self.trim(history(count))
                self.assertEqual(count_conversation_turns(actual["input"]), 99)
                reasoning = [x["id"] for x in actual["input"] if x.get("type") == "reasoning"]
                self.assertEqual(reasoning, [f"r{i}" for i in range(count - 99, count)])
                self.assertIn(message("user", "原始问题"), actual["input"])
                self.assertEqual(actual["input"][-1], message("user", "继续当前任务"))
                self.assertEqual(actual["instructions"], "顶层约束")
                self.assertEqual(len([x for x in actual["input"] if x.get("type") == "function_call_output"]), 99)

    def test_user_history_deleted_but_question_and_all_constraints_retained(self):
        items = []
        for i in range(103):
            items.extend([message("user", f"问题{i}"), message("assistant", f"回复{i}")])
        items.insert(1, message("developer", "开发约束"))
        items.insert(5, message("system", "安全约束"))
        items.append(message("user", "当前问题"))
        actual = self.trim({"input": items})["input"]
        self.assertEqual([x["content"] for x in actual if x.get("role") == "assistant"], [f"回复{i}" for i in range(4, 103)])
        self.assertEqual([x["content"] for x in actual if x.get("role") == "user"], [f"问题{i}" for i in range(4, 103)] + ["当前问题"])
        for role, text in (("developer", "开发约束"), ("system", "安全约束")):
            self.assertIn(message(role, text), actual)

    def test_contiguous_reasoning_messages_and_parallel_calls_count_as_one_run(self):
        items = []
        for i in range(100):
            items.extend([
                {"type": "reasoning", "id": f"r{i}"}, {"type": "reasoning"},
                message("assistant", "工具前说明"),
                {"type": "function_call", "call_id": f"a{i}"},
                {"type": "custom_tool_call", "call_id": f"b{i}"},
                {"type": "custom_tool_call_output", "call_id": f"b{i}", "output": "b"},
                {"type": "function_call_output", "call_id": f"a{i}", "output": "a"},
            ])
        self.assertEqual(count_conversation_turns(items), 100)
        actual = self.trim({"input": items})["input"]
        self.assertEqual(len(actual), 99 * 7)
        self.assertEqual(actual[0]["id"], "r1")

    def test_reasoning_only_runs_are_also_removed(self):
        items = [part for i in range(100) for part in (message("user", str(i)), {"type": "reasoning", "id": f"r{i}"})]
        actual = self.trim({"input": items})["input"]
        self.assertEqual(actual[0], message("user", "1"))
        self.assertNotIn({"type": "reasoning", "id": "r0"}, actual)

    def test_reference_to_question_does_not_replace_its_only_concrete_copy(self):
        body = history(103)
        body["input"][1]["id"] = "question"
        body["input"].insert(2, {"type": "item_reference", "id": "question"})
        actual = self.trim(body)["input"]
        self.assertIn(body["input"][1], actual)

    def test_cutoff_crossing_pair_removed_without_dropping_recent_pending_call(self):
        body = history(100)
        # The old call result arrives after the next assistant run has started.
        old_result = body["input"].pop(4)
        body["input"].insert(6, old_result)
        body["input"].insert(4, message("developer", "分段约束"))
        body["input"].extend([{"type": "reasoning"}, {"type": "function_call", "call_id": "pending"}])
        actual = self.trim(body)["input"]
        self.assertFalse(any(x.get("call_id") == "c0" for x in actual))
        self.assertIn({"type": "function_call", "call_id": "pending"}, actual)

    def test_reused_call_ids_and_duplicate_item_ids_do_not_remove_retained_pairs(self):
        body = history(100)
        for item in body["input"]:
            if item.get("call_id") in ("c0", "c1"):
                item["call_id"] = "reused"
            if item.get("id") in ("r0", "r1"):
                item["id"] = "shared"
        body["input"].insert(6, {"type": "item_reference", "id": "shared"})
        body["input"].insert(4, {"type": "item_reference", "id": "f0"})
        actual = self.trim(body)["input"]
        self.assertEqual(sum(x.get("call_id") == "reused" for x in actual), 2)
        self.assertIn({"type": "item_reference", "id": "shared"}, actual)
        self.assertNotIn({"type": "item_reference", "id": "f0"}, actual)

    def test_recounts_when_deletion_resolves_ambiguous_reference_into_assistant(self):
        items = [x for i in range(100) for x in (
            message("user", f"问题{i}"), message("assistant", f"回复{i}"))]
        items[0]["id"] = items[-1]["id"] = "shared"
        items.extend([message("user", "当前问题"), {"type": "item_reference", "id": "shared"}])
        self.assertEqual(count_conversation_turns(items), 100)
        actual = self.trim({"input": items})["input"]
        self.assertEqual(count_conversation_turns(actual), 99)
        self.assertIn(message("user", "当前问题"), actual)

    def test_hosted_and_client_tool_types_and_typeless_messages(self):
        for kind, output in (("computer_call", "computer_call_output"), ("shell_call", "shell_call_output"),
                             ("local_shell_call", "local_shell_call_output"), ("apply_patch_call", "apply_patch_call_output")):
            items = [x for i in range(100) for x in ({"type": kind, "call_id": str(i)}, {"type": output, "call_id": str(i)})]
            self.assertEqual(len(self.trim({"input": items})["input"]), 198)
        for kind in ("web_search_call", "file_search_call", "code_interpreter_call", "image_generation_call", "mcp_call", "mcp_list_tools"):
            items = [x for i in range(100) for x in ({"role": "user", "content": str(i)}, {"type": kind})]
            self.assertEqual(count_conversation_turns(self.trim({"input": items})["input"]), 99)
        items = [x for i in range(100) for x in ({"type": "mcp_approval_request", "id": str(i)}, {"type": "mcp_approval_response", "approval_request_id": str(i)})]
        self.assertEqual(len(self.trim({"input": items})["input"]), 198)

    def test_unknown_items_and_unmatched_results_are_not_reinterpreted(self):
        body = history(100)
        unknown = [{"type": "future_item", "opaque": "keep"}, {"type": ["invalid"]}, "opaque"]
        body["input"][:0] = unknown
        body["input"].append({"type": "function_call_output", "call_id": "already-orphaned", "output": "keep"})
        actual = self.trim(body)["input"]
        self.assertEqual(actual[:3], unknown)
        self.assertEqual(actual[-1]["call_id"], "already-orphaned")

    def test_invalid_payloads_are_unchanged(self):
        for raw in (b"invalid", b"[]", b"null", b'{}', b'{"input":"question"}'):
            self.assertIsNone(limit_conversation_history(raw, {}))

    def test_compaction_metadata_does_not_exempt_history_from_limiting(self):
        metadata = {"request_kind": "compaction"}
        for source in ("headers", "metadata", "request_kind"):
            body, headers = history(), {}
            if source == "headers":
                headers["X-Codex-Turn-Metadata"] = json.dumps(metadata)
            elif source == "metadata":
                body["client_metadata"] = {"x-codex-turn-metadata": json.dumps(metadata)}
            else:
                body["client_metadata"] = metadata
            result = limit_conversation_history(encoded(body), headers)
            self.assertIsNotNone(result)
            actual = json.loads(result)
            self.assertEqual(count_conversation_turns(actual["input"]), 99)
            self.assertEqual(actual.get("client_metadata"), body.get("client_metadata"))
            self.assertEqual(actual["instructions"], body["instructions"])
            self.assertIsNone(limit_conversation_history(result, headers))
            self.assertIsNone(limit_conversation_history(encoded(history(99)), headers))


class ConversationForwardingTests(unittest.IsolatedAsyncioTestCase):
    async def make_client(self, handler, *, settings=None, unified=False, debug=None, model_mappings=None,
                          retry_policy=None, **kwargs):
        upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(upstream.aclose)
        router = ProviderRouter((ProxyProvider("relay", "Relay", "https://relay.test/v1", True,
                                api_key="test-key", model_mappings=model_mappings or {}),))
        settings = settings if settings is not None else {"conversation_turn_limit_enabled": True}
        if unified:
            codex = ProxyProfile(service_id="codex", service_name="codex-local-proxy", router=router,
                                 upstream_client=upstream, retry_policy=retry_policy,
                                 runtime_settings_snapshot=lambda: dict(settings))
            claude = ProxyProfile(service_id="claude", service_name="claude-local-proxy", router=router,
                                  upstream_client=upstream, retry_policy=retry_policy,
                                  runtime_settings_snapshot=lambda: dict(settings),
                                  allowed_proxy_paths=frozenset({"messages"}))
            app = create_proxy_app(codex_profile=codex, claude_profile=claude)
        else:
            app = create_proxy_app(router, client=upstream, runtime_settings_snapshot=lambda: dict(settings),
                                   request_debug_store=debug, retry_policy=retry_policy, **kwargs)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_toggle_off_and_legacy_settings_preserve_exact_bytes_on_both_routes(self):
        for unified in (False, True):
            captured = []
            def handle(request):
                captured.append(request.content)
                return httpx.Response(200, content=b"ok")
            settings = {"reasoning_history_limit_enabled": True, "tool_history_limit_enabled": True,
                        "reasoning_history_limit_count": 1, "tool_history_limit_count": 1}
            client = await self.make_client(handle, settings=settings, unified=unified)
            raw = encoded(history())
            for enabled in (None, False, True, False):
                if enabled is not None:
                    settings["conversation_turn_limit_enabled"] = enabled
                self.assertEqual((await client.post("/v1/responses", content=raw)).status_code, 200)
                self.assertEqual(count_conversation_turns(json.loads(captured[-1])["input"]), 99 if enabled else 103)
                if not enabled:
                    self.assertEqual(captured[-1], raw)
            settings["conversation_turn_limit_enabled"] = True
            for path, method, headers in (("/v1/responses", "PUT", {}), ("/v1/responses/compact", "PUT", {})):
                self.assertEqual((await client.request(method, path, content=raw, headers=headers)).status_code, 200)
                self.assertEqual(captured[-1], raw)
            if unified:
                self.assertEqual((await client.post("/v1/messages", content=raw)).status_code, 200)
                self.assertEqual(captured[-1], raw)

    async def test_compaction_105_turn_is_trimmed_only_when_enabled(self):
        cases = (
            ("/v1/responses/compact", {}, None),
            ("/v1/responses", {"x-codex-turn-metadata": '{"request_kind":"compaction"}'}, None),
            ("/v1/responses", {}, {"request_kind": "compaction"}),
            ("/v1/responses", {}, {"x-codex-turn-metadata": '{"request_kind":"compaction"}'}),
        )
        for unified in (False, True):
            for path, headers, metadata in cases:
                with self.subTest(unified=unified, path=path, headers=headers, metadata=metadata):
                    captured = []
                    settings = {"conversation_turn_limit_enabled": False}
                    def handle(request):
                        sent = json.loads(request.content)
                        captured.append(sent)
                        turns = count_conversation_turns(sent["input"])
                        if turns >= 100:
                            return httpx.Response(400, json={"error": {
                                "code": "session_turn_limit_exceeded", "message": f"reached {turns} model turns"}})
                        return httpx.Response(200, json={"object": "response.compaction", "output": []})
                    client = await self.make_client(
                        handle,
                        settings=settings,
                        unified=unified,
                        retry_policy=RetryPolicy(max_attempts=1),
                    )
                    body = history(105)
                    body["input"].insert(1, message("developer", "保留开发约束"))
                    body["instructions"] = "压缩保留工作进度与关键约束"
                    if metadata is not None:
                        body["client_metadata"] = metadata
                    raw = encoded(body)
                    response = await client.post(path, content=raw, headers=headers)
                    self.assertEqual(response.status_code, 502)
                    self.assertEqual(captured[-1], body)
                    settings["conversation_turn_limit_enabled"] = True
                    response = await client.post(path, content=raw, headers=headers)
                    self.assertEqual(response.status_code, 200, response.text)
                    sent = captured[-1]
                    self.assertEqual(count_conversation_turns(sent["input"]), 99)
                    self.assertEqual(sent["instructions"], body["instructions"])
                    self.assertEqual(sent.get("client_metadata"), metadata)
                    self.assertIn(message("system", "系统约束"), sent["input"])
                    self.assertIn(message("developer", "保留开发约束"), sent["input"])
                    self.assertEqual(sent["input"][-1], message("user", "继续当前任务"))
                    reasoning = [item["id"] for item in sent["input"] if item.get("type") == "reasoning"]
                    self.assertEqual(reasoning, [f"r{i}" for i in range(6, 105)])
                    calls = [item["call_id"] for item in sent["input"] if item.get("type") == "function_call"]
                    outputs = [item["call_id"] for item in sent["input"] if item.get("type") == "function_call_output"]
                    self.assertEqual(calls, outputs)
                    self.assertEqual(len(calls), 99)
    async def test_retry_uses_toggle_snapshot_next_request_uses_new_value(self):
        for path, headers in (("/v1/responses", {}), ("/v1/responses/compact", {}),
                              ("/v1/responses", {"x-codex-turn-metadata": '{"request_kind":"compaction"}'})):
            with self.subTest(path=path, headers=headers):
                settings, captured = {"conversation_turn_limit_enabled": True}, []
                def handle(request):
                    captured.append(request.content)
                    if len(captured) == 1:
                        settings["conversation_turn_limit_enabled"] = False
                        return httpx.Response(503, content=b"retry")
                    return httpx.Response(200, content=b"ok")
                client = await self.make_client(handle, settings=settings, retry_policy=RetryPolicy(max_attempts=2, delay_seconds=0))
                raw = encoded(history())
                self.assertEqual((await client.post(path, content=raw, headers=headers)).status_code, 200)
                self.assertEqual(captured[0], captured[1])
                self.assertEqual(count_conversation_turns(json.loads(captured[1])["input"]), 99)
                await client.post(path, content=raw, headers=headers)
                self.assertEqual(captured[2], raw)

    async def test_debug_original_and_mapped_sending_copy(self):
        for path, headers in (("/v1/responses", {}), ("/v1/responses/compact", {}),
                              ("/v1/responses", {"x-codex-turn-metadata": '{"request_kind":"compaction"}'})):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as directory:
                store = RequestDebugStore(Path(directory) / "debug.sqlite3")
                captured = []
                def handle(request):
                    captured.append(request.content)
                    return httpx.Response(200, content=b"ok")
                client = await self.make_client(handle, debug=store,
                    settings={"conversation_turn_limit_enabled": True, "full_request_logging_enabled": True},
                    model_mappings={"gpt-test": "gpt-mapped"})
                raw = encoded(history(105))
                self.assertEqual((await client.post(path, content=raw, headers=headers)).status_code, 200)
                # Mapping remains restricted to the ordinary Responses endpoint.
                self.assertEqual(json.loads(captured[0])["model"], "gpt-test" if path.endswith('/compact') else "gpt-mapped")
                self.assertEqual(count_conversation_turns(json.loads(captured[0])["input"]), 99)
                item = store.get(store.list()[0]["debug_id"])
                self.assertEqual(json.loads(item["request_body"]["text"]), json.loads(raw))
                self.assertEqual(json.loads(item["attempts"][0]["request_body"]["text"]), json.loads(captured[0]))

    async def test_item_id_repair_targets_trimmed_sending_indexes(self):
        captured = []
        def handle(request):
            captured.append(json.loads(request.content))
            if len(captured) == 1:
                return httpx.Response(400, json={"error": {
                    "type": "invalid_request_error", "code": "invalid_value", "param": "input[2].id"}})
            return httpx.Response(200, content=b"ok")
        client = await self.make_client(handle, protocol_adapter=DeepSeekDSMLProtocol())
        self.assertEqual((await client.post("/v1/responses", json=history())).status_code, 200)
        self.assertEqual(len(captured), 2)
        self.assertEqual(captured[0]["input"][2]["id"], "r4")
        self.assertNotIn("id", captured[1]["input"][2])
        self.assertEqual(captured[0]["input"][:2], captured[1]["input"][:2])
        self.assertEqual(count_conversation_turns(captured[1]["input"]), 99)


class ConversationRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_defaults_legacy_config_persistence_validation_and_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.db"
            source.touch()
            path = root / "codex-settings.json"
            path.write_text(json.dumps({"reasoning_history_limit_enabled": True, "tool_history_limit_enabled": True}), encoding="utf8")
            self.assertFalse(load_protocol_settings(path)["conversation_turn_limit_enabled"])
            def build():
                with mock.patch.object(codex_profile, "load_local_proxy_providers", return_value=()), \
                     mock.patch.object(codex_profile.httpx, "AsyncClient"), mock.patch.object(codex_profile, "CurlClient"):
                    return codex_profile.build_codex_profile(database=source, port=17890, data_root=root)
            codex = build()
            self.addCleanup(codex.request_debug_store.close)
            claude = ProxyProfile(service_id="claude", service_name="claude-local-proxy", router=ProviderRouter(()),
                                  upstream_client=codex.upstream_client, runtime_metadata=lambda: {},
                                  ui_config=lambda: claude_profile.claude_ui_config(17890, root))
            for profile in (codex, claude):
                profile.load_runtime_database = lambda _: ()
                profile.apply_runtime_database = lambda *_: None
            shared = SharedSettingsStore(path=root / "shared.json")
            coordinator = SharedRuntimeCoordinator(shared, (codex, claude), active_port=17890)
            app = create_proxy_app(codex_profile=codex, claude_profile=claude)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                config = (await client.get("/control/codex/api/ui-config")).json()
                self.assertTrue(config["features"]["conversation_turn_limit"])
                for old in ("reasoning_history_limit", "tool_history_limit"):
                    self.assertNotIn(old, config["features"])
                    self.assertNotIn(old + "_enabled", codex.runtime_metadata())
                self.assertNotIn("conversation_turn_limit", (await client.get("/control/claude/api/ui-config")).json()["features"])
                self.assertFalse((await client.get("/control/codex/api/runtime-settings")).json()["conversation_turn_limit_enabled"])
                self.assertTrue((await client.get("/control/codex/api/runtime-settings")).json()["show_monitor_management"])
                payload = {"port": 17890, "database_path": str(source)}
                for enabled in (True, False, True):
                    response = await client.post("/control/codex/api/runtime-settings",
                        json={**payload, "conversation_turn_limit_enabled": enabled}, headers={"X-Local-Proxy-Control": "1"})
                    self.assertEqual(response.status_code, 200)
                    self.assertIs(response.json()["conversation_turn_limit_enabled"], enabled)
                    self.assertIs(load_protocol_settings(path)["conversation_turn_limit_enabled"], enabled)
                    reloaded = build()
                    self.addCleanup(reloaded.request_debug_store.close)
                    self.assertIs(reloaded.runtime_metadata()["conversation_turn_limit_enabled"], enabled)
                for visible in (False, True):
                    response = await client.post("/control/codex/api/runtime-settings",
                        json={**payload, "show_monitor_management": visible}, headers={"X-Local-Proxy-Control": "1"})
                    self.assertEqual(response.status_code, 200)
                    self.assertIs(response.json()["show_monitor_management"], visible)
                    self.assertIs(load_protocol_settings(path)["show_monitor_management"], visible)
                before = shared.snapshot(), path.read_bytes()
                for invalid in (None, "true", "false", 0, 1, [], {}):
                    response = await client.post("/control/codex/api/runtime-settings",
                        json={**payload, "port": 18888, "conversation_turn_limit_enabled": invalid},
                        headers={"X-Local-Proxy-Control": "1"})
                    self.assertEqual(response.status_code, 422, invalid)
                    self.assertEqual((shared.snapshot(), path.read_bytes()), before)
                    with self.assertRaises(ValueError):
                        codex.apply_runtime_preferences({"conversation_turn_limit_enabled": invalid})
                for invalid in (None, "true", 0, 1, [], {}):
                    response = await client.post("/control/codex/api/runtime-settings",
                        json={**payload, "show_monitor_management": invalid},
                        headers={"X-Local-Proxy-Control": "1"})
                    self.assertEqual(response.status_code, 422, invalid)
                    self.assertEqual((shared.snapshot(), path.read_bytes()), before)
                    with self.assertRaises(ValueError):
                        codex.apply_runtime_preferences({"show_monitor_management": invalid})
                coordinator.apply_runtime_settings("claude", {**payload, "conversation_turn_limit_enabled": False})
                self.assertTrue(codex.runtime_metadata()["conversation_turn_limit_enabled"])
                codex.apply_runtime_preferences({"reasoning_history_limit_enabled": True, "tool_history_limit_count": 1})
                self.assertEqual(path.read_bytes(), before[1])
            for invalid in ("false", 1, None):
                save_protocol_settings({"conversation_turn_limit_enabled": invalid}, path)
                self.assertFalse(load_protocol_settings(path)["conversation_turn_limit_enabled"])


if __name__ == "__main__":
    unittest.main()
