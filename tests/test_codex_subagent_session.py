import copy
import gzip
import json
import tempfile
import time
import unittest
from pathlib import Path

import httpx

from local_proxy.codex_subagent_session import SubagentSession
from local_proxy.core import ProviderRouter, RetryPolicy, UsageStore, create_proxy_app
from local_proxy.session_attribution import MAX_METADATA_CHARS, METADATA_HEADER, session_key
from local_proxy.transports.curl import CurlClient
from tests.test_claude_transport import FakeSession
from tests.test_codex_provider_roles import providers


def request_headers(child="child", source="subagent"):
    return {
        "session-id": "root", "thread-id": child, "x-codex-parent-thread-id": "root",
        METADATA_HEADER: json.dumps({
            "session_id": "root", "thread_id": child, "thread_source": source,
            "parent_thread_id": "root", "root_thread_id": "root", "agent_path": "/root/review",
        }),
    }


def request_body(child="child"):
    return {
        "model": "client-model", "prompt_cache_key": "root",
        "client_metadata": {
            "session_id": "root", "thread_id": child, "x-codex-parent-thread-id": "root",
            METADATA_HEADER: request_headers(child)[METADATA_HEADER],
        },
        "metadata": {"session_id": "root"},
        "input": [{"role": "user", "content": "root / 中文🌍"}],
    }


class SubagentSessionTests(unittest.TestCase):
    def test_only_upstream_identity_fields_and_default_cache_change(self):
        incoming = request_headers()
        incoming = {key.upper(): value for key, value in incoming.items()}
        body = request_body()
        body["input"][0]["content"] += "\ud800\\udfff"
        original_headers, original_body = copy.deepcopy((incoming, body))
        payload = json.dumps(body, indent=2).encode()
        session = SubagentSession.from_request(incoming, body)
        sent_headers, sent_payload = session.apply(incoming, payload)
        sent = json.loads(sent_payload)
        self.assertEqual(httpx.Headers(sent_headers)["session-id"], "child")
        self.assertEqual(httpx.Headers(sent_headers)["thread-id"], "child")
        self.assertEqual(httpx.Headers(sent_headers)["x-codex-parent-thread-id"], "root")
        self.assertEqual(json.loads(httpx.Headers(sent_headers)[METADATA_HEADER]), {
            **json.loads(incoming[METADATA_HEADER.upper()]), "session_id": "child",
        })
        expected = copy.deepcopy(body)
        expected["prompt_cache_key"] = "child"
        expected["client_metadata"]["session_id"] = "child"
        expected["client_metadata"][METADATA_HEADER] = json.dumps({
            **json.loads(body["client_metadata"][METADATA_HEADER]), "session_id": "child",
        }, separators=(",", ":"))
        self.assertEqual(sent, expected)
        self.assertEqual(incoming, original_headers)
        self.assertEqual(body, original_body)

    def test_custom_omitted_and_nonstring_cache_keys_are_preserved(self):
        for key in ("custom-cache", "child", None, [], {"value": "root"}):
            with self.subTest(key=key):
                body = {"prompt_cache_key": key, "input": "root"}
                payload = json.dumps(body, indent=2).encode()
                session = SubagentSession.from_request(request_headers(), body)
                _, sent = session.apply(request_headers(), payload)
                self.assertEqual(sent, payload)
        body = {"input": "root"}
        session = SubagentSession.from_request(request_headers(), body)
        _, sent = session.apply(request_headers(), b'{ "input" : "root" }')
        self.assertEqual(sent, b'{ "input" : "root" }')

    def test_thread_identity_can_come_from_wire_or_body_without_guessing(self):
        for incoming, body in (
            ({"thread-id": "child", "session-id": "root"}, {}),
            ({METADATA_HEADER: request_headers()[METADATA_HEADER]}, {}),
            ({}, {"client_metadata": {"thread_id": "child", "session_id": "root"}}),
            ({}, {"client_metadata": {METADATA_HEADER: request_headers()[METADATA_HEADER]}}),
        ):
            with self.subTest(incoming=incoming, body=body):
                session = SubagentSession.from_request(incoming, body)
                self.assertEqual(session.thread_id, "child")
                outgoing, _ = session.apply(incoming, json.dumps(body).encode())
                self.assertEqual(outgoing["session-id"], "child")

    def test_missing_malformed_or_conflicting_identity_is_not_rewritten(self):
        for incoming, body in (
            ({"session-id": "root"}, {"prompt_cache_key": "root"}),
            (request_headers(), []),
            (request_headers(), {"client_metadata": []}),
            ({**request_headers(), "thread-id": "other"}, request_body()),
            (request_headers(), {"client_metadata": {"thread_id": "other"}}),
            (request_headers(), {"client_metadata": {METADATA_HEADER: '{"thread_id":"other"}'}}),
            ({**request_headers(), METADATA_HEADER: "broken"}, request_body()),
            ({**request_headers(), METADATA_HEADER: "[]"}, request_body()),
            ({**request_headers(), METADATA_HEADER: " " * (MAX_METADATA_CHARS + 1)}, request_body()),
            (request_headers(), {"client_metadata": {METADATA_HEADER: "broken"}}),
            ({"thread-id": "child\r\nother"}, {}),
            ({"thread-id": " child "}, {}),
            ({"thread-id": "中文"}, {}),
            ({"thread-id": "\ud800"}, {}),
            ({"thread-id": "x" * 257}, {}),
            ({"thread-id": "child", "session-id": []}, {}),
        ):
            with self.subTest(incoming=incoming, body=body):
                self.assertIsNone(SubagentSession.from_request(incoming, body))

    def test_large_body_metadata_and_unicode_survive_ascii_header_serialization(self):
        body = request_body()
        nested = json.loads(body["client_metadata"][METADATA_HEADER])
        nested["tool_namespaces_info"] = "工具" * MAX_METADATA_CHARS
        body["client_metadata"][METADATA_HEADER] = json.dumps(nested, ensure_ascii=False)
        incoming = request_headers()
        turn = json.loads(incoming[METADATA_HEADER])
        turn["label"] = "工具\ud800"
        incoming[METADATA_HEADER] = json.dumps(turn)
        session = SubagentSession.from_request(incoming, body)
        outgoing, sent = session.apply(incoming, json.dumps(body).encode())
        self.assertTrue(outgoing[METADATA_HEADER].isascii())
        self.assertEqual(json.loads(outgoing[METADATA_HEADER]), {**turn, "session_id": "child"})
        self.assertEqual(json.loads(json.loads(sent)["client_metadata"][METADATA_HEADER]), {
            **nested, "session_id": "child",
        })


class SubagentSessionForwardingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = UsageStore(Path(temp.name) / "usage.sqlite3")
        self.router = ProviderRouter(providers(), provider_roles={"subagent": "agent", "compaction": "compact"})
        self.calls = []
        self.failures = 0
        self.response_bytes = b'{"id":"response-root","output":[],"metadata":{"session_id":"root"}}'

    def client(self, *, failover=False, on_failure=None, transport=None):
        async def upstream(request):
            self.calls.append(request)
            if self.failures:
                self.failures -= 1
                if on_failure is not None:
                    on_failure()
                return httpx.Response(503, json={"error": {"message": "busy"}})
            return httpx.Response(200, content=self.response_bytes, headers={
                "content-type": "application/json", "session-id": "response-session", "thread-id": "response-thread",
            })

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

    def assert_identity(self, request, *, isolated, child="child"):
        expected = child if isolated else "root"
        self.assertEqual(request.headers["session-id"], expected)
        self.assertEqual(request.headers["thread-id"], child)
        turn = json.loads(request.headers[METADATA_HEADER])
        self.assertEqual(turn["session_id"], expected)
        self.assertEqual(turn["parent_thread_id"], "root")
        self.assertEqual(turn["root_thread_id"], "root")
        body = json.loads(request.content)
        self.assertEqual(body["prompt_cache_key"], expected)
        self.assertEqual(body["client_metadata"]["session_id"], expected)
        self.assertEqual(body["client_metadata"]["thread_id"], child)
        self.assertEqual(json.loads(body["client_metadata"][METADATA_HEADER])["session_id"], expected)
        self.assertEqual(body["metadata"], {"session_id": "root"})
        self.assertEqual(body["input"], request_body(child)["input"])

    async def test_explicit_provider_even_if_same_as_main_isolates_and_keeps_response_and_history(self):
        client = self.client()
        for provider_id in ("agent", "main"):
            with self.subTest(provider_id=provider_id):
                self.router.set_provider_role("subagent", provider_id)
                response = await client.post("/v1/responses", headers=request_headers(), json=request_body())
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.content, self.response_bytes)
                self.assertEqual(response.headers["session-id"], "response-session")
                self.assertEqual(response.headers["thread-id"], "response-thread")
                self.assert_identity(self.calls[-1], isolated=True)
                self.assertEqual(self.calls[-1].url.host, provider_id + ".example.test")
                item = self.store.request_history(window="24h", now=time.time())["items"][0]
                self.assertEqual(item["_thread_id"], "child")
                self.assertEqual(item["session_key"], session_key("child"))
                self.assertEqual(item["_session_context"]["parent_thread_id"], "root")
                self.assertEqual(item["_session_context"]["root_thread_id"], "root")
                page = (await client.get("/control/api/requests")).json()["items"]
                self.assertEqual(page[0]["session_kind"], "subagent")
                self.assertEqual(page[0]["parent_session_key"], session_key("root"))
                self.assertEqual(page[0]["root_session_key"], session_key("root"))

    async def test_following_main_keeps_identity_with_model_effort_or_session_route(self):
        client = self.client()
        for model, effort, session_provider in (
            (None, None, None), ("gpt-6-luna", None, None), (None, "low", None),
            ("gpt-6-luna", "high", "other"),
        ):
            with self.subTest(model=model, effort=effort, session_provider=session_provider):
                self.router.set_provider_role("subagent", None, model=model, reasoning_effort=effort)
                self.router.set_session_provider_override("child", session_provider)
                response = await client.post("/v1/responses", headers=request_headers(), json=request_body())
                self.assertEqual(response.status_code, 200, response.text)
                self.assert_identity(self.calls[-1], isolated=False)
                self.assertEqual(self.calls[-1].url.host, (session_provider or "main") + ".example.test")

    async def test_main_compaction_guardian_and_other_paths_keep_identity(self):
        client = self.client()
        for path, source, kind in (
            ("responses", "user", None), ("responses/compact", "subagent", None),
            ("responses", "subagent", "compaction"), ("responses", "guardian", None),
            ("chat/completions", "subagent", None), ("messages", "subagent", None),
        ):
            with self.subTest(path=path, source=source, kind=kind):
                incoming = request_headers(source=source)
                if kind:
                    incoming[METADATA_HEADER] = json.dumps({**json.loads(incoming[METADATA_HEADER]), "request_kind": kind})
                response = await client.post("/v1/" + path, headers=incoming, json=request_body())
                self.assertEqual(response.status_code, 200, response.text)
                self.assert_identity(self.calls[-1], isolated=False)

    async def test_stable_identity_across_requests_and_different_children(self):
        client = self.client()
        for child in ("child-a", "child-a", "child-b", "child-a"):
            response = await client.post("/v1/responses", headers=request_headers(child), json=request_body(child))
            self.assertEqual(response.status_code, 200, response.text)
            self.assert_identity(self.calls[-1], isolated=True, child=child)

    async def test_streaming_response_is_returned_without_rewriting_its_identity(self):
        chunks = [
            b'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"root"}\n\n',
            b'event: response.completed\ndata: {"type":"response.completed","response":{"id":"response-root","status":"completed","output":[]}}\n\n',
        ]

        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                for chunk in chunks:
                    yield chunk

        async def upstream(request):
            self.calls.append(request)
            return httpx.Response(200, stream=Stream(), headers={"content-type": "text/event-stream"})

        transport = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        response = await self.client(transport=transport).post(
            "/v1/responses", headers=request_headers(), json={**request_body(), "stream": True},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, b"".join(chunks))
        self.assert_identity(self.calls[-1], isolated=True)

    async def test_retry_and_failover_freeze_identity_after_settings_are_cleared(self):
        self.router.set_backup_provider_ids(["other"])
        for failover in (False, True):
            with self.subTest(failover=failover):
                self.router.set_provider_role("subagent", "agent")
                self.calls.clear()
                self.failures = 1
                client = self.client(failover=failover, on_failure=lambda: self.router.set_provider_role("subagent", None))
                response = await client.post("/v1/responses", headers=request_headers(), json=request_body())
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual([call.url.host.split(".")[0] for call in self.calls],
                                 ["agent", "other" if failover else "agent"])
                for call in self.calls:
                    self.assert_identity(call, isolated=True)

    async def test_gzip_and_curl_send_decoded_copy_with_consistent_identity(self):
        wire = gzip.compress(json.dumps(request_body()).encode())
        incoming = {**request_headers(), "Content-Encoding": "gzip", "Content-Type": "application/json"}
        response = await self.client().post("/v1/responses", headers=incoming, content=wire)
        self.assertEqual(response.status_code, 200, response.text)
        sent, = self.calls
        self.assert_identity(sent, isolated=True)
        self.assertNotIn("content-encoding", sent.headers)
        self.assertEqual(sent.headers["content-length"], str(len(sent.content)))
        session = FakeSession()
        response = await self.client(transport=CurlClient(session=session)).post("/v1/responses", headers=incoming, content=wire)
        self.assertEqual(response.status_code, 200, response.text)
        curl_call, = session.calls
        curl_request = httpx.Request("POST", curl_call["url"], headers=curl_call["headers"], content=curl_call["data"])
        self.assert_identity(curl_request, isolated=True)
        self.assertNotIn("content-encoding", httpx.Headers(curl_call["headers"]))
        self.assertNotIn("content-length", httpx.Headers(curl_call["headers"]))

    async def test_body_only_codex_markers_and_custom_cache_are_supported(self):
        body = request_body()
        body["client_metadata"]["x-openai-subagent"] = "collab_spawn"
        body["prompt_cache_key"] = "custom-cache"
        response = await self.client().post("/v1/responses", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        sent, = self.calls
        self.assertEqual(sent.headers["session-id"], "child")
        self.assertEqual(json.loads(sent.content)["client_metadata"]["session_id"], "child")
        self.assertEqual(json.loads(sent.content)["prompt_cache_key"], "custom-cache")

    async def test_conflicting_thread_identity_keeps_original_upstream_fields(self):
        incoming = request_headers()
        incoming["thread-id"] = "other"
        body = request_body()
        response = await self.client().post("/v1/responses", headers=incoming, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        sent, = self.calls
        self.assertEqual(sent.headers["session-id"], "root")
        self.assertEqual(sent.headers["thread-id"], "other")
        self.assertEqual(sent.headers[METADATA_HEADER], incoming[METADATA_HEADER])
        self.assertEqual(json.loads(sent.content), body)
