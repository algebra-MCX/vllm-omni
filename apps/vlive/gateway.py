# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the SGLang-Omni project
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
# Adapted from SGLive at 8873fe4e. Modified for vLive on macOS. See ATTRIBUTION.md.
"""One low-latency desktop session. A new utterance immediately pauses the action loop."""

from __future__ import annotations

import asyncio
import collections
import io
import json
import os
import statistics
import time
import wave
from array import array

import httpx
import regex as re
from fastapi import WebSocket

from .desktop import DesktopError
from .executor import IGNORED, Executor
from .memory import EventKind, SessionMemory
from .router import KEYS, route_request
from .speech import Feedback, Front

EXECUTOR_URL = os.environ.get("EXECUTOR_BASE_URL", "http://127.0.0.1:28903/v1")
EXECUTOR_MODEL = os.environ.get("EXECUTOR_MODEL", "Qwen/Qwen3-VL-8B-Instruct")
VISION_MODEL = os.environ.get("VISION_MODEL", EXECUTOR_MODEL)
ASR_URL = os.environ.get("ASR_BASE_URL", "http://127.0.0.1:28902/v1")
ASR_MODEL = os.environ.get("ASR_MODEL", "Qwen/Qwen3-ASR-1.7B")
MIC_RATE = 16000
VAD_RMS = float(os.environ.get("VAD_RMS", "500"))
VAD_SILENCE_S = 0.6
# After this much silence the utterance is transcribed and its first step is computed speculatively; nothing is
# committed until VAD_SILENCE_S, and the work is thrown away if the user keeps talking.
VAD_EARLY_S = 0.25
STOP_WORDS = re.compile(
    r"^\W*(?:(?:停|停下|停止|别动|等等|等一下|stop|halt)\W*)+$|急停|停下来|stop it|stop now",
    re.IGNORECASE,
)
YES_WORDS = re.compile(r"\s*(?:确认|确定|是的|yes|confirm|go ahead)[\s。.!！]*", re.IGNORECASE)
DICTATION_NAMES = r"(?:记笔记|做笔记|听写|口述|记录)(?:模式)?"
DICTATION_ON = re.compile(
    rf"(?i)^\W*(?:(?:请|帮我|我要|现在)*(?:开始|进入){DICTATION_NAMES}|start dictation\b)[\s，,。.!！:：]*(.*)$",
    re.DOTALL,
)
DICTATION_OFF = re.compile(
    rf"(?i)\b(?:stop|end) dictation\W*$|(?:结束|退出|停止|关闭){DICTATION_NAMES}\W*$|(?:听写|笔记)(?:结束|完毕)\W*$"
)
NO_WORDS = re.compile(r"不确认|不确定|取消|不要|不行|别发|\bno\b|cancel", re.IGNORECASE)
# Rare names that speech recognition tends to mangle; the executor restores them.
VOCABULARY = os.environ.get("VOCABULARY", "vLLM, vLLM-Omni, SGLang")
# The session memory keeps this many of the newest events word for word, and at most this many characters in all.
MEMORY_RECENT_EVENTS = int(os.environ.get("MEMORY_RECENT_EVENTS", "16"))
MEMORY_BUDGET_CHARACTERS = int(os.environ.get("MEMORY_BUDGET_CHARACTERS", "2000"))


