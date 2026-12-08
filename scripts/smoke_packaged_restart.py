"""Run the shipped executable in an isolated home and verify its own restart."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.create_local_proxy_smoke_db import create_database


def verify(executable: Path, timeout: float = 45.0):
    build = ROOT / ".build"
    build.mkdir(exist_ok=True)
    fixture = Path(tempfile.mkdtemp(prefix="packaged-restart-", dir=build))
    data = fixture / ".codex-local-proxy"
    data.mkdir()
    database = fixture / "providers.db"
    create_database(database)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    (data / "shared-settings.json").write_text(json.dumps({
        "port": port, "database_path": str(database), "lan_access_enabled": False,
    }), encoding="utf8")
    temporary = fixture / "temp"
    temporary.mkdir()
    environment = os.environ.copy()
    for name in tuple(environment):
        if name.startswith("_PYI_") or name == "_MEIPASS2":
            environment.pop(name)
    environment.update(HOME=str(fixture), USERPROFILE=str(fixture),
        LOCALAPPDATA=str(fixture / "AppData"), CODEX_HOME=str(fixture / ".codex"),
        TEMP=str(temporary), TMP=str(temporary), TMPDIR=str(temporary),
        PYINSTALLER_RESET_ENVIRONMENT="1")
    report = fixture / "result.json"
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    process = subprocess.Popen([str(executable.resolve()), "--smoke-test-restart", str(report),
        "--database", str(database)], cwd=fixture, env=environment, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
    try:
        deadline = time.monotonic() + timeout
        while not report.exists():
            if time.monotonic() >= deadline:
                raise RuntimeError(f"完整包启动/重启超时；证据目录：{fixture}")
            if process.poll() not in (None, 0):
                raise RuntimeError(f"包父进程失败({process.returncode})；证据目录：{fixture}")
            time.sleep(.05)
        result = json.loads(report.read_text(encoding="utf8"))
        if not result.get("ok"):
            raise RuntimeError(f"完整包重启失败：{result}；证据目录：{fixture}")
        if process.wait(timeout=10) != 0:
            raise RuntimeError("包父进程未正常退出")
        # The child writes the report after normal service cleanup, immediately
        # before interpreter shutdown; wait for its onefile supervisor as well.
        from local_proxy.startup import wait_for_restart_parent
        wait_for_restart_parent(result["owner_pid"], timeout=10)
        if os.name == "nt" and Path(result["bundle_dir"]).exists():
            raise RuntimeError("退出后子实例解压目录未清理")
        required = ("health_ok", "key_roundtrip_ok", "independent_bundle", "old_bundle_cleaned")
        if not all(result.get(name) for name in required):
            raise RuntimeError(f"完整包验收字段缺失：{result}")
        print(json.dumps({"ok": True, "check": "frozen-cold-start-and-tray-restart",
            "evidence_directory": str(fixture), **{k: result[k] for k in required}}, ensure_ascii=False))
    finally:
        if process.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", type=Path, required=True)
    args = parser.parse_args()
    verify(args.executable)
