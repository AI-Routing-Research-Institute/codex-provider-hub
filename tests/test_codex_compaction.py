import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from local_proxy.codex_compaction import compaction_threshold, is_compaction_request
from local_proxy.protocols.responses_compaction import CompactionSignal


class CodexThresholdTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"CODEX_HOME": directory}))
        self.config = Path(directory) / "config.toml"

    def test_offline_catalog_uses_original_model_longest_prefix_and_fallback(self):
        for model, expected in (
            ("gpt-5.4", 244800),
            ("gpt-6.2-sol", 450000),
            ("provider_one/gpt-6.2-sol-2026", 450000),
            ("gpt-daybreak-red-latest", 334800),
            ("gpt-oss-20b", 115200),
            ("unknown", 244800),
        ):
            with self.subTest(model=model):
                self.assertEqual(compaction_threshold(model), expected)
        self.config.write_text("model_context_window = 900_000", encoding="utf8")
        self.assertEqual(compaction_threshold("gpt-5.4"), 810000)
        self.assertEqual(compaction_threshold("gpt-5.4-mini-latest"), 244800)
        self.assertEqual(compaction_threshold("gpt-6.2-sol"), 784800)

    def test_live_config_precedes_catalog_and_is_bounded_by_the_window(self):
        for content, expected in (
            ("model_auto_compact_token_limit = 82", 82),
            ("model_context_window = 100", 90),
            ("model_context_window = 101\nmodel_auto_compact_token_limit = 95", 90),
            ("model_context_window = 100\nmodel_auto_compact_token_limit = 80", 80),
            ("model_context_window = 400_000\nmodel_auto_compact_token_limit = 380_000", 360000),
            ("model_context_window = 100\nmodel_auto_compact_token_limit_scope = 'body_after_prefix'", 95),
        ):
            with self.subTest(content=content):
                self.config.write_text(content, encoding="utf-8-sig")
                self.assertEqual(compaction_threshold("gpt-5.4"), expected)
        self.config.unlink()
        self.assertEqual(compaction_threshold("gpt-5.4"), 244800)

    def test_unreadable_or_bad_config_and_disabled_overrides(self):
        for bad in (b"\xff", b"broken = [", b"model_auto_compact_token_limit = 0",
                    b"model_context_window = -1", b"model_auto_compact_token_limit = true",
                    b"model_context_window = '100'", b"model_context_window = 1.1"):
            self.config.write_bytes(bad)
            self.assertEqual(compaction_threshold("gpt-6.2-sol"), 450000)
        self.config.unlink()
        self.config.mkdir()
        self.assertEqual(compaction_threshold("gpt-6.2-sol"), 450000)
        with mock.patch("local_proxy.codex_compaction._catalog", side_effect=FileNotFoundError):
            self.assertIsNone(compaction_threshold("unknown"))

    def test_budget_buffer_only_when_enabled_and_never_beyond_usable_window(self):
        self.config.write_text("[features]\ntoken_budget = true", encoding="utf8")
        self.assertEqual(compaction_threshold("gpt-6.2-sol"), 466384)
        self.assertEqual(compaction_threshold("gpt-5.4"), 244800)
        self.assertEqual(compaction_threshold("gpt-6-astra"), 258400)
        for enabled, expected in (("true", 87), ("false", 80)):
            self.config.write_text(
                "model_context_window = 100\nmodel_auto_compact_token_limit = 80\n"
                f"[features.token_budget]\nenabled = {enabled}\n"
                "auto_compact_fallback_prompt = 'compact'\nauto_compact_fallback_buffer_tokens = 7",
                encoding="utf8",
            )
            self.assertEqual(compaction_threshold("gpt-6.2-sol"), expected)

    def test_compaction_markers(self):
        kind = {"request_kind": "compaction"}
        self.assertTrue(is_compaction_request(kind, {}))
        self.assertTrue(is_compaction_request({}, kind))
        self.assertTrue(is_compaction_request({}, {"client_metadata": kind}))
        self.assertTrue(is_compaction_request({}, {"client_metadata": {"X-Codex-Turn-Metadata": json.dumps(kind)}}))
        for value in (None, "compaction", [], {"request_kind": "turn"}, {"x-codex-turn-metadata": "bad"}):
            self.assertFalse(is_compaction_request({}, {"client_metadata": value}))


