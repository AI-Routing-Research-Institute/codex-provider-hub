import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from local_proxy import codex_profile
from local_proxy.core import ProviderRouter, RetryPolicy, create_proxy_app
from local_proxy.protocols.responses_history import limit_reasoning_history, limit_tool_history
from local_proxy.server import ProxyProfile
from local_proxy.shared_settings import SharedRuntimeCoordinator, SharedSettingsStore, load_protocol_settings, save_protocol_settings
from tests import test_reasoning_history_limit as reasoning_tests
from tests.test_tool_history_limit import encoded, history, tool_calls


class HistoryLimitCountTests(unittest.TestCase):
    def test_configurable_counts_preserve_pending_calls_and_references(self):
        original = history(8, 12)
        original["input"].extend([
            {"type": "function_call", "call_id": "pending", "arguments": "{}"},
            {"type": "item_reference", "id": "rs_0"},
            {"type": "item_reference", "id": "tool_0"},
        ])
        for count in (1, 3, 8, 100000):
            raw = encoded(original)
            first = limit_reasoning_history(raw, {}, limit=count) or raw
            result = json.loads(limit_tool_history(first, {}, limit=count) or first)
            self.assertEqual(sum(x.get("type") == "reasoning" for x in result["input"]), min(count, 12))
            self.assertEqual([x["call_id"] for x in tool_calls(result)],
                             [f"call_{i}" for i in range(max(0, 8-count), 8)] + ["pending"])
            outputs = {x.get("call_id") for x in result["input"] if x.get("type") in ("function_call_output", "custom_tool_call_output")}
            self.assertEqual(outputs, {f"call_{i}" for i in range(max(0, 8-count), 8)})
            self.assertEqual(result["reasoning"], original["reasoning"])
            if count < 8:
                self.assertFalse(any(x.get("type") == "item_reference" for x in result["input"]))
        for invalid in (0, -1, 100001, True, False, 2.0, "2", None):
            for limiter in (limit_reasoning_history, limit_tool_history):
                with self.subTest(invalid=invalid, limiter=limiter.__name__), self.assertRaises(ValueError):
                    limiter(encoded(original), {}, limit=invalid)

    def test_old_and_invalid_config_use_new_defaults_and_valid_counts_survive_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(json.dumps({"reasoning_history_limit_enabled": True}), encoding="utf8")
            old = load_protocol_settings(path)
            self.assertTrue(old["reasoning_history_limit_enabled"])
            self.assertEqual((old["reasoning_history_limit_count"], old["tool_history_limit_count"]), (260, 85))
            for invalid in (None, True, 0, 1.5, "260", 100001):
                save_protocol_settings({"reasoning_history_limit_count": invalid, "tool_history_limit_count": invalid}, path)
                loaded = load_protocol_settings(path)
                self.assertEqual((loaded["reasoning_history_limit_count"], loaded["tool_history_limit_count"]), (260, 85))
                path.write_text(json.dumps({"reasoning_history_limit_count": invalid, "tool_history_limit_count": invalid}), encoding="utf8")
                self.assertEqual(load_protocol_settings(path)["reasoning_history_limit_count"], 260)
            save_protocol_settings({**old, "reasoning_history_limit_count": 123, "tool_history_limit_count": 7}, path)
            loaded = load_protocol_settings(path)
            self.assertEqual((loaded["reasoning_history_limit_count"], loaded["tool_history_limit_count"]), (123, 7))


