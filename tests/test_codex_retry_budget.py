import json
import unittest

import httpx

from local_proxy.core import RetryPolicy, create_proxy_app
from tests.test_provider_failover import router
from tests.test_responses_retry_inflation import DONE, REQUEST, TEXT, event, wire


CODEX = {"originator": "codex_exec"}


def proxy(case, *results, **policy):
    attempts, delays = [], []

    async def handle(request):
        attempts.append(request)
        if len(attempts) > len(results):
            return httpx.Response(200, content=TEXT + DONE, headers={"content-type": "text/event-stream"})
        result = results[len(attempts) - 1]
        if isinstance(result, Exception):
            raise result
        if isinstance(result, bytes):
            return httpx.Response(200, content=result, headers={"content-type": "text/event-stream"})
        if isinstance(result, int):
            return httpx.Response(result, json={"error": {"message": f"upstream HTTP {result}"}})
        return result

    async def sleep(delay):
        delays.append(delay)

    backend = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    case.addAsyncCleanup(backend.aclose)
    app = create_proxy_app(router(), client=backend, retry_policy=RetryPolicy(**policy), retry_sleep=sleep)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    case.addAsyncCleanup(client.aclose)
    return client, attempts, delays


class CodexRetryBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_exhaustion_signals_one_terminal_error_without_mutating_retry_bytes(self):
        for failure in (503, httpx.ConnectError("unavailable"), event("response.failed", response={
            "error": {"type": "server_error", "message": "temporary outage"},
        })):
            with self.subTest(failure=failure):
                client, attempts, delays = proxy(self, *([failure] * 4))
                response = await client.post("/v1/responses", headers=CODEX, content=REQUEST)
                self.assertEqual([r.content for r in attempts], [REQUEST] * 4)
                self.assertEqual(delays, [1, 2, 4])
                self.assertEqual(response.status_code, 400)
                error = response.json()["error"]
                self.assertEqual(error["code"], "retry_budget_exhausted")
                self.assertEqual(error["attempts"], 4)
                if failure == 503:
                    self.assertEqual(error["upstream_status"], 503)
                    self.assertIn("503", error["message"])
                another = await client.post("/v1/responses", headers=CODEX, content=REQUEST)
                self.assertEqual(another.status_code, 200)
                self.assertEqual(len(attempts), 5)

    async def test_unlimited_retries_only_transient_failures_and_honors_backoff(self):
        client, attempts, delays = proxy(
            self, 503, 408, httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(400, json={"error": {"code": "model_at_capacity"}}), 502, 504,
            max_attempts=-1,
        )
        response = await client.post("/v1/responses", content=REQUEST, headers=CODEX)
        self.assertEqual(response.content, TEXT + DONE)
        self.assertEqual([r.content for r in attempts], [REQUEST] * 7)
        self.assertEqual(delays, [1, 2, 7, 8, 16, 30])

    async def test_zero_retry_after_cannot_create_a_busy_loop_or_override_backoff(self):
        client, attempts, delays = proxy(self, 503, httpx.Response(429, headers={"Retry-After": "0"}),
                                         529, max_attempts=-1)
        response = await client.post("/v1/responses", headers=CODEX, content=REQUEST)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(attempts), 4)
        self.assertEqual(delays, [1, 2, 4])

    async def test_backups_still_recover_transient_errors(self):
        client, attempts, _ = proxy(self, 503, 503, failover_enabled=True)
        response = await client.post("/v1/responses", headers=CODEX, content=REQUEST)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r.url.host for r in attempts], ["d.example.test", "d.example.test", "a.example.test"])
        self.assertEqual([r.content for r in attempts], [REQUEST] * 3)

    async def test_permanent_errors_do_not_loop_even_with_unlimited_retries_and_failover(self):
        for code in (400, 401, 402, 403, 413, 422, 429, 501, 505):
            with self.subTest(code=code):
                error = {"code": "insufficient_quota" if code == 429 else "unsupported_parameter",
                         "type": "invalid_request_error", "message": "Invalid parameter"}
                client, attempts, delays = proxy(self, httpx.Response(code, json={"error": error}),
                                                 max_attempts=-1, failover_enabled=True)
                response = await client.post("/v1/responses", headers=CODEX, content=REQUEST)
                self.assertEqual(len(attempts), 1)
                self.assertEqual(delays, [])
                self.assertEqual(response.status_code, 400)
                if code == 400:
                    self.assertEqual(response.json()["error"], error)
                else:
                    self.assertEqual(response.json()["error"]["upstream_status"], code)

    async def test_permanent_embedded_failure_before_output_is_terminal(self):
        error = {"type": "invalid_request_error", "code": "invalid_parameter", "message": "Invalid argument"}
        for result in [event("response.failed", response={"error": error}), httpx.Response(200, json={"error": error})]:
            with self.subTest(result=result):
                client, attempts, _ = proxy(self, result, max_attempts=-1, failover_enabled=True)
                response = await client.post("/v1/responses", headers=CODEX, content=REQUEST)
                self.assertEqual(len(attempts), 1)
                self.assertEqual(response.status_code, 400)
                self.assertIn("Invalid argument", response.json()["error"]["message"])

    async def test_typed_repair_is_still_allowed_for_bad_input_id(self):
        original = json.loads(REQUEST)
        original["input"][0]["id"] = "unsupported"
        client, attempts, delays = proxy(self, httpx.Response(400, json={"error": {
            "code": "invalid_value", "type": "invalid_request_error", "param": "input[0].id",
        }}))
        response = await client.post("/v1/responses", headers=CODEX, content=wire(original))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(delays, [])
        self.assertEqual(json.loads(attempts[1].content), json.loads(REQUEST))

    async def test_only_explicit_codex_streams_use_the_terminal_contract(self):
        for headers, body, status in [
            ({"thread-id": "other"}, REQUEST, 502),
            (CODEX, wire({"stream": False}), 502),
            ({"user-agent": "codex_cli_rs/1.0"}, REQUEST, 400),
            ({}, wire({"stream": True, "client_metadata": {"originator": "codex_exec"}}), 400),
        ]:
            with self.subTest(headers=headers):
                client, attempts, _ = proxy(self, 503, max_attempts=1)
                response = await client.post("/v1/responses", headers=headers, content=body)
                self.assertEqual(response.status_code, status)
                self.assertEqual(len(attempts), 1)
        client, attempts, _ = proxy(self, 503, enabled=False)
        response = await client.post("/v1/responses", headers=CODEX, content=REQUEST)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(len(attempts), 1)