class CompactionSignalTests(unittest.TestCase):
    event = b'data: {"type":"response.completed","response":{"usage":{"total_tokens":12}}}'
    updated = event.replace(b":12", b":90")

    def rewrite(self, *chunks, sse=True, max_bytes=4096):
        signal = CompactionSignal(90, sse=sse, max_bytes=max_bytes)
        result = b"".join(signal.feed(chunk) for chunk in chunks)
        result += signal.feed(b"", final=True)
        self.assertFalse(signal.pending)
        return result

    def test_sse_keeps_other_events_and_delimiters_at_every_split(self):
        for newline in (b"\n", b"\r\n", b"\r"):
            with self.subTest(newline=newline):
                prefix = newline.join([
                    b": ping", b"", b'data: {"type":"response.output_text.delta","delta":"total_tokens"}',
                    b"", b"id: 10", b"event: response.completed", b"",
                ])
                suffix = newline.join([b"", b"", b"data: [DONE]", b"", b""])
                source = prefix + self.event + suffix
                expected = prefix + self.updated + suffix
                self.assertEqual(self.rewrite(*(source[i:i + 1] for i in range(len(source)))), expected)
                for split in range(len(source) + 1):
                    self.assertEqual(self.rewrite(source[:split], source[split:]), expected, split)

    def test_multiple_data_lines_with_event_name_and_no_trailing_separator(self):
        source = (b'id: 42\r\nevent: response.completed\r\ndata: {"response":\r\n'
                  b'data: {"usage":{"total_tokens":12}}}\r\n: keep')
        self.assertEqual(self.rewrite(source), (
            b'id: 42\r\nevent: response.completed\r\ndata: {"response":{"usage":{"total_tokens":90}}}\r\n: keep'
        ))
        self.assertEqual(self.rewrite(self.event), self.updated)

    def test_successful_json_changes_only_total_and_preserves_nested_data(self):
        original = {"object": "response", "status": "completed", "error": None,
                    "output": [{"text": '原文 "total_tokens":12'}],
                    "usage": {"input_tokens": 9, "output_tokens": 3, "total_tokens": 12}}
        body = json.dumps(original, ensure_ascii=False).encode()
        expected = {**original, "usage": {**original["usage"], "total_tokens": 90}}
        self.assertEqual(json.loads(self.rewrite(body[:19], body[19:], sse=False)), expected)
        event_body = self.event.removeprefix(b"data: ")
        self.assertEqual(self.rewrite(event_body, sse=False), self.updated.removeprefix(b"data: "))

    def test_invalid_incomplete_failed_or_already_high_usage_remains_byte_exact(self):
        for raw in (
            b"not json", b'{"usage":{"total_tokens":1}', b"[]", b'{"status":"completed"}',
            b'{"usage":{"input_tokens":2}}', b'{"usage":null}', b'{"usage":{"total_tokens":true}}',
            b'{"object":"response.compaction","usage":{"total_tokens":2}}',
            b'{"status":"incomplete","usage":{"total_tokens":2}}',
            b'{"error":{"message":"failed"},"usage":{"total_tokens":2}}',
            b'{"usage":{"total_tokens":-1}}', b'{"usage":{"total_tokens":"8"}}',
            b'{"usage":{"total_tokens": 90}}', b'{"usage":{"total_tokens": 91}}',
        ):
            with self.subTest(raw=raw):
                self.assertEqual(self.rewrite(raw, sse=False), raw)
                event = b'data: {"type":"response.completed","response":' + raw + b"}\n\n"
                self.assertEqual(self.rewrite(event), event)
        for name in (b"response.incomplete", b"response.failed", b"error", b"response.created"):
            event = self.event.replace(b"response.completed", name) + b"\n\n"
            self.assertEqual(self.rewrite(event), event)
        for name in (b"error", b"response.failed", b"response.incomplete"):
            event = b"event: " + name + b"\n" + self.event + b"\n\n"
            self.assertEqual(self.rewrite(event), event)

    def test_complete_frames_are_sent_immediately_and_large_payloads_pass_through(self):
        signal = CompactionSignal(90, sse=True, max_bytes=128)
        early = b": ping\n\ndata: {}\n\n"
        self.assertEqual(signal.feed(early + self.event[:10]), early)
        self.assertEqual(signal.feed(self.event[10:] + b"\n\n"), self.updated + b"\n\n")
        for sse in (True, False):
            data = self.event if sse else self.event.removeprefix(b"data: ")
            self.assertEqual(self.rewrite(data[:40], data[40:], sse=sse, max_bytes=32), data)

    def test_oversized_sse_event_does_not_disable_a_later_completion(self):
        large = b"data: " + b"x" * 500
        for separator in (b"\n\n", b"\r\n\r\n", b"\r\r"):
            source = large + separator + self.event + separator
            expected = large + separator + self.updated + separator
            for split in range(len(large) - 4, len(large) + len(separator) + 4):
                self.assertEqual(self.rewrite(source[:split], source[split:], max_bytes=128), expected)


if __name__ == "__main__":
    unittest.main()
