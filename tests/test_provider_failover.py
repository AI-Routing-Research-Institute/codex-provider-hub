import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import httpx

from local_proxy.core import (
    InputItemIdCompatibilityStore,
    UsageStore,
    _public_requests,
    ProviderCircuitOpenError,
    ProviderRouter,
    ProxyProvider,
    RetryPolicy,
    _decode_error_body_bytes,
    _embedded_retry_failure,
    _extract_retry_error_message,
    _http_400_retry_failure,
    _response_retry_details,
    _inspect_json_error_before_output,
    create_proxy_app,
    retry_policy_from_mapping,
)
from local_proxy.server import ProxyProfile, create_unified_proxy_app
from local_proxy.shared_settings import load_protocol_settings, save_protocol_settings


def provider(name, *, current=False, credentials=True, **kwargs):
    return ProxyProvider(
        provider_id=name, name=name.upper(), base_url=f"https://{name}.example.test/v1",
        is_cc_switch_current=current, api_key=f"fixture-{name}" if credentials else None,
        **kwargs,
    )


def router(selected="d", backups=("a", "b", "c")):
    return ProviderRouter(
        tuple(provider(name, current=name == selected) for name in ("d", "a", "b", "c")),
        backup_provider_ids=backups,
    )


def advance(routes, snapshot, attempts=2):
    return routes.route_retry_to_backup(
        snapshot, attempts_on_provider=attempts, max_attempts_per_provider=2,
    )


