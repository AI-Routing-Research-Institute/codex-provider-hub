import contextlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from local_proxy import startup
from local_proxy.background_debug import BackgroundRequestDebugStore
from local_proxy.request_debug import RequestDebugStore


class StartupTests(unittest.TestCase):
    def test_light_entry_does_not_import_http_frameworks(self):
        result = subprocess.run([sys.executable, "-c", "import local_proxy.startup, local_proxy_app, sys; assert not any(x in sys.modules for x in ('fastapi','httpx','uvicorn','curl_cffi','local_proxy.application')); print('light')"], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_probe_checks_identity_bounds_payload_and_always_closes(self):
        for raw, status, expected in [(b'{"service":"codex-provider-hub"}', 200, True),
                                     (b'{"service":"other"}', 200, False),
                                     (b'{"service":"codex-provider-hub"}', 503, False),
                                     (b'[]', 200, False), (b'x' * 8193, 200, False)]:
            with self.subTest(status=status, raw=raw[:45]):
                connection = mock.Mock()
                connection.getresponse.return_value = mock.Mock(status=status)
                connection.getresponse.return_value.read.return_value = raw
                with mock.patch.object(startup.http.client, "HTTPConnection", return_value=connection) as factory:
                    self.assertEqual(startup.existing_proxy_url(17993) is not None, expected)
                factory.assert_called_once_with("127.0.0.1", 17993, timeout=0.15)
                connection.close.assert_called_once()
                connection.getresponse.return_value.read.assert_called_once_with(8193)

    def test_probe_timeout_is_handled_without_heavy_imports(self):
        connection = mock.Mock()
        connection.request.side_effect = TimeoutError()
        with mock.patch.object(startup.http.client, "HTTPConnection", return_value=connection):
            self.assertIsNone(startup.existing_proxy_url(17993))
        connection.close.assert_called_once()

    def test_process_guard_rejects_second_start_and_releases_after_close(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = startup.InstanceLock(root, 17993), startup.InstanceLock(root, 17993)
            self.assertTrue(first.acquire())
            try:
                self.assertFalse(second.acquire())
                script = "from pathlib import Path; from local_proxy.startup import InstanceLock; import sys; lock=InstanceLock(Path(sys.argv[1]),17993); print(int(lock.acquire())); lock.release()"
                result = subprocess.run([sys.executable, "-c", script, directory], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.stdout.strip(), "0", result.stderr)
            finally:
                first.release()
                first.release()
            self.assertTrue(second.acquire())
            second.release()

    def test_light_port_reader_matches_shared_legacy_and_explicit_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "shared-settings.json").write_text('{"port":19001}', encoding="utf8")
            self.assertEqual(startup._startup_port(root, None), 19001)
            self.assertEqual(startup._startup_port(root, 19002), 19002)
            (root / "shared-settings.json").write_text('{"port":true}', encoding="utf8")
            self.assertEqual(startup._startup_port(root, None), 17890)
            (root / "shared-settings.json").unlink()
            (root / "settings.json").write_text('{"port":19003}', encoding="utf8")
            self.assertEqual(startup._startup_port(root, None), 19003)
            with self.assertRaises(ValueError):
                startup._startup_port(root, 70000)

    def test_existing_service_and_duplicate_start_do_not_create_tray(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(startup.Path, "home", return_value=Path(directory)):
            with mock.patch.object(startup, "existing_proxy_url", return_value="http://127.0.0.1:17890/control/codex/"), mock.patch.object(startup, "_run_early_tray") as tray:
                self.assertEqual(startup.main(["--tray", "--no-browser"]), 0)
                tray.assert_not_called()
            held = startup.InstanceLock(Path(directory) / ".codex-local-proxy", 17890)
            self.assertTrue(held.acquire())
            try:
                with mock.patch.object(startup, "existing_proxy_url") as probe, mock.patch.object(startup, "_run_early_tray") as tray:
                    self.assertEqual(startup.main(["--tray", "--no-browser"]), 0)
                    probe.assert_not_called()
                    tray.assert_not_called()
            finally:
                held.release()

    def test_tray_visible_before_application_initialization_and_failure_stays_visible(self):
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as directory:
                observations = []
                icons = []

                class Icon:
                    def __init__(self, name, image, title, menu):
                        self.title, self.menu, self.visible = title, menu, False
                        self.closed = threading.Event()
                        icons.append(self)
                    def run(self, setup):
                        setup(self)
                        self.closed.wait(2)
                    def stop(self):
                        self.closed.set()
                    def update_menu(self):
                        if "启动失败" in self.title:
                            observations.append("failure_visible")
                            self.stop()

                def application_main(argv, *, startup_context):
                    self.assertTrue(icons[0].visible)
                    observations.append("initialization")
                    if fail:
                        startup_context["failed"]("fixture error")
                        return 1
                    startup_context["ready"] = True
                    observations.append("ready")
                    icons[0].stop()
                    return 0

                root = Path(directory)
                trace = startup.StartupTrace(root)
                lock = startup.InstanceLock(root, 17993)
                fake_pystray = SimpleNamespace(Icon=Icon, Menu=lambda *items: items, MenuItem=lambda *args, **kwargs: (args, kwargs))
                with mock.patch.dict(sys.modules, {"pystray": fake_pystray, "local_proxy.application": SimpleNamespace(main=application_main)}), mock.patch("local_proxy.tray_icon.create_app_icon", return_value=object()):
                    self.assertEqual(startup._run_early_tray(["--tray"], root, lock, trace), int(fail))
                phases = [json.loads(line)["phase"] for line in trace.path.read_text().splitlines()]
                self.assertLess(phases.index("tray_visible"), phases.index("application_imported"))
                self.assertEqual(observations, ["initialization", "failure_visible" if fail else "ready"])

    def test_early_exit_cancels_initialization_and_signals_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            observed = {}
            class Icon:
                def __init__(self, *args, **kwargs): self.visible = False
                def run(self, setup): setup(self)
                def stop(self): pass
                def update_menu(self): pass
            def main(argv, *, startup_context):
                observed["context"] = startup_context
                startup_context["cancelled"].wait(2)
                return 0
            fake = SimpleNamespace(Icon=Icon, Menu=lambda *args: args, MenuItem=lambda *args, **kwargs: None)
            root = Path(directory)
            with mock.patch.dict(sys.modules, {"pystray": fake, "local_proxy.application": SimpleNamespace(main=main)}), mock.patch("local_proxy.tray_icon.create_app_icon", return_value=object()):
                self.assertEqual(startup._run_early_tray(["--tray"], root, startup.InstanceLock(root, 17993), startup.StartupTrace(root)), 0)
            if "context" in observed:
                self.assertTrue(observed["context"]["cancelled"].is_set())
                self.assertTrue(observed["context"]["loop_exited"].is_set())

    def test_restart_releases_instance_only_after_server_stops(self):
        from local_proxy import application
        order = []
        server = mock.Mock()
        server.start.side_effect = lambda: order.append("start")
        server.stop.side_effect = lambda: order.append("stop")
        context = {"release_instance": lambda: order.append("release")}
        with mock.patch.object(application, "_run_tray", return_value=True), mock.patch.object(application, "launch_replacement_process", side_effect=lambda: order.append("launch")):
            result = application.run_local_proxy_server(server, codex_control_url="http://127.0.0.1:19000/control/codex/", claude_control_url="http://127.0.0.1:19000/control/claude/", open_browser=False, tray=True, tray_holder=context)
        self.assertEqual(result, 0)
        self.assertEqual(order, ["start", "stop", "release", "launch"])


class LazyDebugTests(unittest.TestCase):
    def test_unused_store_and_metadata_lookup_never_initialize_or_create_files(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(RequestDebugStore, "_initialize") as initialize:
            store = BackgroundRequestDebugStore(Path(directory) / "debug.db")
            self.assertEqual(store.session_context_at("thread", 1, "model"), {})
            self.assertEqual(store.list(), [])
            self.assertIsNone(store.get("absent"))
            store.close()
            initialize.assert_not_called()
            self.assertFalse(store.path.exists())

    def test_existing_disabled_log_is_not_opened_and_slow_first_init_is_off_thread(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "old-debug.db"
            path.write_bytes(b"untouched old file")
            with mock.patch.object(RequestDebugStore, "_connect", side_effect=AssertionError("must remain unopened")):
                store = BackgroundRequestDebugStore(path)
                store.close()
            self.assertEqual(path.read_bytes(), b"untouched old file")
        with tempfile.TemporaryDirectory() as directory:
            entered, released = threading.Event(), threading.Event()
            original = RequestDebugStore._initialize
            def initialize(store):
                entered.set()
                if not released.wait(3):
                    raise TimeoutError("fixture did not release initialization")
                return original(store)
            with mock.patch.object(RequestDebugStore, "_initialize", initialize):
                store = BackgroundRequestDebugStore(Path(directory) / "debug.db")
                try:
                    store.start_request(run_id=store.run_id, request_id=1, started_at=1,
                        method="POST", path="/v1/responses", query="", thread_id=None, session_name="fixture", headers={})
                    self.assertTrue(entered.wait(2))
                    self.assertFalse(released.is_set())
                    self.assertGreater(store.status()["pending_events"], 0)
                finally:
                    released.set()
                    store.drain()
                    store.close()

    def test_first_write_initializes_once_on_background_thread(self):
        with tempfile.TemporaryDirectory() as directory:
            original = RequestDebugStore._initialize
            threads = []
            def initialize(store):
                threads.append(threading.current_thread().name)
                return original(store)
            with mock.patch.object(RequestDebugStore, "_initialize", initialize):
                store = BackgroundRequestDebugStore(Path(directory) / "debug.db")
                for index in range(3):
                    session = store.start_request(run_id=store.run_id, request_id=index, started_at=index,
                        method="POST", path="/v1/responses", query="", thread_id=None, session_name="fixture", headers={})
                    session.finish(state="succeeded")
                store.drain()
                self.assertEqual(len(store.list()), 3)
                store.close()
            self.assertEqual(threads, ["proxy-debug-writer"])

    def test_retention_uses_covering_indexes_and_keeps_capacity_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RequestDebugStore(Path(directory) / "debug.db")
            with contextlib.closing(sqlite3.connect(store.path)) as connection:
                plan = " ".join(row[-1] for row in connection.execute("EXPLAIN QUERY PLAN SELECT request_key,SUM(body_bytes+response_bytes+forwarded_bytes) FROM debug_attempts INDEXED BY debug_attempts_retention_meta GROUP BY request_key"))
            self.assertIn("COVERING INDEX debug_attempts_retention_meta", plan)
