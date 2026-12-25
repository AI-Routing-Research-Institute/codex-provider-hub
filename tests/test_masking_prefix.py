"""Stable masking across Codex turns. All payloads and upstreams are fixtures."""
import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest import mock

import httpx

from local_proxy.core import (
    ProviderRouter, ProxyProvider, RetryPolicy, UsageStore, _usage_from_payload, create_proxy_app,
)
from local_proxy.masking import MaskingService, SSERestorer
from local_proxy.masking_memory import _local_key
from local_proxy.server import ProxyProfile


KEY = "sk-" + "fixture-example-123456"
EMAIL = "fixture" + "@" + "example.test"
THREAD = "thread-stable-check"


def encode(data):
    return json.dumps(data, ensure_ascii=False).encode()


class StableMaskingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = MaskingService(self.root)
        self.service.configure(True)

    def prepare(self, data, **overrides):
        opts = dict(path="responses", service="codex", client="fixture", provider="first",
                    request_id=1, thread_id=THREAD, source_id="example-source", route=("alpha", "beta"))
        opts.update(overrides)
        return self.service.prepare(data if isinstance(data, bytes) else encode(data), **opts)

    def test_append_restart_and_compaction_keep_labels_and_restore_current_turn_only(self):
        history = [{"role": "user", "content": KEY}, {"role": "assistant", "content": "No change"}]
        raw = {"instructions": "指令", "input": history, "prompt_cache_key": "client-key"}
        first, old = self.prepare(raw)
        token, = old.originals
        self.assertEqual(old.metrics()["reused"], 0)
        self.assertEqual(old.record["delta_bytes"], len(first) - len(encode(raw)))
        history.append({"role": "user", "content": EMAIL})
        second, new = self.prepare(raw, request_id=2, route=("beta", "alpha", "alpha"), provider="second")
        self.assertTrue(second.startswith(first.split(b'], "prompt_cache_key"')[0] + b', '))
        self.assertEqual(json.loads(first)["input"], json.loads(second)["input"][:-1])
        self.assertEqual(json.loads(second)["prompt_cache_key"], raw["prompt_cache_key"])
        self.assertEqual(new.restore_tree(json.loads(second)), raw)
        self.assertEqual((new.record["leading"], new.record["texts"]), (3, 4))
        self.service = MaskingService(self.root)
        third, restarted = self.prepare(raw)
        self.assertEqual(third, second)
        self.assertEqual(restarted.record["leading"], 4)
        reordered, compact = self.prepare({"input": [EMAIL, KEY]}, path="responses/compact")
        self.assertEqual(json.loads(reordered)["input"][1], token)
        self.assertEqual(compact.restore_text(token), KEY)
        _, other = self.prepare({"input": EMAIL})
        self.assertEqual(other.restore_text(token), token)

    def test_scopes_do_not_leak_across_sources_services_routes_or_installations(self):
        raw = {"input": KEY}
        first, _ = self.prepare(raw)
        for change in (dict(thread_id="other"), dict(source_id="other"), dict(service="other"),
                       dict(route=("alpha",)), dict(route=("delta",))):
            with self.subTest(change=change):
                other, ctx = self.prepare(raw, **change)
                self.assertNotEqual(first, other)
                self.assertEqual(ctx.record["reused"], 0)
        self.service = MaskingService(self.root / "different-installation")
        self.service.configure(True)
        self.assertNotEqual(first, self.prepare(raw)[0])

    def test_anonymous_isolation_and_client_cache_key_fallback(self):
        first, ctx = self.prepare({"input": KEY}, thread_id=None)
        self.assertFalse(ctx.record["stable"])
        self.assertNotEqual(first, self.prepare({"input": KEY}, thread_id=None)[0])
        self.assertFalse((self.root / "masking.key").exists())
        raw = {"input": KEY, "prompt_cache_key": "conversation"}
        a, _ = self.prepare(raw, thread_id=None)
        b, second = self.prepare(raw, thread_id=None)
        self.assertEqual(a, b)
        self.assertTrue(second.record["stable"])
        self.assertEqual(second.record["leading"], 1)

    def test_later_tool_discovery_masks_echo_without_rewriting_older_text(self):
        secret = "nonstandard-value-2468"
        for path, field in [("responses", "input"), ("chat/completions", "messages")]:
            with self.subTest(path=path):
                start = [{"role": "system", "content": "Already seen " + secret},
                         {"role": "user", "content": "read configuration"}]
                first, _ = self.prepare({field: start}, path=path)
                original = json.loads(first)[field]
                start.append({"role": "tool", "content": "DB_PASSWORD=" + secret})
                second, context = self.prepare({field: start}, path=path)
                self.assertEqual(json.loads(second)[field][:-1], original)
                token, = context.originals
                start.append({"role": "assistant", "content": "Here it is " + secret})
                result, ctx = self.prepare({field: start}, path=path)
                now = json.loads(result)[field]
                self.assertEqual(now[:-1], json.loads(second)[field])
                self.assertEqual(now[-1]["content"], "Here it is " + token)
                self.assertEqual(ctx.record["counts"], {"password": 2})
                self.assertEqual(ctx.restore_tree(json.loads(result)), {field: start})

    def test_tool_business_fields_and_protocol_fields_have_distinct_meanings(self):
        secret = 'example "quoted" \\path\n多行'
        arguments = {k: KEY for k in ("data", "type", "id", "metadata", "signature")}
        arguments["password"] = secret
        original = {"prompt_cache_key": KEY, "previous_response_id": KEY, "input": [
            {"type": "reasoning", "id": KEY, "encrypted_content": KEY,
             "summary": [{"type": "summary_text", "text": EMAIL}]},
            {"type": "function_call", "call_id": KEY, "arguments": json.dumps(arguments, indent=2)},
            {"type": "function_call_output", "call_id": KEY, "output": arguments},
            {"type": "message", "role": "user", "content": [
                {"type": "input_image", "image_url": KEY}, {"type": "input_text", "text": EMAIL}]},
        ]}
        body, ctx = self.prepare(original)
        value = json.loads(body)
        self.assertEqual(value["input"][0], original["input"][0])
        self.assertEqual(value["input"][1]["call_id"], KEY)
        self.assertEqual(value["input"][3]["content"][0]["image_url"], KEY)
        self.assertNotEqual(value["input"][3]["content"][1]["text"], EMAIL)
        self.assertEqual(value["previous_response_id"], KEY)
        self.assertEqual(value["prompt_cache_key"], KEY)
        self.assertNotIn(KEY, value["input"][1]["arguments"])
        self.assertNotIn(KEY, str(value["input"][2]["output"]))
        self.assertEqual(json.loads(ctx.restore_tree(value)["input"][1]["arguments"]), arguments)
        self.assertEqual(ctx.restore_tree(value)["input"][2]["output"], arguments)
        token = ctx.by_value[KEY]
        response = {"output": [{"type": "message", "id": token, "text": token, "signature": token}]}
        self.assertEqual(ctx.restore_tree(response)["output"][0],
                         {"type": "message", "id": token, "text": KEY, "signature": token})

    def test_tool_output_array_handles_arbitrary_json_and_skips_image_and_file_parts(self):
        parts = [{"type": "input_image", "image_url": KEY}, {"type": "input_file", "file_data": KEY},
                 {"type": "input_text", "text": EMAIL}, {"data": KEY, "id": EMAIL, "nested": [KEY]}]
        original = {"input": [{"type": "function_call_output", "call_id": "x", "output": parts}]}
        out, ctx = self.prepare(original)
        result = json.loads(out)
        output = result["input"][0]["output"]
        self.assertEqual(output[:2], parts[:2])
        self.assertNotIn(EMAIL, str(output[2:]))
        self.assertNotIn(KEY, str(output[2:]))
        self.assertEqual(ctx.restore_tree(result), original)

    def test_opt_in_known_values_keep_old_prefix_and_protect_new_route_and_compaction(self):
        self.service.configure(retain_originals=True)
        self.addCleanup(self.service.configure, False)
        value = "fixture-bare-value"
        start = {"instructions": "Already on this route " + value, "input": ["hi"]}
        first, _ = self.prepare(start)
        out, ctx = self.prepare({**start, "input": ["hi", "DB_PASSWORD=" + value]})
        self.assertEqual(json.loads(out)["instructions"], start["instructions"])
        token, = ctx.originals
        self.assertEqual(self.prepare(start)[0], first)
        other, other_ctx = self.prepare(start, route=("other",))
        self.assertNotIn(value.encode(), other)
        self.assertNotIn(token, other_ctx.originals)
        compact, _ = self.prepare({"input": "Summary " + value}, path="responses/compact")
        self.assertIn(token.encode(), compact)
        for opts in (dict(thread_id="elsewhere"), dict(source_id="elsewhere")):
            body, isolated = self.prepare({"input": value}, **opts)
            self.assertIn(value.encode(), body)
            self.assertFalse(isolated.originals)
        self.service.configure(retain_originals=False)
        self.assertIn(value.encode(), self.prepare({"input": "new " + value})[0])
        # Identical text already sent masked on this route remains so, even
        # after restart. No original preview is needed to replay positions.
        self.service = MaskingService(self.root)
        self.assertEqual(other, self.prepare(start, route=("other",))[0])
        self.assertIsNone(self.service.original("codex", ctx.record["id"], token))

    def test_single_field_bare_repeat_and_later_redaction_with_previews_disabled(self):
        value = "bare-fixture-echo"
        out, ctx = self.prepare({"input": "password=" + value + " then " + value})
        self.assertNotIn(value.encode(), out)
        self.assertEqual(ctx.record["counts"], {"password": 2})
        self.assertIn(value.encode(), self.prepare({"input": "plain " + value})[0])

    def test_memory_schema_or_save_failure_does_not_prevent_report_or_send_plaintext(self):
        with mock.patch.object(self.service.memory, "initialize", side_effect=sqlite3.OperationalError("disk")):
            result, ctx = self.prepare({"input": KEY})
        self.assertTrue(ctx.record["memory_warning"])
        self.assertNotIn(KEY.encode(), result)
        self.assertFalse(self.service.storage_warning)
        self.assertEqual(self.service.report("codex")["summary"]["masked"], 1)
        with mock.patch.object(self.service.memory, "save", side_effect=RuntimeError(KEY)):
            result, ctx = self.prepare({"input": EMAIL})
        self.assertNotIn(EMAIL.encode(), result)
        self.assertTrue(ctx.record["memory_warning"])
        report = self.service.report("codex")
        self.assertEqual(report["summary"]["masked"], 2)
        self.assertNotIn(KEY, json.dumps(report))

    def test_unmodified_json_bytes_preserved_even_inside_tool_arguments(self):
        arguments = '{ "label"  : "\\u4e2d", "value": "' + KEY + '" }'
        before = '{ "instructions":"\\u4e2d", "input": [ { "arguments" : ' + json.dumps(arguments) + ' } ] }\n'
        out, ctx = self.prepare(before.encode())
        self.assertEqual(out, before.replace(KEY, ctx.by_value[KEY]).encode())
        for encoding in ["utf-8-sig", "utf-16", "utf-32"]:
            with self.subTest(encoding=encoding):
                out, ctx = self.prepare(before.encode(encoding))
                self.assertEqual(json.loads(out), json.loads(before.replace(KEY, ctx.by_value[KEY])))
        with mock.patch("local_proxy.masking.json.decoder.scanstring", side_effect=ValueError):
            out, ctx = self.prepare({"input": KEY})
        self.assertNotIn(KEY.encode(), out)
        self.assertEqual(ctx.record["state"], "masked")

    def test_duplicate_keys_and_escaped_surrogates_do_not_unmask_other_fields(self):
        body = ('{"model":"first","model":"second","input":"\\ud800 ' + KEY + '"}').encode()
        result, ctx = self.prepare(body)
        self.assertNotIn(KEY.encode(), result)
        self.assertEqual(ctx.restore_tree(json.loads(result)), json.loads(body))

    def test_previews_remain_opt_in_and_scoped_to_report_even_for_stable_labels(self):
        self.service.configure(retain_originals=True)
        self.addCleanup(self.service.configure, False)
        _, ctx = self.prepare({"input": KEY})
        token, = ctx.originals
        self.assertEqual(self.service.original("codex", ctx.record["id"], token), KEY)
        self.service.configure(retain_originals=False)
        _, again = self.prepare({"input": KEY})
        self.assertEqual(again.originals[token], KEY)
        self.assertIsNone(self.service.original("codex", ctx.record["id"], token))
        self.assertIsNone(self.service.original("codex", again.record["id"], token))
        for file in self.root.iterdir():
            contents = file.read_bytes()
            for private in [KEY, THREAD, "example-source", "alpha", "beta"]:
                self.assertNotIn(private.encode(), contents)

    def test_concurrent_first_use_has_one_key_and_reproducible_labels(self):
        path = self.root / "masking.key"
        with ThreadPoolExecutor(max_workers=8) as pool:
            keys = list(pool.map(_local_key, [path] * 20))
            results = list(pool.map(lambda i: self.prepare({"input": KEY}, request_id=i)[0], range(20)))
        self.assertEqual(len(set(keys)), 1)
        self.assertEqual(len(keys[0]), 32)
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(self.service.report("codex")["summary"]["masked"], 20)

    def test_damaged_key_and_storage_failures_still_mask(self):
        path = self.root / "masking.key"
        path.write_bytes(b"invalid")
        out, ctx = self.prepare({"input": KEY})
        self.assertTrue(ctx.record["memory_warning"])
        self.assertEqual(path.read_bytes(), b"invalid")
        self.assertNotIn(KEY.encode(), out)
        self.assertEqual(self.prepare({"input": KEY})[0], out)
        self.assertEqual(self.service.report("codex")["summary"]["masked"], 2)
        with mock.patch.object(self.service, "_connect", side_effect=sqlite3.OperationalError("disk")):
            result, ctx = self.prepare({"input": EMAIL}, thread_id="new")
        self.assertNotIn(EMAIL.encode(), result)
        self.assertTrue(ctx.record["memory_warning"])

    def test_corrupt_cache_expiry_and_rule_change_force_rescan_but_keep_labels(self):
        raw = {"input": [KEY, "clean"]}
        out, _ = self.prepare(raw)
        with closing(sqlite3.connect(self.service.database_path)) as db, db:
            db.execute("UPDATE masking_texts SET positions=?", (b"[]",))
        self.service = MaskingService(self.root)
        again, ctx = self.prepare(raw)
        self.assertEqual(again, out)
        self.assertEqual(ctx.record["reused"], 0)
        self.assertEqual(self.prepare(raw)[1].record["reused"], 2)
        self.service.memory.rule_signature = b"new-rules"
        updated, ctx = self.prepare(raw)
        self.assertEqual(ctx.record["reused"], 0)
        self.assertEqual(updated, out)
        with mock.patch("local_proxy.masking_memory.time.time", return_value=time.time() + 8 * 86400):
            expired, ctx = self.prepare(raw)
            self.assertEqual(ctx.record["reused"], 0)
            self.assertEqual(expired, out)
        with closing(sqlite3.connect(self.service.database_path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM masking_texts").fetchone()[0], 2)

    def test_bounds_limit_reuse_only_and_do_not_truncate_detection(self):
        with (mock.patch("local_proxy.masking_memory.MAX_ROWS", 3),
              mock.patch("local_proxy.masking_memory.MAX_TEXTS", 2),
              mock.patch("local_proxy.masking_memory.MAX_SCOPES", 1)):
            for thread in ["one", "two"]:
                for _ in range(2):
                    out, ctx = self.prepare({"input": ["hello", "there", KEY]}, thread_id=thread)
                    self.assertNotIn(KEY.encode(), out)
                self.assertEqual(ctx.record["leading"], 2)
                self.assertEqual(ctx.record["texts"], 3)
        self.assertEqual(len(self.service.memory._sessions), 1)
        with closing(sqlite3.connect(self.service.database_path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM masking_texts").fetchone()[0], 3)

    def test_sse_only_restores_tokens_seen_on_this_request(self):
        _, first = self.prepare({"input": KEY})
        _, current = self.prepare({"input": EMAIL})
        other, = first.originals
        token, = current.originals
        chunks = [other + " " + token[:8], token[8:29], token[29:]]
        frames = [b"data: " + encode({"type": "response.output_text.delta", "item_id": "m", "delta": part})
                  + b"\n\n" for part in chunks]
        restorer = SSERestorer(current)
        raw = b"".join(restorer.feed(bytes([b])) for b in b"".join(frames)) + restorer.feed(b"", final=True)
        text = "".join(json.loads(x[6:])["delta"] for x in raw.splitlines() if x)
        self.assertEqual(text, other + " " + EMAIL)
        self.assertFalse(restorer.warned)


class CacheUsageTests(unittest.TestCase):
    def test_only_explicit_cache_reads_are_recorded_within_input_total(self):
        for count in [None, False, -1, 101, "4", 0, 34, 100]:
            with self.subTest(count=count):
                details = {} if count is None else {"cached_tokens": count}
                usage = _usage_from_payload({"usage": {"input_tokens": 100, "input_tokens_details": details}})
                expected = (count, 100) if type(count) is int and 0 <= count <= 100 else None
                self.assertEqual(usage.prompt_cache, expected)
        usage = _usage_from_payload({"usage": {"prompt_tokens": 56, "prompt_tokens_details": {"cached_tokens": 31}}})
        self.assertEqual(usage.prompt_cache, (31, 56))


class PrefixProxyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.service = MaskingService(Path(tmp.name))
        self.service.configure(True)
        self.store = UsageStore(Path(tmp.name) / "usage.sqlite3")
        self.attempts = []
        self.raw = {"input": KEY, "model": "example", "prompt_cache_key": "client-cache"}

    def make_client(self, *, failover=False, rotate=False, manual=False):
        providers = (
            ProxyProvider("a", "First", "https://a.test/v1", True,
                          api_keys=("one", "two") if rotate else ("one",)),
            ProxyProvider("b", "Second", "https://b.test/v1", False, api_key="three"),
        )
        self.router = ProviderRouter(providers, backup_provider_ids=("b",))

        async def upstream(request):
            self.attempts.append(request)
            if len(self.attempts) == 1:
                if manual:
                    self.router.select("b")
                return httpx.Response(503, json={"error": {"message": "busy"}})
            token = json.loads(request.content)["input"]
            return httpx.Response(200, json={
                "output": [{"type": "message", "content": [{"type": "output_text", "text": token}]}],
                "usage": {"input_tokens": 4000, "input_tokens_details": {"cached_tokens": 3072},
                          "output_tokens": 4, "total_tokens": 4004},
            })

        upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        self.addAsyncCleanup(upstream_client.aclose)
        policy = RetryPolicy(max_attempts=2, delay_seconds=0.001, failover_enabled=failover,
                             failover_attempts_per_provider=1, circuit_failure_threshold=1)
        codex = ProxyProfile("codex", "Codex", self.router, upstream_client, owns_client=False,
                             usage_store=self.store, masking_service=self.service, retry_policy=policy,
                             retry_sleep=lambda _: asyncio.sleep(0))
        claude = ProxyProfile("claude", "Claude", ProviderRouter(providers), upstream_client, owns_client=False)
        app = create_proxy_app(codex_profile=codex, claude_profile=claude)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client

    async def send(self, client, thread=THREAD):
        response = await client.post("/v1/responses", json=self.raw, headers={
            "x-codex-turn-metadata": json.dumps({"thread_id": thread}),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["output"][0]["content"][0]["text"], KEY)
        for attempt in self.attempts:
            self.assertNotIn(KEY.encode(), attempt.content)
            self.assertEqual(json.loads(attempt.content)["prompt_cache_key"], self.raw["prompt_cache_key"])

    async def test_failover_and_next_request_skipping_cooling_primary_share_route(self):
        client = self.make_client(failover=True)
        await self.send(client)
        await self.send(client)
        self.assertEqual([r.url.host for r in self.attempts], ["a.test", "b.test", "b.test"])
        self.assertEqual(len({r.content for r in self.attempts}), 1)
        self.assertEqual(self.service.report("codex")["summary"]["checked"], 2)
        rows = self.store.request_history(status="succeeded")["items"]
        self.assertEqual(len(rows), 2)
        for row in rows:
            current = self.store.request_timeline(row["timeline_key"], self.router)["current"]
            self.assertEqual(current["usage_source"], "upstream")
            self.assertEqual(current["cached_tokens"], 3072)
            parts = current["request_parts"]
            self.assertEqual(parts["prompt_cache"], {"read_tokens": 3072, "input_tokens": 4000})
            self.assertEqual(parts["masking"]["hits"], 1)
            self.assertEqual(parts["masking"]["leading"], 0 if row["retry_count"] else 1)
            self.assertNotIn(KEY, json.dumps(parts))
            self.assertNotIn("__MASK_", json.dumps(parts))
        await self.send(client, thread="different-thread")
        self.assertNotEqual(self.attempts[-1].content, self.attempts[0].content)

    async def test_manual_provider_change_rebuilds_from_original_without_duplicate_report(self):
        client = self.make_client(manual=True)
        await self.send(client)
        self.assertEqual([r.url.host for r in self.attempts], ["a.test", "b.test"])
        self.assertNotEqual(self.attempts[0].content, self.attempts[1].content)
        record, = self.service.report("codex")["items"]
        self.assertEqual(record["provider"], "Second")
        self.assertEqual(record["findings"][0]["placeholder"], json.loads(self.attempts[1].content)["input"])
        await self.send(client)
        self.assertEqual(self.attempts[-1].content, self.attempts[1].content)

    async def test_key_rotation_does_not_change_masked_body(self):
        client = self.make_client(rotate=True)
        await self.send(client)
        self.assertEqual(len(self.attempts), 2)
        first, second = self.attempts
        self.assertEqual(first.content, second.content)
        self.assertNotEqual(first.headers["authorization"], second.headers["authorization"])
        self.assertEqual(self.service.report("codex")["summary"]["masked"], 1)
