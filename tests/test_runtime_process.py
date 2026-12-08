import json
import os
import tempfile
from pathlib import Path
import sys
import unittest
from unittest import mock

from local_proxy import application
from local_proxy.runtime_process import independent_process_environment, restart_owner_pid


class FrozenProcessTests(unittest.TestCase):
    def test_independent_frozen_child_resets_bootloader_without_mutating_parent(self):
        parent = {"_PYI_APPLICATION_HOME_DIR": "old-runtime", "_PYI_PARENT_PROCESS_LEVEL": "1", "FIXTURE": "value"}
        with mock.patch.dict(os.environ, parent, clear=True), mock.patch.object(sys, "frozen", True, create=True):
            environment = independent_process_environment()
            self.assertEqual(environment["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            self.assertEqual(environment["FIXTURE"], "value")
            self.assertNotIn("PYINSTALLER_RESET_ENVIRONMENT", os.environ)
            with mock.patch.object(application.subprocess, "Popen") as popen:
                application.launch_replacement_process(restart_started_at=123, wait_pid=321)
            self.assertEqual(popen.call_args.kwargs["env"], environment)
            self.assertIn("--restart-parent-pid", popen.call_args.args[0])
            self.assertNotIn("--port", popen.call_args.args[0])

    def test_source_child_inherits_environment_without_resetting_python_workers(self):
        with mock.patch.dict(os.environ, {"FIXTURE": "source"}, clear=True), mock.patch.object(sys, "frozen", False, create=True):
            environment = independent_process_environment()
        self.assertEqual(environment, {"FIXTURE": "source"})

    def test_windows_onefile_waits_for_cleanup_supervisor_but_source_and_onedir_use_self(self):
        for frozen, platform, level, expected in ((True, "win32", "1", 42),
                (True, "win32", "0", 77), (True, "darwin", "1", 77),
                (False, "win32", "1", 77)):
            with self.subTest(frozen=frozen, platform=platform, level=level), \
                    mock.patch.object(sys, "frozen", frozen, create=True), \
                    mock.patch.object(sys, "platform", platform), \
                    mock.patch.dict(os.environ, {"_PYI_PARENT_PROCESS_LEVEL": level}), \
                    mock.patch.object(os, "getpid", return_value=77), \
                    mock.patch.object(os, "getppid", return_value=42):
                self.assertEqual(restart_owner_pid(), expected)

    def test_frozen_update_helpers_also_get_independent_runtime_environment(self):
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(application.subprocess, "Popen") as popen:
            application._spawn_detached(["fixture.exe"], Path.cwd())
        self.assertEqual(popen.call_args.kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")

    def test_startup_log_preserves_missing_module_for_remote_diagnosis(self):
        from local_proxy.startup import StartupTrace
        with tempfile.TemporaryDirectory() as directory:
            trace = StartupTrace(Path(directory))
            trace.mark("failed", error=ModuleNotFoundError("fixture", name="_cffi_backend"))
            row = json.loads(trace.path.read_text(encoding="utf8"))
        self.assertEqual(row["phase"], "failed")
        self.assertEqual(row["error_type"], "ModuleNotFoundError")
        self.assertEqual(row["missing_module"], "_cffi_backend")
