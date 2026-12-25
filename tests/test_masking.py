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
from fastapi.responses import JSONResponse, StreamingResponse

from local_proxy.core import ProviderRouter, ProxyProvider, RetryPolicy, UsageStore, create_proxy_app
from local_proxy.masking import MaskingService, SSERestorer, restore_response
from local_proxy.protocols.claude_messages import ClaudeMessagesProtocol
from local_proxy.server import ProxyProfile


KEY = "sk-testSensitiveValue1234567890"


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


def event(value):
    return b"data: " + encode(value) + b"\n\n"


def events(raw):
    return [json.loads(line[6:]) for line in raw.splitlines() if line.startswith(b"data: {")]


class MaskingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.service = MaskingService(Path(self.temp.name))
        self.service.configure(True)

    def prepare(self, value, **kwargs):
        return self.service.prepare(encode(value), path=kwargs.get("path", "responses"),
                                    service="codex", request_id=1, client="Codex Desktop", provider="示例供应商")

    def context(self, text=KEY):
        body, context = self.prepare({"input": text})
        return json.loads(body)["input"], context

    def test_preview_opt_in_eviction_expiry_and_restart(self):
        email = "person" + "@" + "example.test"
        token, ctx = self.context(email)
        self.assertIsNone(self.service.original("codex", ctx.record["id"], token))
        self.service.configure(retain_originals=True)
        self.addCleanup(self.service.configure, False)
        with mock.patch("local_proxy.masking.MAX_RECORDS", 1):
            first, previous = self.context(email)
            token, ctx = self.context(email)
        self.assertIsNone(self.service.original("codex", previous.record["id"], first))
        record_id = ctx.record["id"]
        restarted = MaskingService(Path(self.temp.name))
        self.assertTrue(restarted.retain_originals)
        self.assertIsNone(restarted.original("codex", record_id, token))
        self.assertNotIn(email, json.dumps(self.service.report("codex")))
        deadline = self.service._previews[("codex", record_id)][0]
        with mock.patch("local_proxy.masking.time.monotonic", return_value=deadline - 1):
            self.assertEqual(self.service.original("codex", record_id, token), email)
        self.assertAlmostEqual(deadline - time.monotonic(), 86400, delta=10)
        with mock.patch("local_proxy.masking.time.monotonic", return_value=deadline):
            self.assertIsNone(self.service.original("codex", record_id, token))
        with mock.patch("local_proxy.masking.PREVIEW_BYTES", 1):
            token, ctx = self.context(email)
            self.assertIsNone(self.service.original("codex", ctx.record["id"], token))

    def test_session_title_and_client_are_distinct_fields(self):
        self.service.prepare(encode({"input": "hello"}), path="responses", service="codex",
                             request_id=7, client="Codex Desktop", provider="test",
                             session_name="Codex服务可用检测")
        item = self.service.report("codex")["items"][0]
        self.assertEqual(item["client"], "Codex Desktop")
        self.assertEqual(item["session_name"], "Codex服务可用检测")

    def test_legacy_session_title_requires_unique_request_lifetime(self):
        database = Path(self.temp.name) / "usage.sqlite3"
        now = time.time()
        for run, start, end in [("first", -90, -50), ("next", -60, -10)]:
            store = UsageStore(database, run_id=run)
            store.record_request(request_id=7, started_at=now + start, finished_at=now + end,
                                 provider_id="test", session_name=run, thread_id=None,
                                 model="test", status_code=200, successful=True, outcome="success",
                                 retry_count=0)
        items = [{"id": str(offset), "request_id": "7", "at": now + offset}
                 for offset in (-80, -55, -20, 0)]
        self.assertEqual(store.historical_report_titles(items), {"-80": "first", "-20": "next"})

    def test_default_disabled_and_setting_survives_restart(self):
        self.service.configure(False)
        service = MaskingService(Path(self.temp.name))
        body = encode({"input": KEY})
        self.assertEqual(service.prepare(body, path="responses", service="codex", request_id=1, client="", provider=""), (body, None))
        self.service.configure(True)
        self.assertTrue(MaskingService(Path(self.temp.name)).enabled)
        with self.assertRaises(ValueError):
            self.service.configure(1)

    def test_repeat_values_stable_within_request_and_request_isolation(self):
        token, context = self.context(KEY + " " + KEY)
        a, b = token.split()
        self.assertEqual(a, b)
        self.assertEqual(context.record["counts"], {"key": 2})
        other, _ = self.context()
        self.assertNotEqual(a, other)
        self.assertEqual(context.restore_text(token), KEY + " " + KEY)

    def test_code_reference_and_repeated_credentials(self):
        expression = "const apiKey = settings.get('provider');"
        masked, context = self.context(expression + " " + KEY + " " + KEY)
        self.assertIn(expression, masked)
        self.assertEqual(context.counts["key"], 2)
        self.assertEqual(self.service.report("codex")["type_requests"]["key"], 1)

    def test_supported_rules_and_json_escaping(self):
        private = "-----BEGIN PRIVATE KEY-----\nABCDEF\n-----END PRIVATE KEY-----"
        text = f"{KEY}\nBearer opaque-token-123456789\npassword=secretPass\nuser@example.test\n13812345678\n{private}"
        token, context = self.context(text)
        self.assertNotIn(KEY, token)
        self.assertEqual(context.restore_text(token), text)
        self.assertEqual(set(context.counts), {"key", "token", "password", "email", "phone", "private_key"})

    def test_structural_metadata_images_and_encrypted_content_untouched(self):
        root = {"model": KEY, "metadata": {"secret": KEY}, "tools": [{"name": KEY}], "input": [
            {"id": KEY, "call_id": KEY, "type": "reasoning", "encrypted_content": KEY},
            {"role": "user", "content": [{"type": "input_text", "text": KEY}, {"type": "input_image", "image_url": KEY}]},
        ]}
        body, context = self.prepare(root)
        result = json.loads(body)
        self.assertEqual(result["model"], KEY)
        self.assertEqual(result["tools"], root["tools"])
        self.assertEqual(result["metadata"], root["metadata"])
        self.assertEqual(result["input"][0], root["input"][0])
        self.assertEqual(result["input"][1]["content"][1], root["input"][1]["content"][1])
        self.assertEqual(context.record["counts"], {"key": 1})

    def test_tool_arguments_arbitrary_objects_and_password_values(self):
        password = 'hello"world\\more\n测试'
        original = {"password": password, "email": "person@example.test"}
        body, context = self.prepare({"input": [{"type": "function_call", "name": "tool", "arguments": json.dumps(original)}]})
        arguments = json.loads(body)["input"][0]["arguments"]
        self.assertNotIn("person@example.test", arguments)
        restored = context.restore_tree({"arguments": arguments})
        self.assertEqual(json.loads(restored["arguments"]), original)
        body, _ = self.prepare({"messages": [{"role": "assistant", "content": [{"type": "tool_use", "input": original}]}]}, path="messages")
        self.assertNotIn(b"person@example.test", body)
        body, _ = self.prepare({"input": [{"type": "function_call_output", "output": {"result": KEY}}]})
        self.assertNotIn(KEY.encode(), body)

    def test_exception_fails_open_and_report_has_no_secret_or_exception_text(self):
        original = {"input": KEY}
        with mock.patch("local_proxy.masking._mask_tree", side_effect=RuntimeError(KEY)):
            body, context = self.prepare(original)
        self.assertEqual(body, encode(original))
        self.assertEqual(context.record["state"], "failed")
        self.assertEqual(context.originals, {})
        self.assertNotIn(KEY, json.dumps(self.service.report("codex")))

    def test_invalid_json_and_limit_fail_open(self):
        value = b'{"input": invalid'
        result, context = self.service.prepare(value, path="responses", service="codex", request_id=3, client="", provider="")
        self.assertEqual(result, value)
        self.assertEqual(context.record["state"], "failed")
        with mock.patch("local_proxy.masking.MAX_MATCHES", 1):
            body, context = self.prepare({"input": KEY + " " + KEY})
        self.assertEqual(body, encode({"input": KEY + " " + KEY}))
        self.assertEqual(context.record["state"], "failed")

    def test_large_and_unsupported_request_warn_and_pass_original(self):
        with mock.patch("local_proxy.masking.MAX_BODY", 2):
            body, context = self.prepare({"input": KEY})
        self.assertEqual(body, encode({"input": KEY}))
        self.assertEqual(context.record["state"], "warning")
        body, context = self.prepare({"input": KEY}, path="unknown")
        self.assertIn(KEY.encode(), body)
        self.assertEqual(context.record["state"], "warning")
        body, context = self.prepare({"messages": [{"content": KEY}]}, path="messages/count_tokens")
        self.assertIn(KEY.encode(), body)
        self.assertIn("按原文发送", context.record["warning"])

    def test_latest_issue_survives_paging_and_state_filter(self):
        self.service.failure(service="codex", request_id=1, provider="test")
        for _ in range(51):
            self.prepare({"input": "hello"})
        result = self.service.report("codex", state="clean")
        self.assertEqual(len(result["items"]), 50)
        self.assertEqual(result["latest_issue"]["state"], "failed")
        self.assertEqual(set(result["latest_issue"]), {"state", "at", "warning"})
        self.assertIsNone(self.service.report("claude")["latest_issue"])
        self.assertEqual(result["filtered_count"], 51)
        self.assertEqual(len(result["latest_issues"]), 1)
        self.assertEqual(set(result["latest_issues"][0]), {
            "id", "state", "at", "warning", "session_name", "request_id",
        })
        self.assertEqual(self.service.report("claude")["latest_issues"], [])

    def test_latest_issues_include_one_record_per_state_without_originals(self):
        self.service.failure(service="codex", request_id=1, provider="test")
        self.service.failure(service="codex", request_id=2, provider="test")
        _, context = self.prepare({"input": KEY})
        self.service.warning(context, "response warning")
        report = self.service.report("codex", state="warning", kind="key")
        self.assertEqual(report["filtered_count"], 1)
        self.assertEqual({row["state"] for row in report["latest_issues"]}, {"warning", "failed"})
        self.assertEqual(len(report["latest_issues"]), 2)
        self.assertNotIn(KEY, json.dumps(report))

    def test_report_cursor_disambiguates_identical_timestamps(self):
        with mock.patch("local_proxy.masking.time.time", return_value=time.time()):
            ids = {self.prepare({"input": KEY})[1].record["id"] for _ in range(57)}
            first = self.service.report("codex", state="masked", kind="key")
            second = self.service.report("codex", state="masked", kind="key",
                                         before=first["next_cursor"], before_id=first["next_cursor_id"])
        self.assertEqual(first["filtered_count"], 57)
        self.assertEqual(first["next_cursor_id"], first["items"][-1]["id"])
        self.assertEqual(len(first["items"]), 50)
        self.assertEqual(len(second["items"]), 7)
        self.assertEqual({item["id"] for item in first["items"] + second["items"]}, ids)
        self.assertIsNone(second["next_cursor_id"])

    def test_report_filters_by_masking_kind_and_combines_state(self):
        email = "person" + "@" + "example.test"
        self.prepare({"input": KEY + " " + email})
        self.prepare({"input": KEY})
        self.prepare({"input": email})

        self.assertEqual(len(self.service.report("codex", kind="key")["items"]), 2)
        self.assertEqual(len(self.service.report("codex", kind="email")["items"]), 2)
        self.assertEqual(len(self.service.report("codex", state="masked", kind="email")["items"]), 2)
        self.assertEqual(self.service.report("codex", kind="phone")["items"], [])
        with self.assertRaises(ValueError):
            self.service.report("codex", kind="counts.key') OR 1=1 --")

    def test_report_type_filter_applies_before_pagination(self):
        for index in range(55):
            self.prepare({"input": KEY + str(index)})
        for _ in range(5):
            self.prepare({"input": "plain text"})

        first = self.service.report("codex", kind="key")
        self.assertEqual(len(first["items"]), 50)
        self.assertIsNotNone(first["next_cursor"])
        second = self.service.report("codex", kind="key", before=first["next_cursor"])
        self.assertEqual(len(second["items"]), 5)
        self.assertEqual(first["filtered_count"], 55)
        self.assertEqual(second["filtered_count"], 55)
        self.assertIsNone(second["next_cursor"])

    def test_report_bounded_retention_protocols_and_no_secrets_on_disk(self):
        with mock.patch("local_proxy.masking.MAX_RECORDS", 3):
            for index in range(5):
                self.context(KEY + str(index))
        report = self.service.report("codex")
        self.assertEqual(report["summary"]["checked"], 3)
        self.assertEqual(self.service.report("claude")["items"], [])
        self.assertEqual(self.service.report("codex", state="failed")["items"], [])
        with closing(sqlite3.connect(self.service.database_path)) as db:
            for (data,) in db.execute("SELECT data FROM reports"):
                self.assertNotIn(KEY, data)
                self.assertIn("placeholder", data)
        for path in Path(self.temp.name).iterdir():
            self.assertNotIn(KEY.encode(), path.read_bytes())
        with mock.patch("local_proxy.masking.time.time", return_value=time.time() + 8 * 86400):
            self.context()
        self.assertEqual(self.service.report("codex")["summary"]["checked"], 1)

    def test_storage_failure_does_not_affect_transformed_body(self):
        with mock.patch.object(self.service, "_connect", side_effect=sqlite3.OperationalError("disk")):
            token, context = self.context()
        self.assertNotIn(KEY, token)
        self.assertTrue(self.service.storage_warning)

    def test_compaction_is_masked_and_no_matches_preserve_original_bytes(self):
        body, context = self.prepare({"input": KEY}, path="responses/compact")
        self.assertNotIn(KEY.encode(), body)
        body, context = self.prepare({"input": "普通内容", "model": "test"})
        self.assertEqual(body, encode({"input": "普通内容", "model": "test"}))
        self.assertEqual(context.record["state"], "clean")

    def test_responses_delta_all_split_points_and_network_bytes(self):
        token, context = self.context()
        for split in range(1, len(token)):
            restorer = SSERestorer(context)
            raw = event({"type": "response.output_text.delta", "item_id": "a", "content_index": 0, "delta": "你好 " + token[:split]}) + event({"type": "response.output_text.delta", "item_id": "a", "content_index": 0, "delta": token[split:] + " 好"})
            out = b"".join(restorer.feed(raw[i:i+3]) for i in range(0, len(raw), 3)) + restorer.feed(b"", final=True)
            text = "".join(item["delta"] for item in events(out))
            self.assertEqual(text, "你好 " + KEY + " 好")
            self.assertFalse(restorer.warned)

    def test_parallel_claude_text_and_json_arguments_do_not_mix(self):
        token, context = self.context('Bearer secret"value')
        # Use a password with quotes/backslashes to exercise JSON fragment escaping.
        _, context = self.prepare({"input": [{"arguments": json.dumps({"password": 'a"b\\c\nline'})}]})
        token = next(iter(context.originals))
        restorer = SSERestorer(context)
        raw = event({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": token[:8]}})
        raw += event({"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"password":"' + token[:13]}})
        raw += event({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": token[8:]}})
        raw += event({"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": token[13:] + '"}'}})
        out = events(restorer.feed(raw) + restorer.feed(b"", final=True))
        text = "".join(item["delta"].get("text", "") for item in out)
        arguments = "".join(item["delta"].get("partial_json", "") for item in out)
        self.assertEqual(text, 'a"b\\c\nline')
        self.assertEqual(json.loads(arguments), {"password": 'a"b\\c\nline'})

    def test_chat_delta_and_complete_response_restore(self):
        token, context = self.context()
        restorer = SSERestorer(context)
        out = restorer.feed(event({"choices": [{"index": 0, "delta": {"content": token[:9]}}]}) + event({"choices": [{"index": 0, "delta": {"content": token[9:]}}]}))
        self.assertEqual("".join(x["choices"][0]["delta"]["content"] for x in events(out)), KEY)
        self.assertEqual(context.restore_tree({"output": [{"text": token}]}), {"output": [{"text": KEY}]})

    def test_json_tool_arguments_restore_as_valid_nested_json(self):
        source = {"password": 'with"quote\\and\nline'}
        _, context = self.prepare({"input": [{"arguments": json.dumps(source)}]})
        token = next(iter(context.originals))
        response = JSONResponse({"arguments": json.dumps({"password": token})})
        restored = restore_response(response, context, self.service)
        self.assertEqual(json.loads(restored.body), {"arguments": json.dumps(source)})
        self.assertFalse(context.originals)

    def test_incomplete_placeholder_is_not_silently_dropped(self):
        token, context = self.context()
        restorer = SSERestorer(context)
        out = restorer.feed(event({"type": "response.output_text.delta", "item_id": "a", "delta": token[:12]}) + event({"type": "response.completed"}))
        self.assertIn(token[:12].encode(), out)
        self.assertTrue(restorer.warned)


class MaskingProxyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.service = MaskingService(Path(self.temp.name))
        self.service.configure(True)
        self.received = []
        self.fail_once = False

        async def upstream(request):
            self.received.append(request)
            if self.fail_once and len(self.received) == 1:
                return httpx.Response(500, json={"error": {"message": "temporary"}})
            body = json.loads(request.content)
            text = body.get("input") or body.get("messages", [{}])[0].get("content", "")
            if body.get("stream"):
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=event({"type": "response.output_text.delta", "item_id": "x", "delta": text[:15]}) + event({"type": "response.output_text.delta", "item_id": "x", "delta": text[15:]}) + event({"type": "response.completed", "response": {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}}))
            return httpx.Response(200, json={"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}], "content": [{"type": "text", "text": text}]})

        self.upstream = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        self.addAsyncCleanup(self.upstream.aclose)
        provider = ProxyProvider(provider_id="a", name="测试供应商", base_url="https://upstream.test/v1", is_cc_switch_current=True, api_key="real-provider-key")
        self.codex = ProxyProfile(service_id="codex", service_name="codex", router=ProviderRouter((provider,)), upstream_client=self.upstream, owns_client=False, masking_service=self.service, retry_policy=RetryPolicy(max_attempts=2, delay_seconds=0.001))
        self.claude = ProxyProfile(service_id="claude", service_name="claude", router=ProviderRouter((provider,)), upstream_client=self.upstream, owns_client=False, masking_service=self.service, protocol_adapter=ClaudeMessagesProtocol(), allowed_proxy_paths=frozenset({"messages", "messages/count_tokens"}))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_proxy_app(codex_profile=self.codex, claude_profile=self.claude)), base_url="http://testserver")
        self.addAsyncCleanup(self.client.aclose)

    async def test_json_end_to_end_and_provider_auth_not_replaced(self):
        response = await self.client.post("/v1/responses", json={"model": "test", "input": KEY})
        self.assertEqual(response.status_code, 200)
        self.assertIn(KEY, response.text)
        self.assertNotIn(KEY.encode(), self.received[0].content)
        self.assertEqual(self.received[0].headers["authorization"], "Bearer real-provider-key")
        self.assertNotIn("__MASK_", response.text)

    async def test_disabled_switch_bypasses_processing_and_retains_old_reports(self):
        self.service.configure(False)
        with mock.patch.object(self.service, "prepare", side_effect=AssertionError("must bypass")) as prepare:
            response = await self.client.post("/v1/responses", json={"model": "test", "input": KEY})
        self.assertEqual(response.status_code, 200)
        prepare.assert_not_called()
        self.assertIn(KEY.encode(), self.received[0].content)

    async def test_sse_restores_across_delta_events(self):
        response = await self.client.post("/v1/responses", json={"model": "test", "input": KEY, "stream": True})
        self.assertEqual(response.status_code, 200)
        out = events(response.content)
        self.assertEqual("".join(x.get("delta", "") for x in out), KEY)
        self.assertNotIn("__MASK_", response.text)

    async def test_retry_reuses_masked_body_and_only_one_report(self):
        self.fail_once = True
        response = await self.client.post("/v1/responses", json={"model": "test", "input": KEY})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.received), 2)
        self.assertEqual(self.received[0].content, self.received[1].content)
        self.assertEqual(self.service.report("codex")["summary"]["checked"], 1)

    async def test_failure_passes_original_and_produces_warning_report(self):
        with mock.patch("local_proxy.masking._mask_tree", side_effect=ValueError("bad")):
            response = await self.client.post("/v1/responses", json={"model": "test", "input": KEY})
        self.assertEqual(response.status_code, 200)
        self.assertIn(KEY.encode(), self.received[0].content)
        report = (await self.client.get("/control/codex/api/masking/report")).json()
        self.assertEqual(report["summary"]["failed"], 1)
        self.assertNotIn(KEY, json.dumps(report))

    async def test_report_endpoint_accepts_type_filter_and_rejects_unknown_kind(self):
        email = "report" + "@" + "example.test"
        await self.client.post("/v1/responses", json={"model": "test", "input": email})
        await self.client.post("/v1/responses", json={"model": "test", "input": KEY})
        by_email = await self.client.get("/control/codex/api/masking/report?kind=email")
        self.assertEqual(by_email.status_code, 200)
        self.assertEqual(len(by_email.json()["items"]), 1)
        self.assertEqual(by_email.json()["items"][0]["counts"], {"email": 1})
        invalid = await self.client.get("/control/codex/api/masking/report?kind=unknown")
        self.assertEqual(invalid.status_code, 422)

    async def test_outer_component_failure_also_passes_original(self):
        with mock.patch.object(self.service, "prepare", side_effect=RuntimeError(KEY)):
            response = await self.client.post("/v1/responses", json={"model": "test", "input": KEY})
        self.assertEqual(response.status_code, 200)
        self.assertIn(KEY.encode(), self.received[0].content)
        self.assertEqual(self.service.report("codex")["summary"]["failed"], 1)

    async def test_claude_body_masked_and_report_is_separate(self):
        response = await self.client.post("/v1/messages", json={"model": "test", "max_tokens": 20, "messages": [{"role": "user", "content": KEY}]})
        self.assertEqual(response.status_code, 200)
        self.assertIn(KEY, response.text)
        self.assertNotIn(KEY.encode(), self.received[0].content)
        self.assertEqual(self.service.report("claude")["summary"]["checked"], 1)
        self.assertEqual(self.service.report("codex")["summary"]["checked"], 0)

    async def test_local_preview_access_and_revocation(self):
        headers = {"X-Local-Proxy-Control": "1"}
        base = "/control/codex/api/masking"
        email = "preview" + "@" + "example.test"
        result = await self.client.put(base + "/settings", headers=headers, json={"retain_originals": True})
        self.assertTrue(result.json()["enabled"])
        self.addCleanup(self.service.configure, False)
        await self.client.post("/v1/responses", json={"model": "test", "input": email})
        report = await self.client.get(base + "/report")
        self.assertNotIn(email, report.text)
        item = report.json()["items"][0]
        self.assertTrue(item["originals_available"])
        path = base + "/original/" + item["id"] + "/" + item["findings"][0]["placeholder"]
        self.assertEqual((await self.client.post(path)).status_code, 403)
        self.assertEqual((await self.client.post(path.replace("/codex/", "/claude/"), headers=headers)).status_code, 404)
        app = create_proxy_app(codex_profile=self.codex, claude_profile=self.claude, allow_lan_access=True)
        transport = httpx.ASGITransport(app=app, client=("192.168.1.10", 1234))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as remote:
            self.assertEqual((await remote.post(path, headers=headers)).status_code, 403)
        response = await self.client.post(path, headers=headers)
        self.assertEqual(response.json(), {"value": email})
        self.assertEqual(response.headers["cache-control"], "no-store")
        await self.client.put(base + "/settings", headers=headers, json={"retain_originals": False})
        self.assertEqual((await self.client.post(path, headers=headers)).status_code, 404)

    async def test_control_settings_validation_and_shared_switch(self):
        headers = {"X-Local-Proxy-Control": "1"}
        for value in ({"enabled": "true"}, [], {"enabled": 1}):
            response = await self.client.put("/control/codex/api/masking/settings", headers=headers, json=value)
            self.assertEqual(response.status_code, 422)
        response = await self.client.put("/control/codex/api/masking/settings", json={"enabled": False})
        self.assertEqual(response.status_code, 403)
        response = await self.client.put("/control/codex/api/masking/settings", headers=headers, json={"enabled": False})
        self.assertEqual(response.status_code, 200)
        self.assertFalse((await self.client.get("/control/claude/api/masking/settings")).json()["enabled"])
        self.assertEqual((await self.client.get("/control/codex/api/masking/report?state=bad")).status_code, 422)
        for query in ("before=nan", "before_id=" + "a" * 32, "before=123&before_id=malformed"):
            self.assertEqual((await self.client.get("/control/codex/api/masking/report?" + query)).status_code, 422)


if __name__ == "__main__":
    unittest.main()