class Gateway:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.clients: set[WebSocket] = set()

        self.page = None
        self.task: asyncio.Task | None = None
        self.task_text: str | None = None
        self.pending: asyncio.Task | None = None
        self.input_target = self.input_focus = None
        self.confirmation_id = 0
        self.executor: Executor | None = None
        self.pending_confirm: asyncio.Future | None = None

        self.http = httpx.AsyncClient(timeout=30, trust_env=False, transport=transport)
        self.feedback = Feedback(self.http, self.broadcast)
        self.front = Front(self.broadcast)
        self.generation = 0
        self.discard = False
        self.speech: list[bytes] = []
        self.preroll: collections.deque[bytes] = collections.deque(maxlen=10)
        self.silence_s = 0.0
        self.speech_end: float | None = None
        # What was said and done so far, in words: the memory every new request starts from.
        self.memory = SessionMemory(
            recent_events=MEMORY_RECENT_EVENTS,
            budget_characters=MEMORY_BUDGET_CHARACTERS,
        )
        # Dictation mode: every utterance is typed as it was said, with no model in the way.
        self.dictating = False
        self.utterance_final: asyncio.Event | None = None
        self.last_action_t: float | None = None
        self.samples: dict[str, list[float]] = {
            "speech_end_to_first_action_ms": [],
            "action_interval_ms": [],
            "interrupt_to_stop_ms": [],
            "asr_ms": [],
            "route_ms": [],
            "model_ms": [],
            "prompt_tokens": [],
            "context_characters": [],
        }

    async def broadcast(self, event: dict) -> None:
        text = json.dumps({**event, "generation": self.generation}, ensure_ascii=False)
        for client in list(self.clients):
            await client.send_text(text)

    def record(self, name: str, value: float) -> None:
        bucket = self.samples[name]
        bucket.append(value)
        del bucket[:-500]

    def session_lines(self) -> list[str]:
        lines = self.memory.lines()
        self.record("context_characters", len("\n".join(lines)))
        return lines

    def summary(self) -> dict:
        def stats(values: list[float]) -> dict | None:
            if not values:
                return None
            ordered = sorted(values)
            return {
                "n": len(values),
                "p50": round(statistics.median(ordered), 1),
                "p90": round(ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))], 1),
            }

        return {name: stats(values) for name, values in self.samples.items()}

    async def on_executor_event(self, event: dict) -> None:
        if event["type"] == "action":
            now = time.perf_counter()
            if self.speech_end is not None:
                self.record("speech_end_to_first_action_ms", (now - self.speech_end) * 1000)
                self.speech_end = None
            if self.last_action_t is not None:
                self.record("action_interval_ms", (now - self.last_action_t) * 1000)
            self.last_action_t = now
            self.record("model_ms", event["model_ms"])
            if event["prompt_tokens"]:
                self.record("prompt_tokens", event["prompt_tokens"])
            self.memory.record(
                EventKind.ACTION,
                " ".join(str(value) for value in event["action"].values())[:200],
            )
            event = {**event, "summary": self.summary()}
        elif event["type"] == "done":
            self.memory.record(EventKind.RESULT, event["answer"][:200])
        if event["type"] != "frame":
            await self.broadcast(event)

        if event["type"] == "done" and event.get("answer"):
            self.front.interrupt()
            self.feedback.say(event["answer"])

    async def ask_confirm(self, action: dict) -> bool:
        if self.pending_confirm is not None:
            return False
        future = self.pending_confirm = asyncio.get_running_loop().create_future()
        self.confirmation_id += 1
        try:
            async with asyncio.timeout(30):
                await self.broadcast({"type": "confirm_request", "action": action, "id": self.confirmation_id})
                label = action.get("target") or action.get("element") or action.get("key") or action["action"]
                self.front.interrupt()
                self.feedback.say(f"请核对 {label}，等待你的决定。")
                return await future
        except TimeoutError:
            return False
        finally:
            if self.pending_confirm is future:
                self.pending_confirm = None

    def cut_audio(self):
        self.generation += 1
        self.feedback.cancel()
        self.front.interrupt()

    async def stop(self, reason: str, since: float | None = None) -> None:
        """Emergency stop: the stop flag is set synchronously, so no action starts after this call returns."""
        started = time.perf_counter()

        if reason != "superseded":
            self.cut_audio()
        if reason == "superseded":
            pending = None
        else:
            pending, self.pending = self.pending, None
            self.utterance_final = None
            self.discard = False
            self.speech.clear()
            self.preroll.clear()
            self.silence_s = 0.0
        if self.executor:
            self.executor.stopped.set()

            self.executor.may_act.set()
        if self.pending_confirm and not self.pending_confirm.done():
            self.pending_confirm.set_result(False)
        active = self.task
        self.task = self.task_text = None
        self.last_action_t = None
        # A spoken stop is itself the pending request.
        interrupted = [
            task for task in (pending, active) if task and not task.done() and task is not asyncio.current_task()
        ]
        for task in interrupted:
            task.cancel()
        await asyncio.gather(*interrupted, return_exceptions=True)
        if active in interrupted:
            self.record(
                "interrupt_to_stop_ms",
                (time.perf_counter() - (since or started)) * 1000,
            )
            self.memory.record(EventKind.INTERRUPTION, reason)
        if self.dictating and reason != "superseded":
            self.dictating = False
            await self.broadcast({"type": "dictation", "on": False})
        await self.broadcast(
            {
                "type": "stopped",
                "reason": reason,
                "gateway_ms": round((time.perf_counter() - started) * 1000, 2),
                "summary": self.summary(),
            }
        )

    def hold(self) -> None:
        if self.pending:
            self.pending.cancel()
            self.pending = None
        if self.executor:
            self.executor.may_act.clear()
        self.cut_audio()
        self.input_target = self.page.foreground()
        self.input_focus = self.page.focus(self.input_target)

    def release(self) -> None:
        if self.executor and not self.speech and not self.pending:
            self.executor.may_act.set()

    def start_text(self, text: str, received: float) -> None:
        self.hold()
        self.speech.clear()
        self.preroll.clear()
        self.silence_s = 0.0
        final = asyncio.Event()
        final.set()
        self.pending = asyncio.create_task(self.handle_utterance(text, received, final))

    async def begin_task(self, text: str, since: float | None, *, vision: bool) -> None:
        if self.pending is not asyncio.current_task():
            raise asyncio.CancelledError
        if self.task and not self.task.done():
            await self.stop("superseded", since)
            if self.pending is not asyncio.current_task():
                raise asyncio.CancelledError
        if self.page.foreground() != self.input_target:
            raise DesktopError("Foreground changed during planning. Repeat the request.")
        self.task, self.task_text = asyncio.current_task(), text
        self.task_target = self.input_target, self.input_focus
        self.pending = None
        self.speech_end, self.last_action_t = since, None
        self.executor = Executor(
            EXECUTOR_URL,
            VISION_MODEL if vision else EXECUTOR_MODEL,
            self.page,
            self.on_executor_event,
            self.ask_confirm,
            http=self.http,
        )
        self.executor.may_act.set()

    async def handle_utterance(self, utterance: str | bytes, since: float | None, final: asyncio.Event) -> None:
        try:
            text = await self.transcribe(utterance) if isinstance(utterance, bytes) else utterance
            if text and self.pending is asyncio.current_task():
                await self.route_utterance(text, since, final)

            elif self.pending is asyncio.current_task():
                await self.stop("unclear speech", since)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self.pending is not asyncio.current_task() and self.task is not asyncio.current_task():
                return
            await self.stop("error", since)
            message = (
                str(exc)
                if isinstance(exc, DesktopError)
                else f"{type(exc).__name__}. Check model services and permissions."
            )
            await self.broadcast({"type": "error", "message": message})
        finally:
            if self.pending is asyncio.current_task() and final.is_set():
                self.pending = None
                self.release()

    async def route_utterance(self, text: str, since: float | None, final: asyncio.Event) -> None:
        await self.broadcast({"type": "user_text", "text": text, "partial": not final.is_set()})
        if STOP_WORDS.search(text):
            # Stopping early is the safe direction, so it does not wait for the end of the utterance.
            await self.stop("voice", since)
            return
        if self.pending_confirm and not self.pending_confirm.done():
            pending = self.pending_confirm
            await final.wait()
            if pending.done() or pending is not self.pending_confirm:
                return
            approved = bool(YES_WORDS.fullmatch(text))
            pending.set_result(approved)
            if approved or NO_WORDS.search(text):
                return
        if self.pending is not asyncio.current_task():
            return
        if not await self.dictate(text, since, final):
            started = time.perf_counter()
            route = await route_request(
                self.http,
                EXECUTOR_URL,
                EXECUTOR_MODEL,
                text,
                self.memory.recent_lines(),
                f"Active window: {await self.page.title()}",
                VOCABULARY,
            )
            # A late reply after cancellation must not wait for a discarded utterance.
            if self.pending is not asyncio.current_task():
                return
            route_ms = (time.perf_counter() - started) * 1000
            self.record("route_ms", route_ms)
            await self.broadcast({"type": "measurement", "name": "route", "ms": route_ms})
            # Nothing takes effect on a partial utterance: the user may still be talking.
            await final.wait()
            if route["action"] == "ignore":
                await self.broadcast({"type": "ignored", "text": text})
                return
            await self.begin_task(text, since, vision=route["action"] == "look")
            session = "\n".join(self.session_lines()) or "(nothing yet)"
            self.memory.record(EventKind.INSTRUCTION, text)
            await self.broadcast({"type": "task", "text": text, "route": route["action"]})
            if route["action"] == "look":
                task = (
                    f'Session so far:\n{session}\nThe user now says: "{text}"\n'
                    f"Known terms: {VOCABULARY}. Use the current screen for corrections. "
                    "If a name is ambiguous, ask instead of guessing."
                )
                if await self.executor.run(task) == IGNORED:
                    await self.broadcast({"type": "ignored", "text": text})
            else:
                await self.fast(route, route_ms)

    async def dictate(self, text: str, since: float | None, final: asyncio.Event) -> bool:
        """Handles an utterance that starts, continues or ends dictation mode; False when it is none of these."""
        entering = None if self.dictating else DICTATION_ON.match(text)
        if not self.dictating and not entering:
            return False
        await final.wait()
        if entering:
            await self.begin_task(text, since, vision=False)
            self.dictating = True
            text = entering.group(1)
            await self.broadcast({"type": "dictation", "on": True})
        leaving = DICTATION_OFF.search(text)
        text = (text[: leaving.start()] if leaving else text).strip()
        if text:
            # The few editing words that stay commands inside the mode; everything else is text.
            key = KEYS.get(text.rstrip("。.!！ ").casefold())
            if not entering:
                await self.begin_task(text, since, vision=False)
            self.memory.record(EventKind.DICTATION, text)
            await self.fast(
                ({"action": "press_key", "key": key} if key else {"action": "type_text", "text": text}),
                0.0,
            )
        if leaving:
            self.dictating = False
            await self.broadcast({"type": "dictation", "on": False})
        return True

    async def fast(self, action: dict, route_ms: float) -> None:
        """A request the router resolved by itself: one deterministic action, no screenshot loop."""

        page = self.page
        target, focus = self.task_target
        if not await self.executor.allowed(action, target, focus):
            return
        started = time.perf_counter()

        observed = await page.act(target, action)
        await self.on_executor_event(
            {
                "type": "action",
                "t": time.time(),
                "px": None,
                "effect": observed,
                "step": 0,
                "model_ms": route_ms,
                "exec_ms": (time.perf_counter() - started) * 1000,
                "prompt_tokens": None,
                "action": action,
            }
        )

    async def transcribe(self, pcm: bytes) -> str:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(MIC_RATE)
            wav.writeframes(pcm)
        started = time.perf_counter()
        reply = await self.http.post(
            f"{ASR_URL}/audio/transcriptions",
            files={"file": ("utterance.wav", buffer.getvalue(), "audio/wav")},
            data={"model": ASR_MODEL},
            headers={"Authorization": "Bearer " + os.environ["ASR_API_KEY"]} if os.getenv("ASR_API_KEY") else {},
        )
        text = reply.raise_for_status().json()["text"].strip()
        if len(text) > 4096:
            raise ValueError("Transcript too long")
        duration = (time.perf_counter() - started) * 1000
        self.record("asr_ms", duration)
        if self.pending is asyncio.current_task():
            await self.broadcast({"type": "measurement", "name": "asr", "ms": duration})
        return text

    async def on_mic(self, pcm: bytes) -> None:
        seconds = len(pcm) / 2 / MIC_RATE

        if not pcm or len(pcm) % 2 or len(pcm) > 4096:
            raise ValueError("Expected mono PCM16 frames up to 128 ms")
        samples = array("h", pcm)
        rms = (sum(sample * sample for sample in samples) / max(1, len(samples))) ** 0.5

        voiced = rms >= VAD_RMS
        if self.discard:
            self.silence_s = 0 if voiced else self.silence_s + seconds
            if self.silence_s >= VAD_SILENCE_S:
                self.discard = False
                self.silence_s = 0
            return
        if voiced:
            starting = not self.speech
            if starting:
                self.hold()
                # Note (Jiaxin Deng): a word starts quieter than its loudest part; without the chunks just before it,
                # "停" lost its t and was heard as "赢".
                self.speech = list(self.preroll)
            elif self.pending:
                # The user kept talking: what was computed from the partial utterance is discarded.
                self.pending.cancel()
                self.pending = None
            self.speech.append(pcm)
            self.silence_s = 0.0

            if sum(map(len, self.speech)) > 20 * MIC_RATE * 2:
                await self.stop("speech limit")
                self.discard = True
                return
            if starting:
                await self.broadcast({"type": "speech_started"})
        elif not self.speech:
            self.preroll.append(pcm)
        else:
            self.speech.append(pcm)
            self.silence_s += seconds
            # Note (Jiaxin Deng): a spoken "停" can be a single 128 ms chunk; a longer minimum dropped it unheard.
            if self.silence_s >= VAD_EARLY_S and not self.pending:
                self.utterance_final = asyncio.Event()
                # Latencies are measured from the true end of speech, not from the end of the silence.
                self.pending = asyncio.create_task(
                    self.handle_utterance(
                        b"".join(self.speech),
                        time.perf_counter() - self.silence_s,
                        self.utterance_final,
                    )
                )
            if self.silence_s >= VAD_SILENCE_S:
                self.speech = []
                self.preroll.clear()
                if self.pending:
                    self.utterance_final.set()
                    if self.pending.done():
                        self.pending = None
                self.release()

        self.front.audio(pcm)

    async def close(self):
        await self.stop("disconnect")
        await self.front.close()
        await self.feedback.close()
        self.memory.reset()
        await self.http.aclose()
