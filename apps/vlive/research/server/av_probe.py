# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""A3. Run paired native duplex sessions. No desktop, ASR or tool execution."""

import argparse
import asyncio
import hashlib
import json
import random
import time
from builtins import ExceptionGroup
from pathlib import Path

import numpy as np
import pybase64 as base64
from av_cases import RATE, cases, read_audio, side

INSTRUCTIONS = "根据语音问题和最新画面回答。目标在左边只输出 L，在右边只输出 R。不要解释。"
PACKET_MS = 20
SECOND = RATE * 2


def packets(mode, frames, audio):
    # Equal duration for both voices. Keep delivering silence so the native
    # duplex model can respond without a forced text generation request.
    pcm = bytes(SECOND // 2) + audio
    pcm = pcm.ljust(6 * SECOND, b"\0")
    size = SECOND * PACKET_MS // 1000
    for i in range(0, len(pcm), size):
        ms = i * 1000 // SECOND
        frame = frames[ms // 1000] if ms % 1000 == 0 and ms // 1000 < len(frames) else None
        if frame and mode == "separate":
            yield ms, b"", frame
            frame = None
        yield ms, pcm[i : i + size], frame


def audio_units(audio):
    # Expected 1 s units in the engine's internal PCM float32 format.
    pcm = (bytes(SECOND // 2) + audio).ljust(6 * SECOND, b"\0")
    data = (np.frombuffer(pcm, dtype="<i2").astype("<f4") / 32768).tobytes()
    return [hashlib.sha256(data[i : i + 4 * RATE]).hexdigest() for i in range(0, len(data), 4 * RATE)]


def classify(row):
    if row.get("error"):
        return "error"
    if not row["answer"].strip():
        return "no_answer"
    if row["early"]:
        return "early"
    if row["answer"].strip() not in ("L", "R"):
        return "invalid"
    return "correct" if row["answer"].strip() == row["expected"] else "wrong"


def summarize(rows):
    from collections import Counter

    groups = {}
    for mode in ("separate", "joint"):
        runs = [r for r in rows if r["mode"] == mode]
        if not runs:
            continue
        pairs = {}
        for change in ("color", "layout"):
            if change == "color" and len({r["color"] for r in runs}) < 2:
                continue
            outcomes = {}
            for r in runs:
                key = (
                    (r["initial"], r["final"])
                    if change == "color"
                    else (r["color"], r["initial"] if mode == "separate" else None)
                )
                outcomes.setdefault(key, {})[r["expected"]] = r["status"]
            pairs[change] = dict(
                passed=sum(pair == {"L": "correct", "R": "correct"} for pair in outcomes.values()),
                total=len(outcomes),
            )
        groups[mode] = dict(counts=Counter(r["status"] for r in runs), pairs=pairs)
    return groups


async def probe(client, row, frames, audio):
    end = asyncio.Event()
    responses = set()
    completed = set()
    start = time.monotonic_ns()
    row["origin_ns"] = start

    def elapsed():
        return (time.monotonic_ns() - start) / 1e6

    async def receive():
        async for event in client:
            t = elapsed()
            record = event.raw
            if event.type in {
                "error",
                "response.output_text.delta",
                "response.done",
                "input_audio_buffer.committed",
                "response.created",
                "model.decision",
            }:
                row["events"].append([t, record])
            if event.type == "error":
                row["error"] = str(record.get("error"))
                end.set()
            if event.type == "response.output_text.delta":
                delta = record.get("delta", "")
                if delta.strip():
                    responses.add(record.get("response_id"))
                if delta.strip() and len(row["frames"]) < 2:
                    row["early"] = True
                row["answer"] += delta
            if event.type == "response.done":
                result = record.get("response") or {}
                if result.get("status") == "completed":
                    completed.add(result.get("id"))
            if event.type == "input_audio_buffer.committed":
                end.set()

    # The server can produce text before input ends. Subscribe before sending.
    async with asyncio.TaskGroup() as group:
        receiver = group.create_task(receive())
        for ms, pcm, frame in packets(row["mode"], frames, audio):
            await asyncio.sleep(max(0, (ms - elapsed()) / 1000))
            if row.get("error"):
                break
            images = [base64.b64encode(frame).decode()] if frame else None
            sent = elapsed()
            packet = {"type": "input_audio_buffer.append"}
            if pcm:
                packet.update(
                    audio=base64.b64encode(pcm).decode(),
                    format="pcm16",
                    sample_rate_hz=RATE,
                    duration_ms=PACKET_MS,
                    audio_end_ms=ms + PACKET_MS,
                )
            if images:
                packet["video_frames"] = images
            event_id = await client.send(packet)
            row["sent"].append([ms, sent, elapsed(), len(pcm), event_id])
            if frame:
                row["frames"].append(
                    dict(ms=ms, sent=sent, event_id=event_id, sha256=hashlib.sha256(frame).hexdigest())
                )
        if not row.get("error"):
            await client.commit(create_response=False)
            await asyncio.wait_for(end.wait(), 20)
            await asyncio.sleep(2)
        receiver.cancel()
    if responses and (None in responses or not responses <= completed):
        row.setdefault("error", "missing completed response")


async def run(args):
    from vllm_omni.clients.duplex import DuplexClient, DuplexClientError
    from vllm_omni.clients.minicpmo_4_5 import create_duplex_session_config

    config = create_duplex_session_config(instructions=INSTRUCTIONS, modalities=("text",), temperature=0.0)
    trials = list(cases(args.replay, args.continuous))
    random.Random(args.seed).shuffle(trials)
    rows = []
    with args.out.open("x") as log:
        for mode, color, frames, expected in trials:
            audio = read_audio(args.inputs / f"{color}.wav")
            row = dict(
                replay=args.replay,
                continuous=args.continuous,
                mode=mode,
                color=color,
                expected=expected,
                initial=side(frames[0], "blue"),
                final=side(frames[1], "blue"),
                answer="",
                early=False,
                sent=[],
                frames=[],
                events=[],
                units=audio_units(audio),
                audio_sha256=hashlib.sha256(audio).hexdigest(),
                model=args.model,
                seed=args.seed,
                instructions=INSTRUCTIONS,
                model_consumption="unknown",
            )
            try:
                async with asyncio.timeout(60):
                    async with DuplexClient(args.url, model=args.model, config=config, reconnect=None) as client:
                        row["session"] = client.session_id
                        await probe(client, row, frames, audio)
            except (TimeoutError, DuplexClientError, OSError, ExceptionGroup) as exc:
                row["error"] = repr(exc)
            row["status"] = classify(row)
            print(json.dumps(row, ensure_ascii=False), file=log, flush=True)
            print(mode, color, expected, row["status"], repr(row["answer"]), row.get("error", ""), flush=True)
            rows.append(row)
    print(json.dumps(summarize(rows), indent=2))
    if any(r["status"] != "correct" for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--continuous", action="store_true", help="Continue the final layout at 1 Hz for six seconds")
    group.add_argument(
        "--replay", action="store_true", help="Replay the orange failure and its static control in both modes"
    )
    parser.add_argument("--seed", type=int, default=42)
    asyncio.run(run(parser.parse_args()))
