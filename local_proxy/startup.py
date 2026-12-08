"""Tray-first bootstrap. Keep HTTP frameworks and profile imports off this path."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import sys
import threading
import time


def existing_proxy_url(port: int, *, service_name: str = "codex-provider-hub") -> str | None:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=0.15)
    try:
        connection.request("GET", "/healthz", headers={"Connection": "close"})
        response = connection.getresponse()
        raw = response.read(8193)
        if response.status == 200 and len(raw) <= 8192 and json.loads(raw).get("service") == service_name:
            return f"http://127.0.0.1:{port}/control/codex/"
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        pass
    finally:
        connection.close()
    return None


class InstanceLock:
    """A per-user/port lifetime guard, including the service's starting phase."""

    def __init__(self, root: Path, port: int):
        self.path = root / f"startup-{port}.lock"
        self.name = "Local\\CodexLocalProxy-" + hashlib.sha256(f"{root.resolve()}:{port}".encode()).hexdigest()[:32]
        self.handle = None
        self.stream = None
        self._guard = threading.Lock()

    def acquire(self) -> bool:
        if os.name == "nt":
            import ctypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
            kernel.CreateMutexW.restype = ctypes.c_void_p
            kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
            kernel.CloseHandle.restype = ctypes.c_int
            handle = kernel.CreateMutexW(None, False, self.name)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            if ctypes.get_last_error() == 183:
                kernel.CloseHandle(handle)
                return False
            self.handle, self._kernel = handle, kernel
        else:
            import fcntl
            self.path.parent.mkdir(parents=True, exist_ok=True)
            stream = self.path.open("a+b")
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                stream.close()
                return False
            self.stream = stream
        return True

    def release(self):
        with self._guard:
            if self.handle is not None:
                self._kernel.CloseHandle(self.handle)
                self.handle = None
            if self.stream is not None:
                self.stream.close()
                self.stream = None


class StartupTrace:
    def __init__(self, root: Path, restart_started_at: float | None = None):
        self.restart_started_at = restart_started_at if restart_started_at is not None and math.isfinite(restart_started_at) else None
        self.path = root / "logs" / "startup.log"
        self.started = time.perf_counter()
        self._lock = threading.Lock()

    def mark(self, phase: str, *, error: BaseException | None = None):
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.exists() and self.path.stat().st_size > 256 * 1024:
                    self.path.replace(self.path.with_suffix(".log.1"))
                with self.path.open("a", encoding="utf-8") as stream:
                    payload = {"pid": os.getpid(), "phase": phase, "timestamp": round(time.time() * 1000),
                        "elapsed_ms": round((time.perf_counter() - self.started) * 1000, 1)}
                    if phase == "entry" and getattr(sys, "frozen", False):
                        from local_proxy.runtime_process import restart_owner_pid
                        payload["runtime_directory"] = str(getattr(sys, "_MEIPASS", ""))
                        payload["runtime_owner_pid"] = restart_owner_pid()
                    if error is not None:
                        payload["error_type"] = type(error).__name__
                        if isinstance(error, ImportError):
                            payload["missing_module"] = error.name
                    if self.restart_started_at is not None:
                        payload["restart_started_at"] = self.restart_started_at
                        payload["restart_elapsed_ms"] = round((time.time() - self.restart_started_at) * 1000, 1)
                    stream.write(json.dumps(payload) + "\n")
        except OSError:
            pass

    def begin_restart(self):
        self.restart_started_at = time.time()
        self.mark("restart_clicked")
        return self.restart_started_at


def wait_for_restart_parent(pid: int, timeout: float = 3.0):
    """The replacement must not touch user databases until its owner has exited."""
    if pid <= 0 or pid == os.getpid():
        raise ValueError("无效的重启交接进程")
    if os.name == "nt":
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            if ctypes.get_last_error() == 87:
                return
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if kernel.WaitForSingleObject(handle, int(timeout * 1000)) != 0:
                raise RuntimeError("旧中转进程未结束，已停止重启交接")
        finally:
            kernel.CloseHandle(handle)
    else:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.02)
        raise RuntimeError("旧中转进程未结束，已停止重启交接")


def _startup_port(root: Path, explicit: int | None) -> int:
    if explicit is not None:
        if not 1 <= explicit <= 65535:
            raise ValueError("端口必须在 1 到 65535 之间")
        return explicit
    def read(path):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}
    shared = root / "shared-settings.json"
    if shared.exists():
        payload = read(shared)
    else:
        legacy = root / "settings.json"
        if not legacy.is_file():
            legacy = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".config"))) / "CodexLocalProxy" / "settings.json"
        payload = {**read(Path.home() / ".claude-local-proxy" / "settings.json"), **read(legacy)}
    value = payload.get("port")
    return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535 else 17890


