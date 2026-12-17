# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the SGLang-Omni project
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
# Adapted from SGLive at 8873fe4e. Modified for vLive on macOS. See ATTRIBUTION.md.
"""Single-user Mac console. The model host never accepts desktop commands."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import pybase64 as base64
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .desktop import DesktopError
from .gateway import VAD_RMS, Gateway
from .speech import FRONT_WS, TTS_URL

ASSETS = Path(__file__).parent / "static"
PERIOD = max(1, float(os.getenv("FRONT_FRAME_PERIOD_S", "4")))


def local_client(socket: WebSocket) -> bool:
    if not socket.client or socket.client.host not in ("127.0.0.1", "::1"):
        return False
    host = socket.headers.get("host")
    return bool(
        host and socket.url.hostname in ("127.0.0.1", "localhost") and socket.headers.get("origin") == f"http://{host}"
    )


def mac_device(notify):
    if sys.platform != "darwin":
        raise RuntimeError("Start the desktop client in your macOS GUI session.")
    from .macos import DesktopPage
    from .macos_input import InputMonitor

    monitor = InputMonitor(notify)
    try:
        return DesktopPage(monitor), monitor
    except BaseException:
        monitor.stop()
        raise


class Connection:
    def __init__(self, socket: WebSocket):
        self.socket = socket
        self.gw = Gateway(transport=getattr(app.state, "transport", None))
        self.gw.clients.add(socket)
        self.listener = None
        self.arming = asyncio.Lock()
        self.preview = False
        self.share = False
        self.audio = False
        self.epoch = 0
        self.interrupts: set[asyncio.Task] = set()

    @property
    def armed(self):
        return self.listener is not None

    def takeover(self, epoch: int, esc: bool, at: float):
        if self.epoch != epoch or not self.armed:
            return
        g = self.gw
        if (
            esc
            or g.pending
            or g.speech
            or g.dictating
            or g.pending_confirm
            or (g.task and not g.task.done())
            or g.feedback.tasks
        ):
            # The tap has already invalidated the physical-input generation on its own thread.
            task = asyncio.create_task(self.disarm("escape" if esc else "user input", at))
            self.interrupts.add(task)
            task.add_done_callback(self.interrupts.discard)

    async def arm(self, event: dict):
        async with self.arming:
            if self.armed:
                return
            loop = asyncio.get_running_loop()
            self.epoch += 1
            epoch = self.epoch

            def notify(esc):
                loop.call_soon_threadsafe(self.takeover, epoch, esc, time.perf_counter())

            self.gw.page, self.listener = mac_device(notify)
            self.audio = event.get("audio") is True
            self.preview = event.get("preview") is True
            self.share = bool(self.audio and FRONT_WS and event.get("share") is True)
            if self.audio:
                self.gw.front.start()
            await self.gw.broadcast(dict(type="armed", audio=self.audio))

    async def disarm(self, reason: str, since: float | None = None):
        async with self.arming:
            self.epoch += 1
            monitor, self.listener = self.listener, None
            self.audio = self.preview = self.share = False
            try:
                await self.gw.stop(reason, since)
            finally:
                try:
                    await self.gw.front.close()
                finally:
                    if monitor:
                        monitor.stop()
                    self.gw.page = None
            await self.gw.broadcast(dict(type="disarmed"))

    async def frames(self):
        last = 0.0
        while True:
            await asyncio.sleep(0.25)
            if not self.armed:
                continue
            front = self.gw.front
            send = self.share and front.ready and time.monotonic() - last >= PERIOD
            if not (self.preview or send):
                continue
            epoch = self.epoch
            page = self.gw.page
            try:
                target = page.foreground()
                shot = await page.screenshot(target=target, quality=55)
                if epoch != self.epoch:
                    continue
                jpeg = base64.b64encode(shot).decode("ascii")
                if send:
                    front.frame = jpeg
                    last = time.monotonic()
                if self.preview:
                    await self.gw.broadcast(dict(type="frame", jpeg=jpeg, title=await page.title()))
            except (DesktopError, TimeoutError):
                if epoch == self.epoch:
                    front.frame = None
                    await self.gw.broadcast(dict(type="hidden"))
                await asyncio.sleep(0.5)

    async def receive(self, raw: dict):
        if raw.get("bytes") is not None:
            if self.armed and self.audio:
                pcm = raw["bytes"]
                if len(pcm) != 640:
                    raise ValueError("Expected 20 ms PCM16")
                await self.gw.on_mic(pcm)
            return
        event = json.loads(raw.get("text", ""))
        if not isinstance(event, dict):
            raise ValueError("Expected an object")
        kind = event.get("type")
        if kind == "arm":
            await self.arm(event)
        elif kind == "stop":
            await self.disarm("button", time.perf_counter())
        elif not self.armed:
            return
        elif kind == "text":
            text = event.get("text")
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 2048:
                raise ValueError("Invalid instruction")
            self.gw.start_text(text.strip(), time.perf_counter())
        elif kind == "preview":
            self.preview = event.get("on") is True
        elif kind == "decline":
            pending = self.gw.pending_confirm
            if pending and not pending.done() and event.get("id") == self.gw.confirmation_id:
                pending.set_result(False)
        elif kind == "played":
            self.gw.front.ack(event.get("response_id"), event.get("ms"))
        else:
            raise ValueError("Unknown command")

    async def run(self):
        await self.gw.broadcast(dict(type="ready", front=bool(FRONT_WS), tts=bool(TTS_URL), rms=VAD_RMS))
        frames = asyncio.create_task(self.frames())
        try:
            while True:
                message = await self.socket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                try:
                    await self.receive(message)
                except (RuntimeError, TimeoutError) as exc:
                    await self.disarm("device error")
                    await self.gw.broadcast(dict(type="error", message=str(exc)[:200]))
        except (WebSocketDisconnect, OSError):
            pass
        except (ValueError, KeyError, TypeError):
            await self.socket.close(code=1008, reason="Invalid input")
        finally:
            self.gw.clients.clear()
            self.epoch += 1
            frames.cancel()
            try:
                await self.gw.close()
            finally:
                if self.listener:
                    self.listener.stop()
                await asyncio.gather(frames, *self.interrupts, return_exceptions=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.slot = asyncio.Lock()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/static", StaticFiles(directory=ASSETS), name="static")


@app.get("/pcm_worklet.js")
async def microphone_processor():
    shared = ASSETS.parents[2] / "examples/online_serving/realtime_web/app/static/pcm_worklet.js"
    return FileResponse(shared, media_type="text/javascript")


@app.get("/")
async def index():
    return FileResponse(
        ASSETS / "index.html",
        headers={
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
            "connect-src 'self' ws://127.0.0.1:* ws://localhost:*; "
            "base-uri 'none'; object-src 'none'; frame-ancestors 'none'",
            "Cache-Control": "no-store",
            "Permissions-Policy": "microphone=(self), camera=()",
        },
    )


@app.websocket("/ws")
async def client_socket(socket: WebSocket):
    if not local_client(socket) or app.state.slot.locked():
        await socket.close(code=1008)
        return
    async with app.state.slot:
        await socket.accept()
        await Connection(socket).run()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=8900)
    args = p.parse_args()
    if sys.platform != "darwin":
        p.error("The gateway must run on macOS 14+ in the graphical session.")
    uvicorn.run(
        app, host="127.0.0.1", port=args.port, ws_max_size=8192, access_log=False, ws_ping_interval=5, ws_ping_timeout=5
    )


if __name__ == "__main__":
    main()
