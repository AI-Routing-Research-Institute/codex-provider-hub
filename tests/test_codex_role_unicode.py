import gzip
import json
import unittest

import httpx

from local_proxy.codex_role_settings import RoleModelSettings, apply_role_model_settings
from local_proxy.core import ProviderRouter, create_proxy_app
from tests.test_codex_provider_roles import headers, providers


class RoleUnicodeTests(unittest.TestCase):
    def test_partial_overrides_preserve_escaped_keys_and_nested_strings(self):
        body = {
            "model": "client-model",
            "reasoning": {"effort": "high"},
            "input": [{"role": "user", "content": "中文🌍\ud800尾\\\udfff"}],
            "metadata": {"\udc00": ["\ud800", r"\ud800"]},
        }
        raw = json.dumps(body, indent=2).encode()
        self.assertEqual(apply_role_model_settings(raw, RoleModelSettings()), raw)
        for settings, change in (
            (RoleModelSettings(model="gpt-6-luna"), {"model": "gpt-6-luna"}),
            (RoleModelSettings(reasoning_effort="low"), {"reasoning": {"effort": "low"}}),
        ):
            with self.subTest(settings=settings):
                sent = apply_role_model_settings(raw, settings)
                self.assertEqual(json.loads(sent.decode("utf-8")), {**body, **change})

    def test_valid_surrogate_pair_and_chinese_remain_utf8(self):
        raw = br'{"input":"\u4e2d\u6587\ud83c\udf0d"}'
        sent = apply_role_model_settings(raw, RoleModelSettings(model="gpt-6-luna"))
        self.assertIn("中文🌍".encode(), sent)
        self.assertEqual(json.loads(sent), {"model": "gpt-6-luna", "input": "中文🌍"})


class RoleUnicodeForwardingTests(unittest.IsolatedAsyncioTestCase):
    async def test_effort_only_and_unset_overrides_keep_provider_mapping_for_plain_and_gzip(self):
        received = []

        async def upstream(request):
            received.append((request.url.host, json.loads(request.content)))
            return httpx.Response(200, json={"output": []})

        router = ProviderRouter(providers(), provider_roles={"subagent": "agent", "compaction": "compact"})
        transport = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        self.addAsyncCleanup(transport.aclose)
        app = create_proxy_app(router, client=transport)
        proxy = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        body = {
            "model": "6.1sol",
            "reasoning": {"effort": "high", "summary": "auto"},
            "input": "\ud800中文🌍\udfff",
            "metadata": {"\udc00": ["\ud800", r"\ud800"]},
        }
        raw = json.dumps(body).encode()
        async with httpx.AsyncClient(transport=proxy, base_url="http://testserver") as client:
            for effort in (None, "low"):
                for role, path, host, mapped_model in (
                    ("subagent", "/v1/responses", "agent.example.test", "6.3a"),
                    ("compaction", "/v1/responses/compact", "compact.example.test", "summary"),
                ):
                    router.set_provider_role(role, reasoning_effort=effort)
                    for compressed in (False, True):
                        with self.subTest(role=role, effort=effort, compressed=compressed):
                            request_headers = {
                                "Content-Type": "application/json", **headers(thread_source="subagent"),
                            }
                            if compressed:
                                request_headers["Content-Encoding"] = "gzip"
                            count_before = len(received)
                            response = await client.post(
                                path, headers=request_headers, content=gzip.compress(raw) if compressed else raw,
                            )
                            self.assertEqual(response.status_code, 200, response.text)
                            self.assertEqual(len(received), count_before + 1)
                            self.assertEqual(received[-1], (host, {
                                **body, "model": mapped_model,
                                "reasoning": {"effort": effort or "high", "summary": "auto"},
                            }))

    async def test_both_roles_forward_escaped_input_alongside_overrides(self):
        received = []

        async def upstream(request):
            received.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"output": []})

        router = ProviderRouter(providers())
        router.set_provider_role("subagent", model="gpt-6-luna", reasoning_effort="low")
        router.set_provider_role("compaction", model="gpt-6.3-astra", reasoning_effort="max")
        transport = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        self.addAsyncCleanup(transport.aclose)
        app = create_proxy_app(router, client=transport)
        proxy = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=proxy, base_url="http://testserver") as client:
            for path, model, effort in (
                ("/v1/responses", "gpt-6-luna", "low"),
                ("/v1/responses/compact", "gpt-6.3-astra", "max"),
            ):
                with self.subTest(path=path):
                    body = {"model": "client-model", "reasoning": {"effort": "high"}, "input": "\ud800中文🌍\udfff"}
                    response = await client.post(
                        path, headers={"Content-Type": "application/json", **headers(thread_source="subagent")},
                        content=json.dumps(body).encode(),
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(received[-1], {**body, "model": model, "reasoning": {"effort": effort}})