class FailoverRouterTests(unittest.TestCase):
    def test_arbitrary_start_enters_backup_pool_without_reselecting_start(self):
        routes = router()
        snapshot = routes.begin_request(failover_enabled=True)
        actual = [snapshot.provider.provider_id]
        for _ in range(7):
            snapshot, changed = advance(routes, snapshot)
            self.assertTrue(changed)
            actual.append(snapshot.provider.provider_id)
        self.assertEqual(actual, ["d", "a", "b", "c", "a", "b", "c", "a"])
        self.assertEqual(routes.current_provider().provider_id, "d")
        self.assertEqual(sum(routes.status().active_by_provider.values()), 1)
        routes.finish_request(snapshot, status_code=200)
        self.assertFalse(routes.status().active_by_provider)

    def test_selected_backup_rotates_from_its_position(self):
        routes = router(selected="b")
        snapshot = routes.begin_request(failover_enabled=True)
        actual = [snapshot.provider.provider_id]
        for _ in range(3):
            snapshot, _ = advance(routes, snapshot)
            actual.append(snapshot.provider.provider_id)
        self.assertEqual(actual, ["b", "c", "a", "b"])

    def test_one_backup_and_per_node_threshold(self):
        routes = router(backups=("a",))
        snapshot = routes.begin_request(failover_enabled=True)
        self.assertEqual(advance(routes, snapshot, attempts=1), (snapshot, False))
        snapshot, changed = advance(routes, snapshot)
        self.assertTrue(changed)
        self.assertEqual(snapshot.provider.provider_id, "a")
        self.assertEqual(advance(routes, snapshot), (snapshot, False))

    def test_session_override_and_concurrent_requests_are_isolated(self):
        routes = router()
        routes.set_session_provider_override("fixed", "b")
        first = routes.begin_request(thread_id="fixed", failover_enabled=True)
        second = routes.begin_request(thread_id="other", failover_enabled=True)
        first, _ = advance(routes, first)
        self.assertEqual(first.provider.provider_id, "c")
        self.assertEqual(second.provider.provider_id, "d")
        self.assertEqual(routes.session_provider_override("fixed"), "b")
        self.assertEqual(routes.current_provider().provider_id, "d")

    def test_source_override_routes_requests_and_session_override_wins(self):
        routes = router()
        routes.set_source_provider_override("source-a", "b")
        source_request = routes.begin_request(source_id="source-a")
        self.assertEqual(source_request.provider.provider_id, "b")
        self.assertIsNone(source_request.session_provider_id)
        self.assertEqual(source_request.source_provider_id, "b")
        routes.finish_request(source_request, status_code=200)

        routes.set_session_provider_override("thread-a", "c")
        session_request = routes.begin_request(thread_id="thread-a", source_id="source-a")
        self.assertEqual(session_request.provider.provider_id, "c")
        self.assertEqual(session_request.session_provider_id, "c")
        self.assertIsNone(session_request.source_provider_id)
        routes.finish_request(session_request, status_code=200)

    def test_source_override_can_be_cleared_and_is_not_used_after_removal(self):
        routes = router()
        routes.set_source_provider_override("source-a", "b")
        routes.set_source_provider_override("source-a", None)
        request = routes.begin_request(source_id="source-a")
        self.assertEqual(request.provider.provider_id, "d")
        routes.finish_request(request, status_code=200)

    def test_session_cycle_preserves_membership_and_protocol_filter(self):
        routes = router()
        for bound, eligible, expected in (
            ("b", ("a", "b", "c"), ("b", "c", "a")),
            ("d", ("a", "b"), ("a", "b")),
        ):
            with self.subTest(bound=bound):
                routes.set_session_provider_override("fixed", bound)
                snapshot = routes.begin_request(thread_id="fixed", failover_enabled=True,
                                                eligible_provider_ids=eligible)
                self.assertEqual(snapshot.failover_provider_ids, expected)
                routes.finish_request(snapshot, status_code=200)

    def test_pool_is_snapshotted_and_missing_or_uncredentialed_nodes_are_skipped(self):
        routes = router()
        snapshot = routes.begin_request(failover_enabled=True)
        routes.set_backup_provider_ids(("c",))
        routes.replace_providers((provider("d", current=True), provider("b", credentials=False), provider("c")))
        snapshot, changed = advance(routes, snapshot)
        self.assertTrue(changed)
        self.assertEqual(snapshot.provider.provider_id, "c")
        self.assertEqual(snapshot.failover_provider_ids, ("a", "b", "c"))

    def test_open_circuits_skipped_at_start_and_between_nodes(self):
        routes = router()
        policy = RetryPolicy(circuit_failure_threshold=1, circuit_cooldown_seconds=30)
        snapshot = routes.begin_request()
        routes.record_outcome(snapshot, transient_failure=True, policy=policy)
        routes.finish_request(snapshot, status_code=502)
        snapshot = routes.begin_request(failover_enabled=True)
        self.assertEqual(snapshot.provider.provider_id, "a")
        routes.select("b")
        other = routes.begin_request()
        routes.record_outcome(other, transient_failure=True, policy=policy)
        routes.finish_request(other, status_code=502)
        snapshot, _ = advance(routes, snapshot)
        self.assertEqual(snapshot.provider.provider_id, "c")

    def test_cooled_current_node_is_skipped_before_per_node_attempt_limit(self):
        routes = router(backups=("a",))
        policy = RetryPolicy(circuit_failure_threshold=1)
        snapshot = routes.begin_request(failover_enabled=True)
        routes.record_retry_failure(snapshot, policy=policy)
        snapshot, changed = routes.route_retry_to_backup(
            snapshot,
            attempts_on_provider=1,
            max_attempts_per_provider=5,
        )
        self.assertTrue(changed)
        self.assertEqual(snapshot.provider.provider_id, "a")

    def test_available_current_node_retries_when_all_backups_are_cooling(self):
        routes = router(backups=("a",))
        policy = RetryPolicy(circuit_failure_threshold=1)
        routes.select("a")
        backup = routes.begin_request()
        routes.record_outcome(backup, transient_failure=True, policy=policy)
        routes.finish_request(backup, status_code=503)

        routes.select("d")
        snapshot = routes.begin_request(failover_enabled=True)
        snapshot, changed = routes.route_retry_to_backup(
            snapshot,
            attempts_on_provider=2,
            max_attempts_per_provider=2,
        )
        self.assertFalse(changed)
        self.assertEqual(snapshot.provider.provider_id, "d")
        self.assertEqual(snapshot.cooldown_wait_seconds, 0)

    def test_all_open_circuits_wait_instead_of_ending_retry_cycle(self):
        routes = router(backups=("a",))
        policy = RetryPolicy(circuit_failure_threshold=1, circuit_cooldown_seconds=300)
        now = [1000.0]
        with patch("local_proxy.core.time.monotonic", side_effect=lambda: now[0]):
            for name in ("d", "a"):
                routes.select(name)
                snapshot = routes.begin_request()
                routes.record_outcome(snapshot, transient_failure=True, policy=policy)
                routes.finish_request(snapshot, status_code=502)
            routes.select("d")
            snapshot = routes.begin_request(failover_enabled=True)
            self.assertGreater(snapshot.cooldown_wait_seconds, 0)
            now[0] += snapshot.cooldown_wait_seconds + 1
            resumed, changed = routes.route_retry_to_backup(
                snapshot,
                attempts_on_provider=2,
                max_attempts_per_provider=2,
                allow_current_after_cooldown=True,
            )
            self.assertTrue(changed)
            self.assertEqual(resumed.provider.provider_id, "a")

    def test_without_backup_provider_circuit_does_not_delay_new_or_retry_requests(self):
        routes = router(backups=())
        policy = RetryPolicy(circuit_failure_threshold=1, circuit_cooldown_seconds=300)
        now = [1000.0]
        with patch("local_proxy.core.time.monotonic", side_effect=lambda: now[0]):
            failed = routes.begin_request()
            routes.record_retry_failure(failed, policy=policy)
            routes.finish_request(failed, status_code=503)

            new_request = routes.begin_request()
            self.assertEqual(new_request.cooldown_wait_seconds, 0)
            current_retry, changed = routes.route_retry_to_current(new_request)
            self.assertFalse(changed)
            self.assertEqual(current_retry.cooldown_wait_seconds, 0)
            pool_retry, changed = routes.route_retry_to_backup(
                new_request,
                attempts_on_provider=2,
                max_attempts_per_provider=2,
            )
            self.assertFalse(changed)
            self.assertEqual(pool_retry.cooldown_wait_seconds, 0)
            routes.finish_request(new_request, status_code=503)

    def test_no_alternative_backup_candidate_does_not_use_long_cooldown(self):
        cases = (
            ("only-current-is-in-pool", (provider("d", current=True),), ("d",)),
            (
                "backup-without-credentials",
                (provider("d", current=True), provider("a", credentials=False)),
                ("a",),
            ),
        )
        for label, providers, backups in cases:
            with self.subTest(case=label):
                routes = ProviderRouter(providers, backup_provider_ids=backups)
                policy = RetryPolicy(circuit_failure_threshold=1)
                failed = routes.begin_request()
                routes.record_retry_failure(failed, policy=policy)
                routes.finish_request(failed, status_code=503)
                retry = routes.begin_request(failover_enabled=True)
                self.assertEqual(retry.cooldown_wait_seconds, 0)
                routes.finish_request(retry, status_code=503)

    def test_retry_failures_progress_cooldown_until_provider_succeeds(self):
        routes = router(backups=("a",))
        now = [1000.0]
        policy = RetryPolicy(circuit_failure_threshold=1, circuit_cooldown_seconds=300)
        with patch("local_proxy.core.time.monotonic", side_effect=lambda: now[0]):
            first = routes.begin_request(failover_enabled=True)
            routes.record_retry_failure(first, policy=policy)
            routes.finish_request(first, status_code=502)
            self.assertEqual(routes.status().circuit_open_by_provider["d"], 300)

            now[0] += 301
            second = routes.begin_request(failover_enabled=True)
            self.assertEqual(second.provider.provider_id, "d")
            routes.record_retry_failure(second, policy=policy)
            routes.finish_request(second, status_code=502)
            self.assertEqual(routes.status().circuit_open_by_provider["d"], 900)

            now[0] += 901
            third = routes.begin_request(failover_enabled=True)
            self.assertEqual(third.provider.provider_id, "d")
            routes.record_retry_failure(third, policy=policy)
            routes.finish_request(third, status_code=502)
            self.assertEqual(routes.status().circuit_open_by_provider["d"], 1800)

            now[0] += 1801
            recovered = routes.begin_request(failover_enabled=True)
            routes.record_outcome(recovered, transient_failure=False, policy=policy)
            routes.finish_request(recovered, status_code=200)
            self.assertNotIn("d", routes.status().circuit_open_by_provider)
            self.assertNotIn("d:0", routes._circuit_cooldown_levels)

    def test_protocol_eligibility_filters_start_and_backups(self):
        routes = router()
        snapshot = routes.begin_request(failover_enabled=True, eligible_provider_ids=("b", "c"))
        self.assertEqual(snapshot.provider.provider_id, "b")
        snapshot, _ = advance(routes, snapshot)
        self.assertEqual(snapshot.provider.provider_id, "c")

    def test_quota_failure_code_is_explicit_and_ordinary_403_is_not(self):
        quota = {
            "error": {"code": "sold_daily_limit", "message": "Daily allowance used"},
        }
        ordinary = {
            "error": {"code": "permission_denied", "message": "No access to this model"},
        }
        self.assertEqual(_embedded_retry_failure(quota, "")[0], "provider_quota_exhausted")
        self.assertIsNone(_embedded_retry_failure(ordinary, "")[0])

    def test_error_body_decoder_prefers_utf8_then_gb18030(self):
        chinese = "每日额度已用完".encode("gb18030")
        self.assertEqual(_decode_error_body_bytes(chinese, "utf-8"), "每日额度已用完")
        utf8 = "余额不足".encode("utf-8")
        self.assertEqual(_decode_error_body_bytes(utf8, "gbk"), "余额不足")

    def test_extracts_readable_error_from_json_embedded_in_mixed_body(self):
        raw = (
            "\ufffd gateway diagnostic prefix "
            '{"error":{"code":"sold_daily_limit","message":"每日额度已用完，请稍后再试"}}'
            " invalid trailing bytes \ufffd"
        )
        self.assertEqual(
            _extract_retry_error_message(raw),
            "每日额度已用完，请稍后再试",
        )

    def test_error_summary_keeps_plain_text_fallback_when_no_json_error_exists(self):
        raw = "gateway unavailable"
        self.assertEqual(_extract_retry_error_message(raw), raw)


