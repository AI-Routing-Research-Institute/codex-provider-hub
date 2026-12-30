import gzip
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from local_proxy.core import ProviderRouter, RetryPolicy, UsageStore, create_proxy_app
from local_proxy.transports.curl import CurlClient
from tests.test_claude_transport import FakeSession
from tests.test_codex_provider_roles import headers, providers


class CompressedRoleRequestsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = UsageStore(Path(temp.name) / "usage.sqlite3")
        self.router = ProviderRouter(providers())
        self.calls = []

    def client(self, *, failover=False, retry=False, transport=None):
        async def upstream(request):
            self.calls.append(request)
            if retry and len(self.calls) == 1:
                self.router.set_provider_role("subagent", model="gpt-6-luna", reasoning_effort="low")
                return httpx.Response(503, json={"error": {"message": "busy"}})
            return httpx.Response(200, json={"output": []})

        transport = transport or httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        self.addAsyncCleanup(transport.aclose)
        app = create_proxy_app(
            self.router, client=transport, usage_store=self.store,
            retry_policy=RetryPolicy(failover_enabled=failover, failover_attempts_per_provider=1,
                                     max_attempts=3, delay_seconds=0),
        )
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client

    def history(self):
        return self.store.request_history(window="24h", now=time.time())["items"]

    async def test_body_only_subagent_preserves_client_metadata_and_records_actual_override(self):
        self.router.set_provider_role("subagent", "agent", model="gpt-6.3-astra", reasoning_effort="low")
        body = {"model": "6.1sol", "client_metadata": {"x-openai-subagent": "collab_spawn"},
                "reasoning": {"effort": "high", "summary": "auto"},
                "input": [{"type": "configuration_update", "reasoning": {"effort": "max"}}]}
        wire = gzip.compress(json.dumps(body).encode())
        response = await self.client().post("/v1/responses", content=wire,
                                            headers={"Content-Encoding": "GZip", "Content-Type": "application/json"})
        self.assertEqual(response.status_code, 200, response.text)
        sent, = self.calls
        self.assertEqual(sent.url.host, "agent.example.test")
        self.assertNotIn("content-encoding", sent.headers)
        self.assertEqual(sent.headers.get("content-length"), str(len(sent.content)))
        self.assertEqual(sent.headers.get("content-type"), "application/json")
        expected = dict(body, model="gpt-6.3-astra", reasoning={"effort": "low", "summary": "auto"},
                        input=[{"type": "configuration_update", "reasoning": {"effort": "low"}}])
        self.assertEqual(json.loads(sent.content), expected)
        item, = self.history()
        self.assertEqual(item["model"], "6.1sol")
        self.assertEqual(item["upstream_model"], "gpt-6.3-astra")
        self.assertEqual(item["reasoning_effort"], "high")
        self.assertEqual(item["reasoning_effort_update"], "max")
        self.assertEqual(item["reasoning_effort_override"], "low")
        traffic = self.store.request_timeline(item["timeline_key"], self.router)["current"]
        self.assertEqual(traffic["request_body_bytes"], len(wire))
        self.assertEqual(traffic["attempt_request_bytes"], len(sent.content))

    async def test_compaction_precedes_subagent_and_keeps_provider_mapping_when_only_effort_set(self):
        self.router.set_provider_role("subagent", "agent", model="gpt-6.3-astra")
        self.router.set_provider_role("compaction", "compact", reasoning_effort="medium")
        client = self.client()
        for path, extra in (("responses/compact", {}), ("responses", {"request_kind": "compaction"})):
            with self.subTest(path=path):
                wire = gzip.compress(json.dumps({"model": "6.1sol", **extra}).encode())
                result = await client.post("/v1/" + path, content=wire, headers={
                    **headers(thread_source="subagent"), "Content-Encoding": "gzip",
                })
                self.assertEqual(result.status_code, 200, result.text)
                sent = self.calls[-1]
                self.assertEqual(sent.url.host, "compact.example.test")
                self.assertNotIn("content-encoding", sent.headers)
                self.assertEqual(json.loads(sent.content), {"model": "summary", "reasoning": {"effort": "medium"}, **extra})

    async def test_curl_model_only_without_role_provider_inherits_effort(self):
        self.router.set_provider_role("compaction", model="gpt-6-luna")
        session = FakeSession()
        client = self.client(transport=CurlClient(session=session))
        wire = gzip.compress(b'{"model":"client","reasoning":{"effort":"high"}}')
        result = await client.post("/v1/responses/compact", content=wire, headers={"Content-Encoding": "gzip"})
        self.assertEqual(result.status_code, 200, result.text)
        call, = session.calls
        self.assertNotIn("content-encoding", httpx.Headers(call["headers"]))
        self.assertNotIn("content-length", httpx.Headers(call["headers"]))
        self.assertEqual(json.loads(call["data"]), {"model": "gpt-6-luna", "reasoning": {"effort": "high"}})

    async def test_retry_and_failover_reuse_original_settings_and_decoded_bytes(self):
        for failover in (False, True):
            with self.subTest(failover=failover):
                self.calls.clear()
                self.router.set_backup_provider_ids(["other"])
                self.router.set_provider_role("subagent", "agent", model="gpt-6.3-astra", reasoning_effort="max")
                client = self.client(retry=True, failover=failover)
                result = await client.post("/v1/responses", content=gzip.compress(b'{"model":"client"}'),
                                           headers={**headers(thread_source="subagent"), "Content-Encoding": "gzip"})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual([r.url.host.split(".")[0] for r in self.calls],
                                 ["agent", "other" if failover else "agent"])
                for sent in self.calls:
                    self.assertNotIn("content-encoding", sent.headers)
                    self.assertEqual(sent.headers.get("content-length"), str(len(sent.content)))
                    self.assertEqual(json.loads(sent.content), {"model": "gpt-6.3-astra", "reasoning": {"effort": "max"}})

    async def test_unrelated_requests_keep_original_wire_bytes_and_encoding(self):
        wire = gzip.compress(b'{"model":"client"}')
        client = self.client()
        for path, meta in (("responses", headers(thread_source="subagent")),
                           ("responses", {}), ("chat/completions", headers(thread_source="subagent")),
                           ("responses/compact", {})):
            with self.subTest(path=path, meta=meta):
                result = await client.post("/v1/" + path, content=wire, headers={**meta, "Content-Encoding": "gzip"})
                self.assertEqual(result.status_code, 200, result.text)
                sent = self.calls[-1]
                self.assertEqual(sent.content, wire)
                self.assertEqual(sent.headers.get("content-encoding"), "gzip")
                self.router.set_provider_role("subagent", reasoning_effort="low")

    async def test_rejected_body_never_forwards_or_records_an_override(self):
        self.router.set_provider_role("compaction", reasoning_effort="low")
        client = self.client()
        valid = gzip.compress(b'{"model":"client"}')
        for path, encoding, wire, status in (
            ("responses", "br", b"opaque", 415),
            ("responses/compact", "gzip, br", valid, 415),
            ("responses/compact", "gzip", valid[:-1], 400),
            ("responses", "gzip", b"bad", 400),
            ("responses", "gzip", valid + b"invalid trailer", 400),
            ("responses/compact", "gzip", gzip.compress(b"[]"), 400),
            ("responses/compact", "identity", b"bad json", 400),
        ):
            with self.subTest(path=path, encoding=encoding, wire=wire):
                result = await client.post("/v1/" + path, content=wire, headers={"Content-Encoding": encoding})
                self.assertEqual(result.status_code, status, result.text)
                self.assertTrue(result.json()["error"]["message"])
                self.assertEqual(self.router.status().active_request_details, ())
                item = self.history()[0]
                self.assertEqual(item["outcome"], "rejected")
                self.assertIsNone(item["reasoning_effort_override"])
        self.assertEqual(self.calls, [])

    async def test_size_limit_includes_all_gzip_members(self):
        self.router.set_provider_role("compaction", reasoning_effort="low")
        client = self.client()
        raw = b'{"model":"client"}' + b" " * 200
        with patch("local_proxy.core.MAX_REQUEST_BODY_BYTES", len(raw)):
            for extra, expected in ((b"", 200), (b" ", 413)):
                wire = gzip.compress(raw[:100]) + gzip.compress(raw[100:] + extra)
                self.assertLess(len(wire), len(raw))
                result = await client.post("/v1/responses/compact", content=wire, headers={"Content-Encoding": "gzip"})
                self.assertEqual(result.status_code, expected, result.text)
        self.assertEqual(len(self.calls), 1)
        self.assertIsNone(self.history()[0]["reasoning_effort_override"])
        self.assertEqual(self.router.status().active_request_details, ())

    async def test_compaction_configuration_changes_during_upload_follow_request_snapshot(self):
        self.router.set_provider_role("subagent", reasoning_effort="high")
        body = {"model": "client", "request_kind": "compaction", "reasoning": {"effort": "medium"}}
        wire = gzip.compress(json.dumps(body).encode())
        client = self.client()
        for adding in (True, False):
            with self.subTest(adding=adding):
                async def chunks():
                    yield wire[:10]
                    self.router.set_provider_role("compaction", reasoning_effort="low" if adding else None)
                    yield wire[10:]

                result = await client.post("/v1/responses", content=chunks(), headers={"Content-Encoding": "gzip"})
                self.assertEqual(result.status_code, 200, result.text)
                sent = self.calls[-1]
                if adding:
                    self.assertNotIn("content-encoding", sent.headers)
                    self.assertEqual(json.loads(sent.content), dict(body, reasoning={"effort": "low"}))
                else:
                    self.assertEqual(sent.headers.get("content-encoding"), "gzip")
                    self.assertEqual(sent.content, wire)
                self.assertEqual(self.history()[0]["reasoning_effort_override"], "low" if adding else None)
                self.assertEqual(self.router.status().active_request_details, ())

    async def test_compressed_request_composition_adds_up_to_original_wire_size(self):
        self.router.set_provider_role("subagent", reasoning_effort="low")
        body = {"model": "client", "instructions": "fixture" * 2000,
                "input": [{"role": "user", "content": "repeated text " * 2000}]}
        wire = gzip.compress(json.dumps(body).encode())
        result = await self.client().post("/v1/responses", content=wire, headers={
            **headers(thread_source="subagent"), "Content-Encoding": "gzip",
        })
        self.assertEqual(result.status_code, 200, result.text)
        traffic = self.store.request_timeline(self.history()[0]["timeline_key"], self.router)["current"]
        self.assertEqual(traffic["request_body_bytes"], len(wire))
        self.assertTrue(traffic["request_parts"]["parsed"])
        self.assertEqual(traffic["request_parts"]["user_messages"], 1)
        self.assertEqual(sum(traffic["request_parts"]["components"].values()), len(wire))
