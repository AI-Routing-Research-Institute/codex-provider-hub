"""Bounded cancellation for a user-requested restart, shared by both protocols."""
from __future__ import annotations

import asyncio
import time

import uvicorn
from starlette.responses import JSONResponse


RESTART_CLEANUP_SECONDS = 0.8


def is_proxy_path(path):
    return path.startswith("/v1/") or path in {
        "/responses", "/responses/compact", "/chat/completions", "/models",
        "/messages", "/messages/count_tokens",
    }


class RestartShutdown:
    def __init__(self, app):
        self.app = app
        self.loop = None
        self.restarting = False
        self.deadline = 0.0
        self.cleanup_timed_out = False
        self.requests = set()

    @property
    def remaining(self):
        return max(0.0, self.deadline - time.monotonic())

    def begin(self):
        if not self.restarting:
            self.deadline = time.monotonic() + RESTART_CLEANUP_SECONDS
            self.restarting = True
        if self.loop is not None and not self.loop.is_closed():
            try:
                self.loop.call_soon_threadsafe(self._cancel_requests)
            except RuntimeError:
                if not self.loop.is_closed():
                    raise

    def _cancel_requests(self):
        for task in tuple(self.requests):
            if not task.done():
                task.cancel("local proxy manually restarting")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not is_proxy_path(scope.get("path", "")):
            return await self.app(scope, receive, send)
        scope.setdefault("state", {})["proxy_shutdown"] = self
        response_started = False

        async def tracked_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        async def restarting_response():
            await JSONResponse(
                {"error": {"type": "proxy_restarting", "message": "本地中转正在重启，请稍后重试"}},
                status_code=503, headers={"Retry-After": "1", "Connection": "close"},
            )(scope, receive, send)

        if self.restarting:
            return await restarting_response()
        task = asyncio.current_task()
        self.requests.add(task)
        try:
            await self.app(scope, receive, tracked_send)
        except asyncio.CancelledError:
            if self.restarting and not response_started:
                await restarting_response()
            else:
                raise
        finally:
            self.requests.discard(task)


class ManagedUvicornServer(uvicorn.Server):
    def __init__(self, config, shutdown):
        super().__init__(config)
        self.shutdown_state = shutdown

    async def serve(self, sockets=None):
        self.shutdown_state.loop = asyncio.get_running_loop()
        try:
            await super().serve(sockets=sockets)
        finally:
            self.shutdown_state.loop = None


async def close_resource(app, closer):
    """Preserve normal shutdown, but never spend a restart waiting for logging."""
    state = getattr(app.state, "proxy_shutdown", None)
    if state is None or not state.restarting:
        return await closer()
    if state.remaining <= 0:
        state.cleanup_timed_out = True
        return
    task = asyncio.create_task(closer())
    done, _ = await asyncio.wait({task}, timeout=state.remaining)
    if not done:
        state.cleanup_timed_out = True
        task.cancel()
        task.add_done_callback(_consume_result)
        return
    try:
        return task.result()
    except (TimeoutError, asyncio.CancelledError):
        state.cleanup_timed_out = True


def _consume_result(task):
    if not task.cancelled():
        task.exception()


async def close_debug_resource(app, store):
    state = getattr(app.state, "proxy_shutdown", None)
    if state is None or not state.restarting:
        return await asyncio.to_thread(store.close)
    await close_resource(app, lambda: asyncio.to_thread(store.close, timeout=min(0.2, state.remaining)))