class FailoverSettingsTests(unittest.TestCase):
    def test_defaults_roundtrip_and_validation(self):
        self.assertFalse(retry_policy_from_mapping({}).failover_enabled)
        policy = RetryPolicy(failover_enabled=True, failover_attempts_per_provider=3, circuit_cooldown_seconds=300)
        self.assertEqual(retry_policy_from_mapping(policy.as_public_dict()), policy)
        self.assertEqual(retry_policy_from_mapping({"circuit_cooldown_seconds": 10}).circuit_cooldown_seconds, 300)
        self.assertEqual(retry_policy_from_mapping({"circuit_cooldown_seconds": 3600}).circuit_cooldown_seconds, 1800)
        self.assertEqual(retry_policy_from_mapping({"circuit_failure_threshold": 10}).circuit_failure_threshold, 10)
        for value in (0, 21, True, "2", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                retry_policy_from_mapping({"failover_attempts_per_provider": value})
        with self.assertRaises(ValueError):
            retry_policy_from_mapping({"failover_enabled": "true"})

    def test_protocol_pools_are_independent_and_normalized(self):
        with tempfile.TemporaryDirectory() as directory:
            codex, claude = (Path(directory) / name for name in ("codex.json", "claude.json"))
            self.assertEqual(load_protocol_settings(codex)["backup_provider_ids"], [])
            save_protocol_settings({"backup_provider_ids": [" a ", "b", "a", "", None]}, codex)
            save_protocol_settings({"backup_provider_ids": ["c"]}, claude)
            self.assertEqual(load_protocol_settings(codex)["backup_provider_ids"], ["a", "b"])
            self.assertEqual(load_protocol_settings(claude)["backup_provider_ids"], ["c"])


class Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk


class FailoverForwardTests(unittest.IsolatedAsyncioTestCase):
    async def client(self, routes, upstream, policy=None, **kwargs):
        upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        self.addAsyncCleanup(upstream_client.aclose)
        app = create_proxy_app(
            routes, client=upstream_client,
            retry_policy=policy or RetryPolicy(failover_enabled=True, failover_attempts_per_provider=1, max_attempts=8, delay_seconds=0),
            **kwargs,
        )
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_session_bound_provider_rejoins_cycle_after_backups(self):
        routes = router(selected="b", backups=("a", "b"))
        routes.set_session_provider_override("fixed", "d")
        calls = []

        async def upstream(request):
            calls.append(request.url.host.split(".")[0])
            if len(calls) < 7:
                return httpx.Response(503, json={"error": {"message": "busy"}})
            return httpx.Response(200, content=b"recovered")

        policy = RetryPolicy(failover_enabled=True, failover_attempts_per_provider=2,
                             max_attempts=7, delay_seconds=0)
        client = await self.client(routes, upstream, policy)
        response = await client.post("/v1/responses", json={"model": "test"},
                                     headers={"x-codex-turn-metadata": json.dumps({"thread_id": "fixed"})})
        self.assertEqual(response.content, b"recovered")
        self.assertEqual(calls, ["d", "d", "a", "a", "b", "b", "d"])
        self.assertEqual(routes.current_provider().provider_id, "b")
        self.assertEqual(routes.backup_provider_ids(), ("a", "b"))
        self.assertEqual(routes.session_provider_override("fixed"), "d")

    async def test_model_denial_without_failover_keeps_body_and_records_real_route(self):
        calls = []
        body = {"error": {"code": "model_not_found", "message": "Not available"}}

        async def upstream(request):
            calls.append(json.loads(request.content)["model"])
            return httpx.Response(404, json=body)

        routes = ProviderRouter((provider("d", current=True, model_mappings={"*": "astra"}),))
        with tempfile.TemporaryDirectory() as root:
            store = UsageStore(Path(root) / "usage.sqlite3")
            client = await self.client(routes, upstream, RetryPolicy(failover_enabled=False), usage_store=store)
            response = await client.post("/v1/responses", json={"model": "sol"}, headers={"originator": "codex-tui"})
            self.assertEqual(calls, ["astra"])
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.json(), body)
            item = _public_requests(routes, store)["items"][0]
            self.assertEqual(item["client_hint"], "codex-tui")
            self.assertEqual((item["model"], item["upstream_model"]), ("sol", "astra"))
            self.assertIn("模型不可用", item["error_summary"])

    async def test_explicit_denial_preserves_status_without_retry_or_failover(self):
        for status, code, message in (
            (404, "", 'Model "sol" is not supported by any configured account in this group'),
            (404, "model_not_found", "Unknown model"),
            (403, "", "本站 OpenAI 模型仅支持最新官方交互式编程客户端使用，请升级客户端至最新版本后重试"),
            (403, "model_access_denied", "Model access denied"),
            (401, "invalid_api_key", "Invalid API key"),
            (402, "insufficient_balance", "Insufficient balance"),
        ):
            for failover in (False, True):
                if status in (401, 404) and not failover:  # Already passed through without retries.
                    continue
                with self.subTest(status=status, code=code, failover=failover):
                    calls = []

                    async def upstream(request):
                        calls.append(request.url.host)
                        return httpx.Response(status, json={"error": {
                            "code": code, "message": message + " Bearer private-value",
                        }})

                    routes = router(backups=("a",))
                    policy = RetryPolicy(failover_enabled=failover, max_attempts=3, delay_seconds=0)
                    client = await self.client(routes, upstream, policy)
                    response = await client.post("/v1/responses", json={"model": "test"})
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(response.status_code, status)
                    self.assertIn(message, response.json()["error"]["message"])
                    self.assertNotIn("private-value", response.text)
                    self.assertEqual(routes.status().last_status_code, status)
                    self.assertEqual(routes.status().total_retries, 0)

    async def test_plain_client_denial_and_code_only_error(self):
        for response, expected in (
            (httpx.Response(403, text="仅支持官方交互式编程客户端使用"), "官方交互式编程客户端"),
            (httpx.Response(403, json={"error": {"code": "unsupported_client"}}), "客户端不符合"),
        ):
            kind, summary = await _response_retry_details(response)
            self.assertEqual(kind, "upstream_denied")
            self.assertIn(expected, summary)

    async def test_every_upstream_http_error_can_switch(self):
        for status in (400, 401, 402, 403, 404, 409, 418, 422, 429, 500, 502, 503, 504, 529):
            with self.subTest(status=status):
                calls = []

                async def upstream(request):
                    calls.append(request.url.host.split(".")[0])
                    if calls[-1] == "d":
                        return httpx.Response(status, json={"error": {"type": "invalid_request_error", "message": "fixture failure"}})
                    return httpx.Response(200, content=b"recovered")

                client = await self.client(router(backups=("a",)), upstream)
                response = await client.post("/v1/responses", json={"model": "test"})
                self.assertEqual(response.content, b"recovered")
                self.assertEqual(calls, ["d", "a"])

    async def test_quota_error_uses_normal_provider_attempts_without_sticky_cooldown(self):
        calls = []

        async def upstream(request):
            node = request.url.host.split(".")[0]
            calls.append(node)
            if node == "d":
                return httpx.Response(
                    403,
                    json={"error": {"code": "sold_daily_limit", "message": "每日额度已用完"}},
                )
            return httpx.Response(200, content=b"recovered")

        routes = router(backups=("a",))
        policy = RetryPolicy(
            failover_enabled=True,
            failover_attempts_per_provider=2,
            max_attempts=5,
            delay_seconds=0,
            circuit_failure_threshold=10,
        )
        client = await self.client(routes, upstream, policy)
        first = await client.post("/v1/responses", json={"model": "test"})
        second = await client.post("/v1/responses", json={"model": "test"})
        self.assertEqual(first.content, b"recovered")
        self.assertEqual(second.content, b"recovered")
        self.assertEqual(calls, ["d", "d", "a", "d", "d", "a"])

    async def test_ordinary_forbidden_error_uses_normal_failover_order(self):
        calls = []

        async def upstream(request):
            node = request.url.host.split(".")[0]
            calls.append(node)
            if node == "d":
                return httpx.Response(
                    403,
                    json={"error": {"code": "permission_denied", "message": "access denied"}},
                )
            return httpx.Response(200, content=b"recovered")

        routes = router(backups=("a",))
        client = await self.client(
            routes,
            upstream,
            RetryPolicy(
                failover_enabled=True,
                failover_attempts_per_provider=1,
                max_attempts=4,
                delay_seconds=0,
            ),
        )
        for _ in range(2):
            response = await client.post("/v1/responses", json={"model": "test"})
            self.assertEqual(response.content, b"recovered")
        self.assertEqual(calls, ["d", "a", "d", "a"])

    async def test_gb18030_quota_error_keeps_chinese_summary_readable(self):
        body = json.dumps(
            {"error": {"code": "sold_daily_limit", "message": "每日额度已用完"}},
            ensure_ascii=False,
        ).encode("gb18030")
        response = httpx.Response(
            403,
            content=body,
            headers={"content-type": "application/json; charset=utf-8"},
        )
        kind, summary = await _response_retry_details(response)
        self.assertEqual(kind, "provider_quota_exhausted")
        self.assertIn("每日额度已用完", summary)

        invalid_charset_response = httpx.Response(
            403,
            content=body,
            headers={"content-type": "application/json; charset=invalid-codec-name"},
        )
        invalid_kind, invalid_summary = await _response_retry_details(invalid_charset_response)
        self.assertEqual(invalid_kind, "provider_quota_exhausted")
        self.assertIn("每日额度已用完", invalid_summary)

        response_400 = httpx.Response(
            400,
            headers={"content-type": "application/json; charset=utf-8"},
        )
        self.assertEqual(
            _http_400_retry_failure(response_400, body)[0],
            "provider_quota_exhausted",
        )

    async def test_mixed_quota_body_summary_extracts_embedded_json_message(self):
        body = (
            b"\xff gateway diagnostic prefix "
            + '{"error":{"code":"sold_daily_limit","message":"每日额度已用完，请稍后再试"}}'.encode()
            + b" invalid trailing bytes \xfe"
        )
        response = httpx.Response(
            403,
            content=body,
            headers={"content-type": "application/json; charset=utf-8"},
        )

        kind, summary = await _response_retry_details(response)

        self.assertEqual(kind, "provider_quota_exhausted")
        self.assertEqual(summary, "HTTP 403：每日额度已用完，请稍后再试")
        self.assertNotIn("gateway", summary)
        self.assertNotIn("\ufffd", summary)

    async def test_mixed_quota_body_without_json_message_uses_short_fallback(self):
        body = b"\xff gateway diagnostic sold_daily_limit raw response details \xfe"
        response = httpx.Response(
            403,
            content=body,
            headers={"content-type": "application/json; charset=utf-8"},
        )

        kind, summary = await _response_retry_details(response)

        self.assertEqual(kind, "provider_quota_exhausted")
        self.assertEqual(summary, "HTTP 403：供应商额度已耗尽")
        self.assertNotIn("gateway", summary)
        self.assertNotIn("\ufffd", summary)

    async def test_finite_total_budget_counts_all_nodes(self):
        calls = []

        async def upstream(request):
            calls.append(request.url.host.split(".")[0])
            return httpx.Response(503, text="unavailable")

        client = await self.client(router(), upstream, RetryPolicy(failover_enabled=True, max_attempts=5, failover_attempts_per_provider=2, delay_seconds=0))
        response = await client.post("/v1/responses", json={"model": "test"})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(calls, ["d", "d", "a", "a", "b"])

    async def test_unlimited_pool_wrap_preserves_backoff(self):
        calls, waits = [], []

        async def upstream(request):
            calls.append(request.url.host.split(".")[0])
            return httpx.Response(200, content=b"done") if len(calls) == 6 else httpx.Response(503)

        async def sleep(delay):
            waits.append(delay)

        client = await self.client(router(), upstream, RetryPolicy(failover_enabled=True, failover_attempts_per_provider=1, max_attempts=-1, delay_seconds=2, strategy="fixed"), retry_sleep=sleep)
        response = await client.post("/v1/responses", json={"model": "test"})
        self.assertEqual(response.content, b"done")
        self.assertEqual(calls, ["d", "a", "b", "c", "a", "b"])
        self.assertEqual(waits, [0, 0, 0, 2, 0])

    async def test_switch_uses_provider_credentials_query_headers_and_model_mapping(self):
        routes = ProviderRouter((
            provider("d", current=True),
            provider("a", model_mappings={"test": "mapped"}, default_query={"version": "fixture"}, configured_headers={"X-Fixture": "backup"}),
        ), backup_provider_ids=("a",))
        calls = []

        async def upstream(request):
            calls.append(request)
            return httpx.Response(401) if len(calls) == 1 else httpx.Response(200, content=b"done")

        client = await self.client(routes, upstream)
        await client.post("/v1/responses", json={"model": "test"})
        self.assertEqual(calls[1].headers["authorization"], "Bearer fixture-a")
        self.assertEqual(calls[1].headers["x-fixture"], "backup")
        self.assertEqual(calls[1].url.params["version"], "fixture")
        self.assertEqual(json.loads(calls[1].content)["model"], "mapped")
        self.assertEqual(routes.current_provider().provider_id, "d")

    async def test_switch_selects_provider_specific_http_client(self):
        calls = []

        async def primary(request):
            calls.append(("primary", request.url.host))
            return httpx.Response(503)

        async def backup(request):
            calls.append(("backup", request.url.host))
            return httpx.Response(200, content=b"done")

        primary_client = httpx.AsyncClient(transport=httpx.MockTransport(primary))
        backup_client = httpx.AsyncClient(transport=httpx.MockTransport(backup))
        self.addAsyncCleanup(primary_client.aclose)
        self.addAsyncCleanup(backup_client.aclose)
        app = create_proxy_app(
            router(backups=("a",)),
            client=primary_client,
            client_selector=lambda selected: backup_client if selected.provider_id == "a" else primary_client,
            retry_policy=RetryPolicy(failover_enabled=True, max_attempts=3, failover_attempts_per_provider=1, delay_seconds=0),
        )
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.addAsyncCleanup(client.aclose)
        response = await client.post("/v1/responses", json={})
        self.assertEqual(response.content, b"done")
        self.assertEqual(calls, [("primary", "d.example.test"), ("backup", "a.example.test")])

    async def test_retryable_failure_cools_node_and_next_request_uses_backup(self):
        routes = router(backups=("a",))
        calls = []

        async def upstream(request):
            node = request.url.host.split(".")[0]
            calls.append(node)
            return httpx.Response(503) if node == "d" else httpx.Response(200, content=b"ok")

        policy = RetryPolicy(
            enabled=True,
            failover_enabled=True,
            failover_attempts_per_provider=1,
            max_attempts=4,
            delay_seconds=0.1,
            circuit_failure_threshold=1,
            circuit_cooldown_seconds=300,
        )
        client = await self.client(routes, upstream, policy)
        first = await client.post("/v1/responses", json={"model": "test"})
        self.assertEqual(first.content, b"ok")
        self.assertIn("d", routes.status().circuit_open_by_provider)
        second = await client.post("/v1/responses", json={"model": "test"})
        self.assertEqual(second.content, b"ok")
        self.assertEqual(calls, ["d", "a", "a"])

    async def test_without_backup_pool_keeps_configured_retry_delay_after_circuit_opens(self):
        routes = router(backups=())
        calls = []
        delays = []

        async def upstream(request):
            calls.append(request.url.host)
            return httpx.Response(503) if len(calls) == 1 else httpx.Response(200, content=b"ok")

        async def retry_sleep(delay):
            delays.append(delay)

        policy = RetryPolicy(
            enabled=True,
            failover_enabled=False,
            max_attempts=2,
            delay_seconds=2,
            strategy="fixed",
            circuit_failure_threshold=1,
            circuit_cooldown_seconds=300,
        )
        client = await self.client(routes, upstream, policy, retry_sleep=retry_sleep)
        response = await client.post("/v1/responses", json={"model": "test"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(calls), 2)
        self.assertEqual(delays, [2])

    async def test_connection_failure_switches(self):
        calls = []

        async def upstream(request):
            calls.append(request.url.host)
            if len(calls) == 1:
                raise httpx.ConnectError("fixture connection failure", request=request)
            return httpx.Response(200, content=b"done")

        client = await self.client(router(), upstream)
        self.assertEqual((await client.post("/v1/responses", json={})).content, b"done")
        self.assertEqual(len(calls), 2)

    async def test_200_json_error_and_fragmented_sse_permanent_error_switch(self):
        errors = (
            httpx.Response(200),
            httpx.Response(200, json={"error": {"type": "authentication_error", "message": "bad credential"}}),
            httpx.Response(200, headers={"content-type": "application/json"}, stream=Chunks([b'{"error":', b'{"message":"bad"}}'])),
            httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Chunks([b'data: {"type":"response.', b'failed","response":{"error":{"type":"invalid_request_error"}}}\n\n'])),
        )
        for error in errors:
            calls = []

            async def upstream(request):
                calls.append(request.url.host)
                return error if len(calls) == 1 else httpx.Response(200, content=b"done")

            client = await self.client(router(), upstream)
            self.assertEqual((await client.post("/v1/responses", json={})).content, b"done")
            self.assertEqual(len(calls), 2)

    async def test_visible_output_prevents_replay_even_in_same_chunk(self):
        visible = b'data: {"type":"response.output_text.delta","delta":"visible"}\n\n'
        failure = b'data: {"type":"response.failed","response":{"error":{"code":"invalid_request_error"}}}\n\n'
        for chunks in ([visible + failure], [visible, failure]):
            calls = []

            async def upstream(request):
                calls.append(request.url.host)
                return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Chunks(chunks))

            client = await self.client(router(), upstream)
            response = await client.post("/v1/responses", json={})
            self.assertIn(b"visible", response.content)
            self.assertEqual(len(calls), 1)

    async def test_disabled_failover_preserves_permanent_error_passthrough(self):
        calls = []

        async def upstream(request):
            calls.append(request.url.host)
            return httpx.Response(401, json={"error": "bad credential"})

        client = await self.client(router(), upstream, RetryPolicy(failover_enabled=False, delay_seconds=0))
        self.assertEqual((await client.post("/v1/responses", json={})).status_code, 401)
        self.assertEqual(len(calls), 1)

    async def test_item_id_repair_stays_on_same_provider_before_failover(self):
        calls = []

        async def upstream(request):
            calls.append((request.url.host, json.loads(request.content)))
            if len(calls) == 1:
                return httpx.Response(400, json={"error": {"type": "invalid_request_error", "code": "invalid_value", "message": "Invalid input[0].id", "param": "input[0].id"}})
            return httpx.Response(200, content=b"done")

        client = await self.client(router(), upstream, input_item_id_compatibility_store=InputItemIdCompatibilityStore())
        response = await client.post("/v1/responses", json={"input": [{"type": "message", "role": "user", "id": "bad", "content": "hi"}]})
        self.assertEqual(response.content, b"done")
        self.assertEqual([item[0] for item in calls], ["d.example.test", "d.example.test"])
        self.assertNotIn("id", calls[1][1]["input"][0])

    async def test_cancel_during_backoff_never_starts_another_attempt(self):
        sleeping = asyncio.Event()
        calls = []

        async def upstream(request):
            calls.append(request.url.host)
            return httpx.Response(503)

        async def sleep(delay):
            sleeping.set()
            await asyncio.Event().wait()

        routes = router()
        client = await self.client(routes, upstream, retry_sleep=sleep)
        pending = asyncio.create_task(client.post("/v1/responses", json={}))
        await asyncio.wait_for(sleeping.wait(), 2)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertEqual(len(calls), 1)
        self.assertFalse(routes.status().active_request_details)

    async def test_json_inspection_limit_timeout_and_success_preserve_bytes(self):
        async def remaining():
            yield b"tail"

        first = b'{"output": "' + b"x" * 5000
        prefix, stream, kind, _ = await _inspect_json_error_before_output(first, remaining())
        self.assertIsNone(kind)
        self.assertEqual(prefix + b"".join([chunk async for chunk in stream]), first + b"tail")

        async def delayed():
            await asyncio.sleep(0.03)
            yield b'"message":"late"}}'

        first = b'{"error":{'
        with patch("local_proxy.core.RETRY_ERROR_READ_TIMEOUT_SECONDS", 0.001):
            prefix, stream, kind, _ = await _inspect_json_error_before_output(first, delayed())
        self.assertIsNone(kind)
        self.assertEqual(prefix + b"".join([chunk async for chunk in stream]), first + b'"message":"late"}}')


class FailoverControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_and_unified_endpoints_validate_persist_and_reorder(self):
        for unified in (False, True):
            with self.subTest(unified=unified):
                routes = router()
                saved = []
                upstream = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
                self.addAsyncCleanup(upstream.aclose)
                selectable = lambda item: item.provider_id != "c"
                if unified:
                    profile = ProxyProfile(service_id="codex", service_name="codex", router=routes, upstream_client=upstream, owns_client=False, on_backup_provider_ids_changed=saved.append, provider_selectable=selectable)
                    other = ProxyProfile(service_id="claude", service_name="claude", router=router(), upstream_client=upstream, owns_client=False)
                    app = create_unified_proxy_app(profile, other)
                    prefix = "/control/codex"
                else:
                    app = create_proxy_app(routes, client=upstream, on_backup_provider_ids_changed=saved.append, provider_selectable=selectable)
                    prefix = "/control"
                client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
                self.addAsyncCleanup(client.aclose)
                control = {"X-Local-Proxy-Control": "1"}
                for ids in (["unknown"], ["a", "a"], [42], ["c"]):
                    response = await client.post(prefix + "/api/providers/backups", headers=control, json={"provider_ids": ids})
                    self.assertEqual(response.status_code, 422)
                response = await client.post(prefix + "/api/providers/backups", headers={"origin": "https://evil.example.test"}, json={"provider_ids": ["a"]})
                self.assertEqual(response.status_code, 403)
                response = await client.post(prefix + "/api/providers/backups", headers=control, json={"provider_ids": ["b", "a"]})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(saved[-1], ("a", "b"))
                self.assertNotIn("fixture-a", response.text)
                by_id = {item["provider_id"]: item for item in response.json()["providers"]}
                self.assertTrue(by_id["a"]["backup_enabled"])
                self.assertFalse(by_id["d"]["backup_enabled"])
                response = await client.post(prefix + "/api/providers/order", headers=control, json={"provider_ids": ["d", "b", "a", "c"]})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(routes.backup_provider_ids(), ("b", "a"))
                self.assertEqual(saved[-1], ("b", "a"))
                retry_response = await client.post(
                    prefix + "/api/retry-policy",
                    headers=control,
                    json={"enabled": True, "failover_enabled": True, "failover_attempts_per_provider": 3, "max_attempts": 8, "delay_seconds": 1, "strategy": "fixed", "max_delay_seconds": 5, "circuit_failure_threshold": 3, "circuit_cooldown_seconds": 30},
                )
                self.assertEqual(retry_response.status_code, 200)
                self.assertTrue(retry_response.json()["retry"]["failover_enabled"])
                self.assertEqual(retry_response.json()["retry"]["failover_attempts_per_provider"], 3)
                invalid_retry = await client.post(
                    prefix + "/api/retry-policy",
                    headers=control,
                    json={"enabled": True, "failover_enabled": True, "failover_attempts_per_provider": 21},
                )
                self.assertEqual(invalid_retry.status_code, 422)