class HistoryLimitCountIntegrationTests(unittest.IsolatedAsyncioTestCase):
    make_client = reasoning_tests.ReasoningForwardingTests.make_client

    async def test_both_routes_use_configured_counts_and_compaction_keeps_original(self):
        for unified in (False, True):
            captured = []
            def handle(request):
                captured.append(request.content)
                return httpx.Response(200, content=b"ok")
            settings = {"reasoning_history_limit_enabled": True, "tool_history_limit_enabled": True,
                        "reasoning_history_limit_count": 2, "tool_history_limit_count": 3}
            client = await self.make_client(handle, settings=settings, unified=unified)
            raw = encoded(history(11, 14))
            for reason, tool in ((True, True), (False, True), (True, False), (False, False)):
                settings.update(reasoning_history_limit_enabled=reason, tool_history_limit_enabled=tool)
                self.assertEqual((await client.post("/v1/responses", content=raw)).status_code, 200)
                sent = json.loads(captured[-1])
                self.assertEqual(sum(x.get("type") == "reasoning" for x in sent["input"]), 2 if reason else 14)
                self.assertEqual(len(tool_calls(sent)), 3 if tool else 11)
            settings.update(reasoning_history_limit_enabled=True, tool_history_limit_enabled=True)
            for path, headers in (("/v1/responses/compact", {}),
                                  ("/v1/responses", {"x-codex-turn-metadata": '{"request_kind":"compaction"}'})):
                await client.post(path, content=raw, headers=headers)
                self.assertEqual(captured[-1], raw)
            if unified:
                await client.post("/v1/messages", content=raw)
                self.assertEqual(captured[-1], raw)

    async def test_retry_uses_original_count_snapshot_and_next_request_uses_new_values(self):
        captured = []
        settings = {"reasoning_history_limit_enabled": True, "tool_history_limit_enabled": True,
                    "reasoning_history_limit_count": 2, "tool_history_limit_count": 3}
        def handle(request):
            captured.append(json.loads(request.content))
            if len(captured) == 1:
                settings.update(reasoning_history_limit_count=9, tool_history_limit_count=10)
                return httpx.Response(503, content=b"retry")
            return httpx.Response(200, content=b"ok")
        client = await self.make_client(handle, settings=settings, retry_policy=RetryPolicy(max_attempts=2, delay_seconds=0))
        raw = encoded(history(11, 14))
        self.assertEqual((await client.post("/v1/responses", content=raw)).status_code, 200)
        self.assertEqual(captured[0], captured[1])
        self.assertEqual(len(tool_calls(captured[1])), 3)
        self.assertEqual(sum(x.get("type") == "reasoning" for x in captured[1]["input"]), 2)
        await client.post("/v1/responses", content=raw)
        self.assertEqual(len(tool_calls(captured[2])), 10)
        self.assertEqual(sum(x.get("type") == "reasoning" for x in captured[2]["input"]), 9)

    async def test_runtime_counts_persist_with_switch_off_and_reject_invalid_without_partial_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.db"
            source.touch()
            def build():
                with mock.patch.object(codex_profile, "load_local_proxy_providers", return_value=()), \
                     mock.patch.object(codex_profile.httpx, "AsyncClient"), mock.patch.object(codex_profile, "CurlClient"):
                    return codex_profile.build_codex_profile(database=source, port=17890, data_root=root)
            codex = build()
            claude = ProxyProfile(service_id="claude", service_name="claude-local-proxy", router=ProviderRouter(()),
                                  upstream_client=codex.upstream_client, runtime_metadata=lambda: {})
            for profile in (codex, claude):
                profile.load_runtime_database = lambda _: ()
                profile.apply_runtime_database = lambda *_: None
            shared = SharedSettingsStore(path=root / "shared.json")
            coordinator = SharedRuntimeCoordinator(shared, (codex, claude), active_port=17890)
            app = create_proxy_app(codex_profile=codex, claude_profile=claude)
            fields = ("reasoning_history_limit_count", "tool_history_limit_count")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                defaults = (await client.get("/control/codex/api/runtime-settings")).json()
                self.assertEqual(tuple(defaults[x] for x in fields), (260, 85))
                payload = {"port": 17890, "database_path": str(source)}
                for reason, tool in ((1, 100000), (400, 5), (260, 85)):
                    response = await client.post("/control/codex/api/runtime-settings",
                        json={**payload, fields[0]: reason, fields[1]: tool, "reasoning_history_limit_enabled": False},
                        headers={"X-Local-Proxy-Control": "1"})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(tuple(response.json()[x] for x in fields), (reason, tool))
                    self.assertEqual(tuple(build().runtime_metadata()[x] for x in fields), (reason, tool))
                before_shared, before_settings = shared.snapshot(), (root / "codex-settings.json").read_bytes()
                for field in fields:
                    for invalid in (None, True, False, "2", 2.0, 0, -1, 100001):
                        response = await client.post("/control/codex/api/runtime-settings",
                            json={**payload, "port": 18888, field: invalid}, headers={"X-Local-Proxy-Control": "1"})
                        self.assertEqual(response.status_code, 422, (field, invalid))
                        self.assertEqual(shared.snapshot(), before_shared)
                        self.assertEqual((root / "codex-settings.json").read_bytes(), before_settings)
                        with self.assertRaises(ValueError): codex.apply_runtime_preferences({field: invalid})
                coordinator.apply_runtime_settings("claude", {**payload, fields[0]: 12, fields[1]: 13})
                self.assertEqual(tuple(codex.runtime_metadata()[x] for x in fields), (260, 85))
