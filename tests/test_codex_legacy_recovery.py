import json
import unittest

from tests.test_codex_retry_budget import CODEX, proxy
from tests.test_responses_retry_inflation import FAILED, TEXT, wire


def headers(thread="old"):
    return {**CODEX, "x-codex-turn-metadata": json.dumps({"thread_id": thread})}


def reasoning(name):
    return {"type": "reasoning", "id": name, "summary": [], "encrypted_content": name[0] * (256 * 1024)}


def message(text, phase="commentary"):
    return {"type": "message", "role": "assistant", "phase": phase,
            "content": [{"type": "output_text", "text": text}]}


USER = {"type": "message", "role": "user", "content": "first"}
NEXT = {"role": "user", "content": "continue"}
FINAL = message("answer", "final_answer")
TOOL = [{"type": "function_call", "call_id": "c1"}, {"type": "function_call_output", "call_id": "c1"}]


def request(*items):
    return wire({"model": "example", "stream": True, "input": [USER, *items], "tools": [], "store": False})


class CodexLegacyRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_old_opaque_run_removed_on_413_and_smaller_body_reused(self):
        for between in ([], [message("step 1")], [message("answer 1", "final_answer")]):
            with self.subTest(between=between):
                tail = [FINAL, NEXT, reasoning("valid"), *TOOL]
                payload = request(reasoning("a"), *between, reasoning("b"), *tail)
                compact = request(*between, *tail)
                client, attempts, delays = proxy(self, 413, 503)
                response = await client.post("/v1/responses", headers=headers(), content=payload)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(attempts), 3)
                self.assertEqual(delays, [1])
                for attempt, expected in zip(attempts, [payload, compact, compact]):
                    self.assertEqual(len(attempt.content), len(expected))
                    self.assertEqual(attempt.content, expected)
                    self.assertEqual(int(attempt.headers["content-length"]), len(expected))

    async def test_only_cache_a_completed_repair_by_thread_and_exact_opaque_content(self):
        client, attempts, _ = proxy(self, 413)
        old = [reasoning("a"), reasoning("b"), FINAL, NEXT]
        original = request(*old)
        await client.post("/v1/responses", headers=headers(), content=original)
        self.assertEqual(len(attempts), 2)
        for hdr, history, expected in [
            (headers(), old + [FINAL, NEXT], [FINAL, NEXT, FINAL, NEXT]),
            (headers("parallel"), old, old),
            (headers(), [reasoning("c"), *old[1:]], [reasoning("c"), *old[1:]]),
        ]:
            response = await client.post("/v1/responses", headers=hdr, content=request(*history))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(attempts[-1].content), len(request(*expected)))
            self.assertEqual(attempts[-1].content, request(*expected))
        self.assertEqual(len(attempts), 5)

    async def test_unconfirmed_repair_never_cached_or_repeated(self):
        for again in (413, TEXT + FAILED):
            client, attempts, _ = proxy(self, 413, again, max_attempts=-1, failover_enabled=True)
            body = request(reasoning("a"), reasoning("b"), FINAL, NEXT)
            response = await client.post("/v1/responses", headers=headers(), content=body)
            self.assertEqual(len(attempts), 2)
            if again == 413:
                self.assertEqual(response.json()["error"]["upstream_status"], 413)
            await client.post("/v1/responses", headers=headers(), content=body)
            self.assertEqual(len(attempts), 3)
            self.assertEqual(len(attempts[-1].content), len(body))

    async def test_ambiguous_and_unrelated_input_never_rewritten(self):
        a, b = reasoning("a"), reasoning("b")
        for items in ([a, FINAL, NEXT], [a, b], [a, b, *TOOL, NEXT], [a, NEXT, b, NEXT],
                      [a, {"role": "developer", "content": "different step"}, b, NEXT],
                      [a, message("part A"), message("part B"), b, NEXT],
                      [a, dict(b, summary=[{"text": "keep"}]), NEXT], [a, dict(b, content=[1]), NEXT],
                      [a, b, NEXT, {"type": "item_reference", "id": "a"}]):
            client, attempts, _ = proxy(self, 413)
            body = request(*items)
            response = await client.post("/v1/responses", headers=headers(), content=body)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0].content, body)
        body = request(a, b, FINAL, NEXT)
        for hdr, result, status in [({}, 413, 413), (headers(), 400, 400), (headers(), None, 200)]:
            client, attempts, _ = proxy(self, *([result] if result else []))
            response = await client.post("/v1/responses", headers=hdr, content=body)
            self.assertEqual(response.status_code, status)
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0].content, body)
