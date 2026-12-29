"""Local debug-log endpoints shared by single and unified proxy apps."""

from __future__ import annotations

import asyncio
import json
import sqlite3

from fastapi import Request
from fastapi.responses import JSONResponse

from local_proxy import debug_storage

NO_CACHE = {"Cache-Control": "no-store"}


def register_debug_routes(app, prefix, store, valid_control_request):
    path = prefix + "/api/request-debug"

    def error(code, message):
        return JSONResponse({"detail": message}, status_code=code, headers=NO_CACHE)

    def summary():
        if getattr(store, "background", False):
            return store.storage_status()
        status = debug_storage.storage_summary(store.path, debug_storage.free_space(store.path))
        return {**status, "can_clear": bool(status["size_bytes"]), "max_body_bytes": store.max_body_bytes}

    @app.get(path, include_in_schema=False)
    async def control_request_debug(limit: int = 50, offset: int = 0):
        if store is None:
            return error(503, "请求调试记录功能不可用")
        if not 0 <= offset <= 2**63 - 1:
            return error(422, "调试记录分页位置无效")
        try:
            page = await asyncio.to_thread(store.page, limit=limit, offset=offset)
        except (OSError, sqlite3.Error):
            return error(503, "无法读取请求调试记录")
        return JSONResponse({"retention": None, "page_limit": store.page_limit, **page}, headers=NO_CACHE)

    @app.get(path + "/storage", include_in_schema=False)
    async def control_debug_storage():
        if store is None:
            return error(503, "请求调试记录功能不可用")
        try:
            return JSONResponse(await asyncio.to_thread(summary), headers=NO_CACHE)
        except (OSError, sqlite3.Error):
            return error(503, "无法读取调试日志存储状态")

    @app.post(path + "/clear", include_in_schema=False)
    async def control_clear_debug(request: Request):
        if not valid_control_request(request):
            return error(403, "Forbidden")
        if store is None:
            return error(503, "请求调试记录功能不可用")
        try:
            payload = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            return error(422, "请确认清空当前调试日志")
        if not isinstance(payload, dict) or set(payload) != {"confirm"} or payload["confirm"] is not True:
            return error(422, "请确认清空当前调试日志")
        try:
            result = await asyncio.to_thread(store.clear)
            if result is None:
                result = await asyncio.to_thread(summary)
        except (OSError, sqlite3.Error):
            return error(503, "清空未完成，请检查磁盘空间或关闭占用日志的程序后重试")
        return JSONResponse(result, headers=NO_CACHE)

    @app.get(path + "/{debug_id:path}", include_in_schema=False)
    async def control_request_debug_detail(debug_id: str, attempt_offset: int = 0):
        if store is None:
            return error(503, "请求调试记录功能不可用")
        if not 0 <= attempt_offset <= 2**63 - 1:
            return error(422, "尝试记录分页位置无效")
        try:
            item = await asyncio.to_thread(store.get, debug_id, attempt_offset=attempt_offset)
        except (OSError, sqlite3.Error, ValueError):
            return error(503, "无法读取请求调试记录")
        if item is None:
            return error(404, "未找到请求调试记录")
        return await asyncio.to_thread(JSONResponse, item, headers=NO_CACHE)
