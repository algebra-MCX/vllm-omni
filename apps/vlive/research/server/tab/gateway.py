# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""Loopback-only, single-user browser gateway. No public inference endpoint."""

import argparse
import asyncio
import json
import secrets
import sys
from pathlib import Path

import pybase64 as base64
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.http11 import Response

HERE = Path(__file__).resolve().parent
LOCAL = 18910
HOST = f"127.0.0.1:{LOCAL}"
ROOT = "/" + secrets.token_urlsafe(20) + "/"
WORKLET = HERE.parents[4] / "examples/online_serving/realtime_web/app/static/pcm_worklet.js"


async def main(inputs, port):
    files = {
        "": ("text/html; charset=utf-8", HERE / "index.html"),
        "pcm.js": ("text/javascript", WORKLET),
        "orange.wav": ("audio/wav", inputs / "orange.wav"),
    }
    files = {key: (mime, path.read_bytes()) for key, (mime, path) in files.items()}
    busy = asyncio.Lock()

    def http(conn, request):
        if request.headers.get("Host") != HOST or not request.path.startswith(ROOT):
            return conn.respond(404, "Unknown path")
        resource = request.path[len(ROOT) :]
        if resource == "live":
            return None
        if resource not in files:
            return conn.respond(404, "Unknown path")
        mime, body = files[resource]
        return Response(
            200,
            "OK",
            Headers(
                {
                    "Content-Type": mime,
                    "Content-Length": str(len(body)),
                    "Cache-Control": "no-store",
                    "Referrer-Policy": "no-referrer",
                    "X-Frame-Options": "DENY",
                    "Content-Security-Policy": (
                        "default-src 'self'; img-src data:; script-src 'self' 'unsafe-inline'; "
                        f"style-src 'unsafe-inline'; connect-src 'self' ws://{HOST}"
                    ),
                }
            ),
            body,
        )

    async def relay(ws):
        if busy.locked():
            await ws.send(json.dumps(dict(type="error", message="上一轮正在关闭，请稍后重试")))
            return
        async with busy:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-B",
                "-u",
                str(HERE / "worker.py"),
                str(port),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
            )

            async def upstream():
                async for packet in ws:
                    if not isinstance(packet, bytes) or packet[:1] not in (b"A", b"V"):
                        return
                    proc.stdin.write(packet[:1] + base64.b64encode(packet[1:]) + b"\n")
                    await proc.stdin.drain()

            async def downstream():
                while line := await proc.stdout.readline():
                    await ws.send(line.decode())
                    if json.loads(line)["type"] in ("end", "error"):
                        return

            tasks = [asyncio.create_task(f()) for f in (upstream, downstream)]
            try:
                await asyncio.wait(tasks, timeout=40, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                proc.stdin.close()
                try:
                    await asyncio.wait_for(proc.wait(), 4)
                except TimeoutError:
                    if proc.returncode is None:
                        proc.terminate()
                    await proc.wait()

    async with serve(
        relay,
        "127.0.0.1",
        LOCAL,
        process_request=http,
        origins=["http://" + HOST],
        max_size=1024 * 1024,
    ):
        print(f"在 Mac 的 Chrome 打开 http://{HOST}{ROOT}", flush=True)
        print("保持终端打开。按 Ctrl+C 退出连接。", flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8099, help="Local duplex model port")
    args = parser.parse_args()
    try:
        asyncio.run(main(args.inputs, args.port))
    except KeyboardInterrupt:
        pass
