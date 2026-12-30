import asyncio
import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import httpx

from local_proxy.codex_profile import build_codex_profile
from local_proxy.codex_role_settings import (
    MODEL_EFFORTS, RoleModelSettings, apply_role_model_settings, normalize_role_model_settings,
)
from local_proxy.core import ProviderRouter, RetryPolicy, UsageStore, create_proxy_app
from local_proxy.server import ProxyProfile, create_unified_proxy_app
from local_proxy.shared_settings import load_protocol_settings, save_protocol_settings
from tests.test_codex_provider_roles import CONTROL, ROLES, headers, providers


class RoleModelSettingsTests(unittest.TestCase):
    def test_settings_normalization_round_trip_and_invalid_combinations(self):
        settings = {
            "subagent": {"model": " gpt-6.3-astra ", "reasoning_effort": " high "},
            "compaction": {"reasoning_effort": "low"},
            "extra": {"model": "gpt-6.3-astra"},
        }
        expected = {"subagent": {"model": "gpt-6.3-astra", "reasoning_effort": "high"},
                    "compaction": {"reasoning_effort": "low"}}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            self.assertEqual(load_protocol_settings(path)["role_model_settings"], {})
            save_protocol_settings({"provider_roles": ROLES, "role_model_settings": settings}, path)
            self.assertEqual(load_protocol_settings(path)["role_model_settings"], expected)
            self.assertEqual(load_protocol_settings(path)["provider_roles"], ROLES)
        self.assertEqual(normalize_role_model_settings({"subagent": []}), {})
        self.assertEqual(normalize_role_model_settings({"subagent": {"model": [], "reasoning_effort": {}}}), {})
        self.assertEqual(normalize_role_model_settings({"subagent": {"model": "unknown", "reasoning_effort": "ultra"}}), {})
        with self.assertRaises(ValueError):
            RoleModelSettings("gpt-6.3-astra", "none").validate()
        RoleModelSettings("gpt-6-luna", "none").validate()

    def test_rewrite_preserves_inherited_bytes_and_unrelated_configuration(self):
        body = {
            "model": "client-model", "reasoning_effort": "max",
            "reasoning": {"effort": "high", "summary": "auto",
                          "experimental": {"persistent": {"deadline": "24h"}, "other": True}},
            "input": [{"type": "configuration_update", "reasoning": {"effort": "disabled"},
                       "text": {"verbosity": "low"}},
                      {"type": "configuration_update", "text": {"verbosity": "high"}},
                      {"role": "user", "content": "fixture"}],
        }
        raw = json.dumps(body, indent=2).encode()
        self.assertIs(apply_role_model_settings(raw, RoleModelSettings()), raw)
        model_only = json.loads(apply_role_model_settings(raw, RoleModelSettings(model="gpt-6.3-astra")))
        self.assertEqual(model_only, dict(body, model="gpt-6.3-astra"))
        rewritten = json.loads(apply_role_model_settings(raw, RoleModelSettings(reasoning_effort="low")))
        self.assertEqual(rewritten["model"], body["model"])
        self.assertNotIn("reasoning_effort", rewritten)
        self.assertEqual(rewritten["reasoning"], {"effort": "low", "summary": "auto", "experimental": {"other": True}})
        self.assertEqual(rewritten["input"][0]["reasoning"]["effort"], "low")
        self.assertEqual(rewritten["input"][0]["text"], body["input"][0]["text"])
        self.assertEqual(rewritten["input"][1:], body["input"][1:])
        for invalid in (b"not-json", b"[]"):
            self.assertEqual(apply_role_model_settings(invalid, RoleModelSettings(reasoning_effort="high")), invalid)

    def test_profile_persists_atomic_settings_and_preserves_models_after_provider_deletion(self):
        with (tempfile.TemporaryDirectory() as temp,
              patch("local_proxy.codex_profile.load_local_proxy_providers", return_value=providers()),
              patch("local_proxy.codex_profile.httpx.AsyncClient"),
              patch("local_proxy.codex_profile.CurlClient")):
            root = Path(temp)

            def build():
                return build_codex_profile(database=root / "catalog.db", port=18000, data_root=root)

            profile = build()
            profile.router.set_provider_role("subagent", "agent", model="gpt-6.3-astra", reasoning_effort="max")
            profile.router.set_provider_role("compaction", reasoning_effort="low")
            restored = build()
            self.assertEqual(restored.router.provider_roles(), {"subagent": "agent"})
            self.assertEqual(restored.router.role_model_settings(), profile.router.role_model_settings())
            restored.router.replace_providers([providers()[0]])
            self.assertEqual(build().router.provider_roles(), {})
            self.assertEqual(build().router.role_model_settings(), profile.router.role_model_settings())

    def test_interrupted_request_recovers_original_effort_and_override(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "usage.sqlite3"
            store = UsageStore(path)
            store.start_inflight_request(request_id=17, started_at=time.time(), provider_id="agent", thread_id=None,
                                         model="client-model", reasoning_effort="high")
            store.update_inflight_request(17, reasoning_effort_update="disabled", reasoning_mode="persistent",
                                          reasoning_effort_override="low", upstream_model="gpt-6.3-astra")
            recovered = UsageStore(path).request_history(window="24h", now=time.time())["items"][0]
            self.assertEqual(recovered["outcome"], "interrupted")
            self.assertEqual(recovered["reasoning_effort"], "high")
            self.assertEqual(recovered["reasoning_effort_update"], "disabled")
            self.assertEqual(recovered["reasoning_effort_override"], "low")
            self.assertEqual(recovered["upstream_model"], "gpt-6.3-astra")


class RoleModelControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_servers_partial_updates_validation_and_independent_reset(self):
        for unified in (False, True):
            with self.subTest(unified=unified):
                saved = []
                router = ProviderRouter(providers(), on_role_settings_changed=lambda roles, models: saved.append((roles, models)))
                upstream = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200)))
                self.addAsyncCleanup(upstream.aclose)
                if unified:
                    app = create_unified_proxy_app(
                        ProxyProfile("codex", "codex-local-proxy", router, upstream, owns_client=False),
                        ProxyProfile("claude", "claude-local-proxy", ProviderRouter(providers()), upstream, owns_client=False),
                    )
                    prefix = "/control/codex"
                else:
                    app, prefix = create_proxy_app(router, client=upstream), "/control"
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                    url = prefix + "/api/providers/roles"
                    if unified:
                        claude = (await client.get("/control/claude/api/status")).json()
                        self.assertNotIn("role_model_options", claude)
                        self.assertNotIn("role_model_settings", claude)
                    self.assertEqual((await client.post(url, json={"role": "subagent", "model": None})).status_code, 403)
                    for entry in ({"model": "other-model"}, {"model": []}, {"reasoning_effort": 1},
                                  {"reasoning_effort": "persistent"}, {"reasoning_effort": "ultra"},
                                  {"model": "gpt-6.3-astra", "reasoning_effort": "none"}):
                        response = await client.post(url, headers=CONTROL, json={"role": "subagent", **entry})
                        self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(saved, [])
                    response = await client.post(url, headers=CONTROL,
                                                 json={"role": "subagent", "provider_id": "agent", "model": "gpt-6.3-astra", "reasoning_effort": "high"})
                    self.assertEqual(response.status_code, 200, response.text)
                    options = response.json()["role_model_options"]
                    self.assertEqual([item["model"] for item in options["models"]], list(MODEL_EFFORTS))
                    self.assertEqual(options["models"][0]["reasoning_efforts"], ["low", "medium", "high", "xhigh", "max"])
                    await client.post(url, headers=CONTROL, json={"role": "compaction", "reasoning_effort": "low"})
                    # The old binding-only API preserves the new optional settings.
                    await client.post(url, headers=CONTROL, json={"role": "subagent", "provider_id": None})
                    self.assertEqual(router.role_model_settings()["subagent"], {"model": "gpt-6.3-astra", "reasoning_effort": "high"})
                    await client.post(url, headers=CONTROL, json={"role": "subagent", "reasoning_effort": None})
                    self.assertEqual(router.role_model_settings()["subagent"], {"model": "gpt-6.3-astra"})
                    response = await client.post(url, headers=CONTROL,
                                                 json={"role": "subagent", "provider_id": None, "model": None, "reasoning_effort": None})
                    self.assertEqual(response.json()["role_model_settings"], {"compaction": {"reasoning_effort": "low"}})
                    self.assertEqual(router.current_provider().provider_id, "main")
                    self.assertEqual(len(saved), 5)

    async def test_failed_atomic_persistence_keeps_all_previous_settings(self):
        def fail(*_):
            raise OSError("private path")

        router = ProviderRouter(providers(), provider_roles=ROLES,
                                role_model_settings={"subagent": {"reasoning_effort": "high"}},
                                on_role_settings_changed=fail)
        app = create_proxy_app(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            response = await client.post("/control/api/providers/roles", headers=CONTROL,
                                         json={"role": "subagent", "provider_id": "compact", "model": "gpt-6.3-astra", "reasoning_effort": "max"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private path", response.text)
        self.assertEqual(router.provider_roles(), ROLES)
        self.assertEqual(router.role_model_settings(), {"subagent": {"reasoning_effort": "high"}})


class RoleModelForwardingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = UsageStore(Path(self.temp.name) / "usage.sqlite3")
        self.router = ProviderRouter(providers())
        self.calls = []
        self.on_attempt = None

    def client(self, failover=False, **kwargs):
        async def upstream(request):
            body = json.loads(request.content)
            self.calls.append((request.url.host.split(".")[0], request.url.path, body))
            if self.on_attempt:
                result = await self.on_attempt(len(self.calls))
                if result is not None:
                    return result
            return httpx.Response(200, json={"model": body.get("model"), "output": []})

        transport = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        self.addAsyncCleanup(transport.aclose)
        app = create_proxy_app(self.router, client=transport, usage_store=self.store,
                               retry_policy=RetryPolicy(failover_enabled=failover, failover_attempts_per_provider=1,
                                                        max_attempts=3, delay_seconds=0), **kwargs)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_model_and_effort_work_without_role_provider_and_are_isolated(self):
        self.router.set_provider_role("subagent", model="gpt-6.3-astra", reasoning_effort="max")
        self.router.set_provider_role("compaction", reasoning_effort="low")
        client = self.client()
        for path, meta, model, effort in (
            ("responses", {"thread_source": "subagent"}, "gpt-6.3-astra", "max"),
            ("responses/compact", {"thread_source": "subagent"}, "client-model", "low"),
            ("responses", {"thread_source": "subagent", "request_kind": "compaction"}, "client-model", "low"),
            ("responses", {"thread_source": "user"}, "client-model", "high"),
            ("responses", {"thread_source": "guardian"}, "client-model", "high"),
            ("chat/completions", {"thread_source": "subagent"}, "client-model", "high"),
        ):
            response = await client.post("/v1/" + path, headers=headers(**meta),
                                         json={"model": "client-model", "reasoning": {"effort": "high"}})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(self.calls[-1], ("main", "/v1/" + path, {"model": model, "reasoning": {"effort": effort}}))
        self.router.set_provider_role("compaction", reasoning_effort=None)
        await client.post("/v1/responses/compact", headers=headers(thread_source="subagent"), json={"model": "client-model"})
        self.assertEqual(self.calls[-1][2], {"model": "client-model"})

    async def test_explicit_model_beats_exact_and_default_mappings_including_compact(self):
        self.router.replace_providers([
            replace(provider, model_mappings={"6.1sol": "6.3a", "*": "default-agent"})
            if provider.provider_id == "agent" else provider for provider in providers()
        ])
        for role, path in (("subagent", "responses"), ("compaction", "responses/compact")):
            self.router.set_provider_role(role, "agent", model="gpt-6.3-astra")
            client = self.client()
            await client.post("/v1/" + path, headers=headers(thread_source="subagent"), json={"model": "6.1sol"})
            self.assertEqual(self.calls[-1][2], {"model": "gpt-6.3-astra"})
            await client.post("/v1/" + path, headers=headers(thread_source="subagent"), json={"model": "unmatched"})
            self.assertEqual(self.calls[-1][2], {"model": "gpt-6.3-astra"})
            self.router.set_provider_role(role, model=None, reasoning_effort="low")
            await client.post("/v1/" + path, headers=headers(thread_source="subagent"), json={"model": "6.1sol"})
            self.assertEqual(self.calls[-1][2], {"model": "6.3a", "reasoning": {"effort": "low"}})

    async def test_client_updates_overridden_and_original_metadata_survives_history_reopen(self):
        self.router.set_provider_role("subagent", model="gpt-6.3-astra", reasoning_effort="low")
        client = self.client()
        body = {"model": "client-model", "reasoning": {"effort": "high", "summary": "auto",
                "experimental": {"persistent": {"deadline": "24h"}}},
                "input": [{"type": "configuration_update", "reasoning": {"effort": "disabled"}}]}
        await client.post("/v1/responses", headers=headers(thread_source="subagent"), json=body)
        sent = self.calls[-1][2]
        self.assertEqual(sent["reasoning"], {"effort": "low", "summary": "auto"})
        self.assertEqual(sent["input"][0]["reasoning"]["effort"], "low")
        history = UsageStore(self.store.path).request_history(window="24h", now=time.time())["items"][0]
        self.assertEqual(history["model"], "client-model")
        self.assertEqual(history["upstream_model"], "gpt-6.3-astra")
        self.assertEqual(history["reasoning_effort"], "high")
        self.assertEqual(history["reasoning_effort_update"], "disabled")
        self.assertEqual(history["reasoning_effort_override"], "low")
        public = (await client.get("/control/api/requests")).json()
        self.assertIn("角色指定：low", public["items"][0]["reasoning_tooltip"])

    async def test_retry_and_failover_keep_request_snapshot_despite_setting_changes(self):
        for failover in (False, True):
            self.calls.clear()
            self.router.set_backup_provider_ids(["other"])
            self.router.set_provider_role("subagent", "agent", model="gpt-6.3-astra", reasoning_effort="max")

            async def attempt(number):
                if number == 1:
                    self.router.set_provider_role("subagent", model="gpt-6-luna", reasoning_effort="low")
                    return httpx.Response(503, json={"error": {"message": "busy"}})

            self.on_attempt = attempt
            client = self.client(failover=failover)
            response = await client.post("/v1/responses", headers=headers(thread_source="subagent"), json={"model": "6.1sol"})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual([call[0] for call in self.calls], ["agent", "other" if failover else "agent"])
            self.assertTrue(all(call[2] == {"model": "gpt-6.3-astra", "reasoning": {"effort": "max"}} for call in self.calls))

    async def test_active_requests_show_override_and_concurrent_roles_do_not_leak(self):
        self.router.set_provider_role("subagent", model="gpt-6.3-astra", reasoning_effort="high")
        self.router.set_provider_role("compaction", model="gpt-6-luna", reasoning_effort="low")
        entered, release = asyncio.Event(), asyncio.Event()

        async def attempt(number):
            if number == 1:
                entered.set()
                await release.wait()

        self.on_attempt = attempt
        client = self.client()
        pending = asyncio.create_task(client.post("/v1/responses", headers=headers(thread_source="subagent"),
                                                  json={"model": "client-model", "reasoning": {"effort": "max"}}))
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            active = (await client.get("/control/api/requests")).json()["active"][0]
            self.assertEqual(active["reasoning_effort_override"], "high")
            self.assertEqual(active["reasoning_effort"], "max")
            self.assertIn("角色指定：high", active["reasoning_tooltip"])
            await client.post("/v1/responses/compact", json={"model": "client-model"})
            await client.post("/v1/responses", json={"model": "client-model"})
            self.assertEqual(self.calls[-2][2], {"model": "gpt-6-luna", "reasoning": {"effort": "low"}})
            self.assertEqual(self.calls[-1][2], {"model": "client-model"})
        finally:
            release.set()
            await pending
