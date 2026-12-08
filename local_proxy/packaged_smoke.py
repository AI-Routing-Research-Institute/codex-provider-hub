"""Internal release check: real frozen startup and tray restart callback."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import sys
import threading
import time


def run_restart_smoke(database: Path, report: Path, *, child: bool, wait_pid: int | None) -> int:
    from local_proxy.application import launch_replacement_process, load_settings, run_application, smoke_test
    from local_proxy.client_sources import ClientSourceStore
    from local_proxy.runtime_process import restart_owner_pid
    from local_proxy.shared_settings import data_directory
    from local_proxy.startup import InstanceLock, wait_for_restart_parent

    if not getattr(sys, "frozen", False):
        raise RuntimeError("完整包重启烟测必须运行冻结程序")
    report = report.resolve()
    stage_path = report.with_suffix(".child.json" if child else ".parent.json")
    stage = {"pid": os.getpid(), "owner_pid": restart_owner_pid(),
             "bundle_dir": str(getattr(sys, "_MEIPASS", ""))}
    stage_path.write_text(json.dumps(stage), encoding="utf8")
    lock = None
    errors = []

    def finish(result):
        temporary = report.with_suffix(".tmp")
        temporary.write_text(json.dumps(result), encoding="utf8")
        temporary.replace(report)

    try:
        if child:
            if wait_pid is None:
                raise RuntimeError("重启烟测缺少旧进程PID")
            wait_for_restart_parent(wait_pid, timeout=10)
        smoke_test(database)
        source_path = data_directory() / "client-sources.json"
        source_store = ClientSourceStore(source_path)
        if child:
            items = source_store.list()
            if len(items) != 1 or source_store.copy_key(items[0]["id"]) != "fixture-packaged-client-key":
                raise RuntimeError("子实例无法读取父实例保存的加密Key")
        else:
            source_store.put({"name": "Smoke", "key": "fixture-packaged-client-key"})
        settings = load_settings()
        port = settings["port"]
        lock = InstanceLock(data_directory(), port)
        if not lock.acquire():
            raise RuntimeError("包烟测无法接管实例锁")
        stop_requested = threading.Event()

        class SmokeIcon:
            def update_menu(self):
                pass
            def stop(self):
                stop_requested.set()

        icon = SmokeIcon()
        drivers = []
        context = {"external_loop": True, "icon": icon, "stop_requested": stop_requested,
                   "release_instance": lock.release, "force_exit": lambda: os._exit(0)}

        def drive_menu():
            try:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                try:
                    connection.request("GET", "/healthz")
                    response = connection.getresponse()
                    body = json.loads(response.read())
                    if response.status != 200 or body.get("service") != "codex-provider-hub":
                        raise RuntimeError("完整包健康检查失败")
                finally:
                    connection.close()
                stage["health_ok"] = True
                stage["key_roundtrip_ok"] = True
                stage_path.write_text(json.dumps(stage), encoding="utf8")
                if child:
                    old = json.loads(report.with_suffix(".parent.json").read_text(encoding="utf8"))
                    independent = sys.platform != "win32" or old["bundle_dir"] != stage["bundle_dir"]
                    cleaned = sys.platform != "win32" or not Path(old["bundle_dir"]).exists()
                    if not independent or not cleaned:
                        raise RuntimeError("替代实例复用旧解压目录或旧目录未清理")
                    stage.update(independent_bundle=independent, old_bundle_cleaned=cleaned)
                    label = "退出本地中转"
                else:
                    label = "重启本地中转"
                next(item for item in icon.menu.items if item.text == label)(icon)
            except BaseException as exc:
                errors.append(str(exc))
                context.get("stop_server", lambda: None)()
                stop_requested.set()

        def mark(phase):
            if phase == "tray_ready":
                worker = threading.Thread(target=drive_menu, name="packaged-menu-smoke")
                drivers.append(worker)
                worker.start()

        def launch(**kwargs):
            launch_replacement_process(extra_args=("--smoke-test-restart-child", str(report),
                "--database", str(database.resolve())), **kwargs)

        context.update(mark=mark, begin_restart=time.time, launch_replacement=launch)
        result = run_application(database=database, port=port, open_browser=False, tray=True,
                                 shared_settings_data=settings, startup_context=context)
        for driver in drivers:
            driver.join(timeout=5)
        if result or errors:
            raise RuntimeError("; ".join(errors) or f"服务退出码{result}")
        if child:
            finish({"ok": True, **stage})
        return 0
    except BaseException as exc:
        finish({"ok": False, "error": str(exc), **stage})
        return 1
    finally:
        if lock is not None:
            lock.release()