def _show_error(message: str):
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "本地中转启动失败", 0x10)
    elif sys.stderr is not None:
        print(message, file=sys.stderr)


def _run_early_tray(argv: list[str], root: Path, lock: InstanceLock, trace: StartupTrace) -> int:
    import pystray
    from local_proxy.tray_icon import create_app_icon

    cancelled, loop_exited, stop_requested = threading.Event(), threading.Event(), threading.Event()
    result = {"code": 0}
    context = {"external_loop": True, "cancelled": cancelled, "loop_exited": loop_exited,
               "release_instance": lock.release, "mark": trace.mark, "begin_restart": trace.begin_restart,
               "stop_requested": stop_requested, "force_exit": lambda: os._exit(0)}

    def stop(icon=None, item=None):
        cancelled.set()
        context.get("stop_server", lambda: None)()
        icon = context.get("icon")
        if icon is not None:
            icon.stop()

    def failed(message):
        result["code"] = 1
        context["failure_reported"] = True
        trace.mark("failed", error=message if isinstance(message, BaseException) else None)
        if cancelled.is_set():
            return
        icon = context["icon"]
        icon.title = "模型路由服务：启动失败"
        icon.menu = pystray.Menu(
            pystray.MenuItem("启动失败：查看原因", lambda *_: _show_error(str(message))),
            pystray.MenuItem("退出本地中转", stop))
        icon.update_menu()

    context["failed"] = failed
    icon = pystray.Icon("codex-local-proxy", create_app_icon(), "模型路由服务：正在启动",
        menu=pystray.Menu(pystray.MenuItem("正在启动…", lambda *_: None, enabled=False),
                         pystray.MenuItem("退出本地中转", stop)))
    context["icon"] = icon

    def initialize():
        try:
            from local_proxy.application import main as application_main
            trace.mark("application_imported")
            if cancelled.is_set():
                return
            result["code"] = application_main(argv, startup_context=context)
            if result["code"] and not context.get("ready"):
                if not context.get("failure_reported"):
                    failed("初始化未完成，请查看启动日志")
            elif not context.get("ready"):
                icon.stop()
        except BaseException as exc:
            failed(exc)

    worker = threading.Thread(target=initialize, name="local-proxy-startup")

    def setup(tray):
        tray.visible = True
        trace.mark("tray_visible")
        worker.start()

    try:
        icon.run(setup=setup)
    finally:
        cancelled.set()
        loop_exited.set()
        stop_requested.set()
        context.get("stop_server", lambda: None)()
        if worker.ident is not None:
            worker.join()
    return result["code"]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    special = {"--version", "--smoke-test-restart", "--smoke-test-restart-child", "--smoke-test", "--write-icon", "--finalize-update", "-h", "--help"}
    if any(arg in special for arg in args) or not ("--tray" in args or getattr(sys, "frozen", False)):
        from local_proxy.application import main as application_main
        return application_main(args)
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--port", type=int)
    parser.add_argument("--database")
    parser.add_argument("--tray", action="store_true")
    parser.add_argument("--restart-started-at", type=float)
    parser.add_argument("--restart-parent-pid", type=int)
    browser = parser.add_mutually_exclusive_group()
    browser.add_argument("--open-browser", action="store_true")
    browser.add_argument("--no-browser", action="store_true")
    options, unknown = parser.parse_known_args(args)
    if unknown:
        from local_proxy.application import main as application_main
        return application_main(args)
    root = Path.home() / ".codex-local-proxy"
    trace = StartupTrace(root, options.restart_started_at)
    trace.mark("entry")
    lock = None
    try:
        if options.restart_parent_pid is not None:
            wait_for_restart_parent(options.restart_parent_pid)
            trace.mark("previous_process_exited")
        port = _startup_port(root, options.port)
        lock = InstanceLock(root, port)
        if not lock.acquire():
            trace.mark("instance_starting_or_running")
            if options.open_browser:
                existing = existing_proxy_url(port)
                if existing is not None:
                    import webbrowser
                    webbrowser.open(existing)
                    webbrowser.open(f"http://127.0.0.1:{port}/control/claude/")
            return 0
        existing = existing_proxy_url(port)
        trace.mark("instance_probe_complete")
        if existing is not None:
            trace.mark("existing_instance")
            if options.open_browser:
                import webbrowser
                webbrowser.open(existing)
                webbrowser.open(f"http://127.0.0.1:{port}/control/claude/")
            return 0
        # Pin the probed port so a legacy settings migration cannot change lock identity.
        if options.port is None:
            args.extend(("--port", str(port)))
        return _run_early_tray(args, root, lock, trace)
    except Exception as exc:
        trace.mark("failed", error=exc)
        _show_error(str(exc))
        return 1
    finally:
        if lock is not None:
            lock.release()
