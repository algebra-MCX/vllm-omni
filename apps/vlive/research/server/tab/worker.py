# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""One short native duplex session, connected to the tab gateway over stdio."""

import asyncio
import io
import json
import sys

import av
import pybase64 as base64
import regex as re

MODEL = "openbmb/MiniCPM-o-4_5"
PROMPT = "根据语音问题和最新画面回答。目标在左边只输出 L，在右边只输出 R。不要解释。"


def direction(answer):
    """Accept a single unambiguous answer, never extract actions from free text."""
    match = re.fullmatch(
        r"(?:(?:橙色|蓝色)方块)?(?:位于|在)?\s*([LR左右])(?:边|侧)?[。.！!]?",
        answer.strip(),
    )
    if match:
        return "L" if match[1] in ("L", "左") else "R"


def emit(kind, **data):
    print(json.dumps(dict(type=kind, **data)), flush=True)


async def run(port):
    from vllm_omni.clients.duplex import DuplexClient
    from vllm_omni.clients.minicpmo_4_5 import create_duplex_session_config

    decoder = av.CodecContext.create("vp8", "r")
    decoder.thread_count = 1
    config = create_duplex_session_config(instructions=PROMPT, modalities=("text",), temperature=0.0)
    latest = None
    decoded = samples = submitted = last_image = 0
    answer = ""
    first_delta = None
    done = asyncio.Event()

    async def listen(client):
        nonlocal answer, first_delta
        async for event in client:
            if event.type == "error":
                emit("error", message="模型拒绝了本次输入")
                done.set()
                return
            if event.type == "response.output_text.delta":
                delta = event.raw.get("delta", "")
                if delta.strip() and first_delta is None:
                    first_delta = (event.raw.get("response_id"), submitted)
                answer += delta
            if event.type == "response.done" and answer.strip():
                result = event.raw.get("response") or {}
                side = direction(answer)
                if (
                    result.get("status") == "completed"
                    and side
                    and first_delta
                    and first_delta[0]
                    and result.get("id") == first_delta[0]
                    and first_delta[1] >= 2
                ):
                    emit(
                        "pick",
                        side=side,
                        frames=submitted,
                        decoded=decoded,
                        label=answer.strip(),
                    )
                else:
                    emit("invalid")
                done.set()
                return

    url = f"ws://127.0.0.1:{port}/v1/realtime?duplex=1"
    async with DuplexClient(url, model=MODEL, config=config, reconnect=None) as client:
        async with asyncio.TaskGroup() as group:
            reader = group.create_task(listen(client))
            emit("ready")
            while samples < 300:
                packet = await asyncio.to_thread(sys.stdin.buffer.readline)
                if not packet:
                    reader.cancel()
                    return
                kind, raw = (
                    packet[:1],
                    base64.b64decode(packet[1:].strip(), validate=True),
                )
                if kind == b"V":
                    for image in decoder.decode(av.Packet(raw)):
                        latest = image
                        decoded += 1
                        if decoded == 1:
                            emit("video")
                    continue
                if kind != b"A" or len(raw) != 640 or latest is None:
                    raise ValueError("invalid input sequence")
                # Decode continuously. Only retain the latest frame. The pinned
                # MiniCPM-o duplex API accepts image units, not VP8 packets.
                if samples % 50 == 0:
                    if decoded == last_image:
                        emit("error", message="视频已暂停，未收到新画面")
                        return
                    last_image = decoded
                    data = io.BytesIO()
                    latest.reformat(width=448, height=224, format="rgb24").to_image().save(
                        data, format="JPEG", quality=95
                    )
                    await client.send(
                        dict(
                            type="input_audio_buffer.append",
                            video_frames=[base64.b64encode(data.getvalue()).decode()],
                        )
                    )
                    submitted += 1
                    emit("count", frames=submitted, decoded=decoded)
                await client.append_audio(raw)
                samples += 1
            await client.commit(create_response=False)
            try:
                await asyncio.wait_for(done.wait(), timeout=3)
            except TimeoutError:
                emit("invalid")
            reader.cancel()
            emit("end", frames=submitted, decoded=decoded)


if __name__ == "__main__":
    asyncio.run(run(int(sys.argv[1])))
