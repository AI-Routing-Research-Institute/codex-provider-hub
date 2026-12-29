import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from local_proxy.codex_sessions import CodexSessionNameIndex
from local_proxy.codex_profile import build_codex_profile
from local_proxy.core import ProviderRouter, ProxyProvider, RetryPolicy, UsageStore, create_proxy_app
from local_proxy.server import ProxyProfile, create_unified_proxy_app
from local_proxy.shared_settings import load_protocol_settings, save_protocol_settings


CONTROL = {"X-Local-Proxy-Control": "1"}
ROLES = {"subagent": "agent", "compaction": "compact"}


def provider(name, model=None):
    return ProxyProvider(
        provider_id=name, name=name, base_url=f"https://{name}.example.test/v1",
        is_cc_switch_current=name == "main", api_key=f"fixture-{name}" if name != "missing" else None,
        model_mappings={"6.1sol": model} if model else {},
    )


def providers():
    return (provider("main"), provider("agent", "6.3a"), provider("compact", "summary"),
            provider("other", "other-model"), provider("missing"))


def headers(**metadata):
    return {"x-codex-turn-metadata": json.dumps(metadata)}


class RoleControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_draining_counts_follow_role_changes_and_restore_session_or_source(self):
        router = ProviderRouter(providers(), provider_roles=ROLES,
                                session_provider_overrides={"child": "other"},
                                source_provider_overrides={"cli": "compact"})
        child = router.begin_request(thread_id="child", role="subagent")
        compact = router.begin_request(source_id="cli", role="compaction")
        router.set_request_session_context(compact, {"source_id": "cli"})
        app = create_proxy_app(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            async def draining():
                status = (await client.get("/control/api/status")).json()
                return {p["provider_id"]: p["draining_requests"] for p in status["providers"]
                        if p["draining_requests"]}

            self.assertEqual(await draining(), {})
            router.select("other")
            self.assertEqual(await draining(), {})
            router.set_provider_role("subagent", "compact")
            self.assertEqual(await draining(), {"agent": 1})
            router.set_provider_role("compaction", None)
            self.assertEqual(await draining(), {"agent": 1})
            router.set_provider_role("subagent", None)
            router.set_session_provider_override("child", "agent")
            self.assertEqual(await draining(), {})
            router.finish_request(child, status_code=200)
            router.finish_request(compact, status_code=200)

    async def test_validate_save_reassign_and_clear_across_both_servers(self):
        for unified in (False, True):
            with self.subTest(unified=unified):
                saved = []
                router = ProviderRouter(providers(), backup_provider_ids=["other"],
                                        on_provider_roles_changed=saved.append)
                upstream = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200)))
                self.addAsyncCleanup(upstream.aclose)

                def selectable(item):
                    return item.provider_id != "other"

                if unified:
                    codex = ProxyProfile("codex", "codex-local-proxy", router, upstream,
                                         owns_client=False, provider_selectable=selectable)
                    claude = ProxyProfile("claude", "claude-local-proxy", ProviderRouter(providers()),
                                          upstream, owns_client=False)
                    app = create_unified_proxy_app(codex, claude)
                    prefix = "/control/codex"
                else:
                    app = create_proxy_app(router, client=upstream, provider_selectable=selectable)
                    prefix = "/control"
                url = prefix + "/api/providers/roles"
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url="http://testserver") as client:
                    binding = {"role": "subagent", "provider_id": "agent"}
                    if unified:
                        result = await client.post("/control/claude/api/providers/roles",
                                                   json=binding, headers=CONTROL)
                        self.assertIn(result.status_code, (404, 405))
                        self.assertNotIn("provider_roles", (await client.get("/control/claude/api/status")).json())
                    self.assertEqual((await client.post(url, json=binding)).status_code, 403)
                    for invalid in ([], {}, {"role": "subagent"}, {**binding, "role": "main"},
                                    {**binding, "role": []}, {**binding, "provider_id": "missing"},
                                    {**binding, "provider_id": "other"}, {**binding, "provider_id": "absent"},
                                    {**binding, "provider_id": 4}):
                        result = await client.post(url, json=invalid, headers=CONTROL)
                        self.assertEqual(result.status_code, 422, invalid)
                    self.assertEqual(saved, [])
                    for role, target, expected in (
                        ("subagent", "agent", {"subagent": "agent"}),
                        ("compaction", "compact", ROLES),
                        ("compaction", "agent", {"subagent": "agent", "compaction": "agent"}),
                        ("subagent", None, {"compaction": "agent"}),
                    ):
                        result = await client.post(url, json={"role": role, "provider_id": target}, headers=CONTROL)
                        self.assertEqual(result.status_code, 200, result.text)
                        self.assertNotIn("fixture-", result.text)
                        self.assertEqual(result.json()["provider_roles"], expected)
                        self.assertEqual(saved[-1], expected)
                        self.assertEqual(router.current_provider().provider_id, "main")
                        self.assertEqual(router.backup_provider_ids(), ("other",))
                    router.replace_providers([provider("main")])
                    self.assertEqual(saved[-1], {})
                    self.assertEqual(router.provider_roles(), {})

    async def test_persistence_failure_keeps_the_previous_role(self):
        def fail(_):
            raise OSError("private file path")

        router = ProviderRouter(providers(), provider_roles=ROLES, on_provider_roles_changed=fail)
        app = create_proxy_app(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            result = await client.post("/control/api/providers/roles", headers=CONTROL,
                                       json={"role": "subagent", "provider_id": None})
        self.assertEqual(result.status_code, 503)
        self.assertNotIn("private file path", result.text)
        self.assertEqual(router.provider_roles(), ROLES)

    def test_settings_round_trip_and_invalid_roles(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            self.assertEqual(load_protocol_settings(path)["provider_roles"], {})
            save_protocol_settings({"provider_roles": {**ROLES, "extra": "other"}}, path)
            self.assertEqual(load_protocol_settings(path)["provider_roles"], ROLES)
            path.write_text(json.dumps({"provider_roles": {"subagent": "  ", "compaction": 4}}))
            self.assertEqual(load_protocol_settings(path)["provider_roles"], {})

    def test_codex_profile_restores_roles_and_cleans_removed_providers(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch("local_proxy.codex_profile.load_local_proxy_providers", return_value=providers()),
            patch("local_proxy.codex_profile.httpx.AsyncClient"),
            patch("local_proxy.codex_profile.CurlClient"),
        ):
            root = Path(temp)

            def build():
                return build_codex_profile(database=root / "cc-switch.db", port=18000, data_root=root)

            profile = build()
            for role, provider_id in ROLES.items():
                profile.router.set_provider_role(role, provider_id)
            profile.on_provider_selected("other")
            restored = build()
            self.assertEqual(restored.router.current_provider().provider_id, "other")
            self.assertEqual(restored.router.provider_roles(), ROLES)
            restored.router.replace_providers([provider("main"), provider("compact")])
            self.assertEqual(build().router.provider_roles(), {"compaction": "compact"})


class RoleForwardingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.index = CodexSessionNameIndex(self.root / "session_index.jsonl")
        self.store = UsageStore(self.root / "usage.sqlite3", session_attribution_resolver=self.index.attribute)
        self.router = ProviderRouter(providers(), provider_roles=ROLES)
        self.calls = []
        self.failures = 0

    def client(self, failover=False):
        async def upstream(request):
            host = request.url.host.split(".")[0]
            body = json.loads(request.content)
            self.assertEqual(request.headers["authorization"], "Bearer fixture-" + host)
            self.calls.append((host, body["model"], request.url.path))
            if self.failures:
                self.failures -= 1
                return httpx.Response(503, json={"error": {"message": "busy"}})
            return httpx.Response(200, json={"provider": host, "model": body["model"]})

        transport = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        self.addAsyncCleanup(transport.aclose)
        policy = RetryPolicy(failover_enabled=failover, failover_attempts_per_provider=1,
                             max_attempts=3, delay_seconds=0)
        app = create_proxy_app(self.router, client=transport, usage_store=self.store, retry_policy=policy)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_concurrent_global_roles_do_not_switch_main_or_leak_to_other_paths(self):
        client = self.client()
        child = headers(thread_id="child", thread_source="subagent")
        results = await asyncio.gather(*(
            client.post(url, headers=metadata, json={"model": "6.1sol"})
            for url, metadata in (
                ("/v1/responses", headers(thread_id="root", thread_source="user")),
                ("/v1/responses", child),
                ("/v1/responses/compact", headers(thread_id="other", thread_source="subagent")),
            )
        ))
        self.assertEqual([r.json()["provider"] for r in results], ["main", "agent", "compact"])
        self.assertCountEqual(self.calls, [("main", "6.1sol", "/v1/responses"),
                                           ("agent", "6.3a", "/v1/responses"),
                                           ("compact", "summary", "/v1/responses/compact")])
        self.router.select("other")
        for path, meta, expected in (
            ("/v1/responses", child, "agent"),
            ("/v1/responses/compact", {}, "compact"),
            ("/v1/responses", headers(thread_source="guardian"), "other"),
            ("/v1/responses", headers(forked_from_thread_id="root"), "other"),
            ("/v1/responses", {"x-codex-turn-metadata": "broken"}, "other"),
            ("/v1/chat/completions", child, "other"),
        ):
            result = await client.post(path, headers=meta, json={"model": "6.1sol"})
            self.assertEqual(result.json()["provider"], expected)
        self.assertEqual(self.router.current_provider().provider_id, "other")
        self.assertEqual(self.router.status().active_request_details, ())

    async def test_compaction_beats_subagent_and_unassigned_compaction_uses_main(self):
        client = self.client()
        for expected in ("compact", "main"):
            for path, metadata, body in (
                ("responses/compact", {}, {}),
                ("responses", {"request_kind": "compaction"}, {}),
                ("responses", {}, {"request_kind": "compaction"}),
                ("responses", {}, {"client_metadata": {"request_kind": "compaction"}}),
                ("responses", {}, {"client_metadata": headers(request_kind="compaction")}),
            ):
                result = await client.post("/v1/" + path, json={"model": "6.1sol", **body},
                                           headers=headers(thread_source="subagent", **metadata))
                self.assertEqual(result.json()["provider"], expected)
            self.router.set_provider_role("compaction", None)

    async def test_codex_wire_markers_work_without_a_local_session_index(self):
        client = self.client()
        for metadata, body, expected in (
            ({"X-OpenAI-Subagent": "collab_spawn"}, {}, "agent"),
            (headers(subagent_kind="thread_spawn"), {}, "agent"),
            ({"x-openai-subagent": "compact"}, {}, "compact"),
            ({"x-openai-subagent": "guardian", **headers(thread_source="subagent")}, {}, "main"),
            ({"x-openai-subagent": "memory_consolidation"}, {}, "main"),
            ({}, {"client_metadata": {"x-openai-subagent": "collab_spawn"}}, "agent"),
            ({}, {"client_metadata": headers(thread_id="external", subagent_kind="thread_spawn")}, "agent"),
            (headers(thread_id="a"), {"client_metadata": headers(thread_id="b", thread_source="subagent")}, "main"),
            ({"x-openai-subagent": "collab_spawn"}, {"client_metadata": {"x-openai-subagent": "compact"}}, "compact"),
        ):
            with self.subTest(metadata=metadata, body=body):
                result = await client.post("/v1/responses", headers=metadata, json={"model": "6.1sol", **body})
                self.assertEqual(result.json()["provider"], expected)

    async def test_explicit_role_precedes_session_binding_and_clearing_restores_it(self):
        self.router.set_session_provider_override("child", "other")
        client = self.client()
        for expected in ("agent", "other"):
            result = await client.post("/v1/responses", headers=headers(thread_id="child", thread_source="subagent"),
                                       json={"model": "6.1sol"})
            self.assertEqual(result.json()["provider"], expected)
            self.router.set_provider_role("subagent", None)
        self.assertEqual(self.router.session_provider_override("child"), "other")

    async def test_native_first_request_uses_spawn_edges_but_excludes_guardian(self):
        db = sqlite3.connect(self.root / "state_5.sqlite")
        try:
            db.execute("CREATE TABLE threads(id TEXT PRIMARY KEY, source TEXT)")
            db.execute("INSERT INTO threads VALUES (?, ?)", ("guardian", json.dumps({"subagent": {"other": "guardian"}})))
            db.execute("CREATE TABLE thread_spawn_edges(parent_thread_id TEXT, child_thread_id TEXT)")
            db.executemany("INSERT INTO thread_spawn_edges VALUES (?, ?)", [("root", "child"),
                           ("child", "nested"), ("root", "guardian")])
            db.commit()
        finally:
            db.close()
        client = self.client()
        for thread, expected in (("nested", "agent"), ("guardian", "main"), ("child", "agent")):
            result = await client.post("/v1/responses", headers=headers(thread_id=thread), json={"model": "6.1sol"})
            self.assertEqual(result.json()["provider"], expected)

    async def test_retry_and_failover_remap_from_the_original_model(self):
        self.router.set_backup_provider_ids(["other"])
        for failover, expected in ((False, ("agent", "6.3a")), (True, ("other", "other-model"))):
            client = self.client(failover=failover)
            self.failures = 1
            result = await client.post("/v1/responses", headers=headers(thread_source="subagent"),
                                       json={"model": "6.1sol"})
            self.assertEqual(result.status_code, 200)
            self.assertEqual([x[:2] for x in self.calls[-2:]], [("agent", "6.3a"), expected])
            self.assertEqual(self.router.current_provider().provider_id, "main")

    async def test_oversize_body_is_rejected_before_any_forwarding(self):
        client = self.client()
        with patch("local_proxy.core.MAX_REQUEST_BODY_BYTES", 3):
            result = await client.post("/v1/responses", json={"model": "6.1sol"})
        self.assertEqual(result.status_code, 413)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.router.status().active_request_details, ())
