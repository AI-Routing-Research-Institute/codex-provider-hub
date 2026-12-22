"""Shared client labels, hashed authentication and encrypted local key copies."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from fastapi import Request
from starlette.responses import JSONResponse


class ClientSourceStore:
    def __init__(self, path: Path | None = None):
        self.path = path
        self._lock = threading.RLock()
        self._items: dict[str, dict] = {}
        self._cipher_instance = None
        if path is not None and path.exists():
            # A broken registry must fail closed, never silently drop identities.
            rows = json.loads(path.read_text(encoding="utf8"))
            if not isinstance(rows, list):
                raise ValueError("调用来源配置损坏")
            for row in rows:
                if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                        or not isinstance(row.get("key_hash"), str)
                        or not re.fullmatch(r"[0-9a-f]{32}", row["id"])
                        or not re.fullmatch(r"[0-9a-f]{64}", row["key_hash"])
                        or type(row.get("enabled")) is not bool):
                    raise ValueError("调用来源配置损坏")
                self._validate_name(row.get("name"))
                if row["id"] in self._items or any(x["key_hash"] == row["key_hash"] for x in self._items.values()):
                    raise ValueError("调用来源配置包含重复记录")
                self._items[row["id"]] = {k: row[k] for k in ("id", "name", "key_hash", "enabled")}
                encrypted = row.get("encrypted_key")
                if encrypted is not None:
                    if not isinstance(encrypted, str) or len(encrypted) > 2048:
                        raise ValueError("调用来源密文损坏")
                    self._items[row["id"]]["encrypted_key"] = encrypted

    def _cipher(self, *, create=False):
        from cryptography.fernet import Fernet

        if self._cipher_instance is not None:
            return self._cipher_instance
        if self.path is None:
            key = Fernet.generate_key()
        else:
            key_path = self.path.with_suffix(".key")
            if create and not key_path.exists():
                key_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with key_path.open("xb") as stream:
                        key_path.chmod(0o600)
                        stream.write(Fernet.generate_key())
                except FileExistsError:
                    pass
            key = key_path.read_bytes()
        self._cipher_instance = Fernet(key)
        return self._cipher_instance

    def copy_key(self, source_id):
        from cryptography.fernet import InvalidToken

        with self._lock:
            item = self._items.get(source_id)
            if item is None:
                raise KeyError(source_id)
            if not item.get("encrypted_key"):
                raise ValueError("旧记录未保留 Key，请编辑并填回原 Key 补存，或生成新 Key 替换")
            try:
                plaintext = self._cipher().decrypt(item["encrypted_key"].encode("ascii")).decode("ascii")
                stored_id, _, key = plaintext.partition("\n")
                if stored_id != source_id or not hmac.compare_digest(self._digest(key), item["key_hash"]):
                    raise ValueError("Key 不匹配")
                return key
            except (InvalidToken, OSError, ValueError, UnicodeError):
                raise ValueError("无法读取已存 Key，请恢复本地加密文件，或重新填入 Key 保存") from None

    @staticmethod
    def _validate_name(value):
        if (not isinstance(value, str) or not value.strip() or len(value.strip()) > 80
                or any(ord(c) < 32 or ord(c) == 127 for c in value)):
            raise ValueError("应用名称须为 1 至 80 个字符且不含控制字符")
        return value.strip()

    @staticmethod
    def _digest(key):
        if not isinstance(key, str) or not 16 <= len(key) <= 512 or any(not 33 <= ord(c) <= 126 for c in key):
            raise ValueError("Key 须为 16 至 512 个非空白 ASCII 字符")
        return hashlib.sha256(key.encode("ascii")).hexdigest()

    @staticmethod
    def _public(item):
        return {"id": item["id"], "name": item["name"], "enabled": item["enabled"],
                "fingerprint": item["key_hash"][:12], "key_available": bool(item.get("encrypted_key"))}

    def list(self):
        return [self._public(item) for item in self._items.values()]

    def _save(self, items):
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(list(items.values()), ensure_ascii=False, indent=2), encoding="utf8")
            temporary.chmod(0o600)
            temporary.replace(self.path)
        self._items = items

    def put(self, payload, source_id=None):
        if not isinstance(payload, dict):
            raise ValueError("调用来源须为对象")
        name = self._validate_name(payload.get("name"))
        enabled = payload.get("enabled", True)
        if type(enabled) is not bool:
            raise ValueError("启用状态必须是布尔值")
        with self._lock:
            previous = self._items.get(source_id)
            if source_id is not None and previous is None:
                raise KeyError(source_id)
            key = payload.get("key")
            digest = previous["key_hash"] if previous and key in (None, "") else self._digest(key)
            if any(item["id"] != source_id and hmac.compare_digest(item["key_hash"], digest) for item in self._items.values()):
                raise ValueError("该 Key 已分配给其他应用")
            if previous is None and len(self._items) >= 1000:
                raise ValueError("调用来源最多 1000 条")
            item = {"id": source_id or uuid.uuid4().hex, "name": name, "enabled": enabled, "key_hash": digest}
            if key not in (None, ""):
                item["encrypted_key"] = self._cipher(create=True).encrypt((item["id"] + "\n" + key).encode("ascii")).decode("ascii")
            elif previous and previous.get("encrypted_key"):
                item["encrypted_key"] = previous["encrypted_key"]
            self._save({**self._items, item["id"]: item})
            return self._public(item)

    def delete(self, source_id):
        with self._lock:
            if source_id not in self._items:
                raise KeyError(source_id)
            self._save({k: v for k, v in self._items.items() if k != source_id})

    def match(self, key):
        try:
            digest = self._digest(key)
        except ValueError:
            return None
        # Writers replace the entire immutable snapshot after saving. Reads
        # never wait on a filesystem write from the ASGI event loop.
        for item in self._items.values():
            if hmac.compare_digest(item["key_hash"], digest) and item["enabled"]:
                return {"source_id": item["id"], "source_name": item["name"]}
        return None


def source_usage_snapshot(usage_stores, *, now=None):
    end_at = time.time() if now is None else float(now)
    totals, seen = {}, set()
    for usage_store in usage_stores:
        if usage_store is None:
            continue
        identity = usage_store.path.resolve()
        if identity in seen:
            continue
        seen.add(identity)
        for source_id, usage in usage_store.source_usage().items():
            total = totals.setdefault(source_id, {"request_count": 0, "input_tokens": 0, "output_tokens": 0,
                                                  "total_tokens": 0, "last_requested_at": None, "token_trend": [0] * 12})
            for field in ("request_count", "input_tokens", "output_tokens", "total_tokens"):
                total[field] += usage[field]
            total["last_requested_at"] = max(total["last_requested_at"] or 0, usage["last_requested_at"] or 0) or None
        for source_id, buckets in usage_store.source_usage_trend(end_at=end_at).items():
            if source_id in totals:
                totals[source_id]["token_trend"] = [a + b for a, b in zip(totals[source_id]["token_trend"], buckets)]
    return totals


def register_source_routes(app, prefix, store, usage_stores=(), on_deleted=None):
    @app.get(prefix + "/api/client-sources")
    async def list_sources():
        headers = {"Cache-Control": "no-store"}
        end_at = time.time()
        available = any(current is not None for current in usage_stores)
        try:
            usage = await asyncio.to_thread(source_usage_snapshot, usage_stores, now=end_at)
        except (OSError, sqlite3.Error):
            return JSONResponse({"detail": "无法读取来源调用统计，请稍后重试"}, status_code=503, headers=headers)
        empty = {"request_count": 0, "input_tokens": 0, "output_tokens": 0,
                 "total_tokens": 0, "last_requested_at": None, "token_trend": [0] * 12}
        return JSONResponse({"items": [{**item, "usage": usage.get(item["id"], empty)} for item in store.list()],
                             "usage_available": available,
                             "trend_window": {"start_at": round((end_at - 86400) * 1000),
                                              "end_at": round(end_at * 1000), "bucket_seconds": 7200}
                             if available else None}, headers=headers)

    @app.post(prefix + "/api/client-sources/{source_id}/copy-key")
    async def copy_source_key(source_id: str, request: Request):
        # Network middleware rejects every remote control route, even with a valid key.
        headers = {"Cache-Control": "no-store", "Pragma": "no-cache"}
        if request.headers.get("X-Local-Proxy-Control") != "1":
            return JSONResponse({"detail": "Invalid control request"}, status_code=403, headers=headers)
        try:
            key = await asyncio.to_thread(store.copy_key, source_id)
            return JSONResponse({"key": key}, headers=headers)
        except KeyError:
            return JSONResponse({"detail": "调用来源不存在"}, status_code=404, headers=headers)
        except ValueError as error:
            return JSONResponse({"detail": str(error)}, status_code=409, headers=headers)

    async def mutate(request: Request, source_id=None):
        if request.headers.get("X-Local-Proxy-Control") != "1":
            return JSONResponse({"detail": "Invalid control request"}, status_code=403)
        try:
            if request.method == "DELETE":
                await asyncio.to_thread(store.delete, source_id)
                if on_deleted is not None:
                    on_deleted(source_id)
                return {"deleted": True}
            chunks, size = [], 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > 16384:
                    return JSONResponse({"detail": "请求过大"}, status_code=413)
                chunks.append(chunk)
            payload = json.loads(b"".join(chunks))
            item = await asyncio.to_thread(store.put, payload, source_id)
            return JSONResponse(item, headers={"Cache-Control": "no-store"})
        except KeyError:
            return JSONResponse({"detail": "调用来源不存在"}, status_code=404)
        except (ValueError, UnicodeError):
            # Never echo malformed input: it can contain the secret key.
            return JSONResponse({"detail": "名称或 Key 无效、Key 已重复，或来源数量已达上限"}, status_code=422)
        except OSError:
            return JSONResponse({"detail": "保存调用来源失败"}, status_code=500)

    @app.post(prefix + "/api/client-sources")
    async def add_source(request: Request):
        return await mutate(request)

    @app.api_route(prefix + "/api/client-sources/{source_id}", methods=["PUT", "DELETE"])
    async def update_source(source_id: str, request: Request):
        return await mutate(request, source_id)
