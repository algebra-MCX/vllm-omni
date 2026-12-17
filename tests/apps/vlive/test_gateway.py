# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the SGLang-Omni project
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
# Adapted from SGLive at 8873fe4e. Modified for vLive on macOS. See ATTRIBUTION.md.
"""Desktop safety checks. These tests do not capture the screen or post events."""

import asyncio
from array import array
from dataclasses import dataclass, field
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import WebSocket

from apps.vlive import gateway as server
from apps.vlive.desktop import DesktopError
from apps.vlive.executor import Executor
from apps.vlive.gateway import Gateway
from apps.vlive.server import local_client


@dataclass
class Desktop:
    window: int = 1
    editable: int = 2
    actions: list[str] = field(default_factory=list)

    def foreground(self) -> int:
        return self.window

    def focus(self, target: int) -> int:
        return self.editable

    def hit(self, target: int, action: dict) -> None:
        return None

    async def act(self, target: int, action: dict) -> None:
        self.actions.append(action["action"])

    async def title(self) -> str:
        return "Editor"


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    async def reject(*args, **kwargs) -> None:
        pytest.fail("Unit tests must not contact model services")

    monkeypatch.setattr(httpx.AsyncClient, "send", reject)


@pytest.fixture
def desktop() -> Desktop:
    return Desktop()


@pytest.mark.parametrize(
    "answer,approved",
    [
        ("确认。", True),
        ("Confirm!", True),
        ("不确认", False),
        ("可以先别发吗", False),
        ("好的，把收件人改掉", False),
        ("取消", False),
        ("don't confirm", False),
    ],
)
def test_spoken_confirmation_is_one_complete_answer(
    desktop: Desktop, monkeypatch: pytest.MonkeyPatch, answer: str, approved: bool
) -> None:
    async def run() -> None:
        gateway = Gateway()
        gateway.page = desktop
        monkeypatch.setattr(server, "route_request", AsyncMock(return_value={"action": "ignore"}))
        future = asyncio.get_running_loop().create_future()
        gateway.pending_confirm = future
        gateway.start_text(answer, 0)
        await gateway.pending
        assert future.result() is approved
        await gateway.http.aclose()

    asyncio.run(run())


@pytest.mark.parametrize("change", ["focus", "window", "stop"])
def test_fast_route_cannot_type_after_a_change(desktop: Desktop, monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    async def run() -> None:
        started = asyncio.Event()
        release = asyncio.Event()
        gateway = Gateway()
        gateway.page = desktop

        async def route(*args) -> dict:
            started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                pass  # Simulate a reply delivered despite cancellation.
            return {"action": "type_text", "text": "do not insert"}

        monkeypatch.setattr(server, "route_request", route)
        gateway.start_text("write", 0)
        request = gateway.pending
        await started.wait()
        if change == "focus":
            desktop.editable += 1
        elif change == "window":
            desktop.window += 1
        else:
            await gateway.stop("button")
        release.set()
        await asyncio.gather(request, return_exceptions=True)
        assert not desktop.actions
        await gateway.http.aclose()

    asyncio.run(run())


def test_stop_cancels_finalized_asr(desktop: Desktop, monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        started = asyncio.Event()
        gateway = Gateway()
        gateway.page = desktop

        async def late_transcript(*args, **kwargs) -> httpx.Response:
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return httpx.Response(
                    200,
                    json={"text": "开始听写。late"},
                    request=httpx.Request("POST", "http://localhost/"),
                )

        monkeypatch.setattr(gateway.http, "post", late_transcript)
        await gateway.on_mic(array("h", [5000] * 2048).tobytes())
        for _ in range(5):
            await gateway.on_mic(bytes(4096))
        request = gateway.pending
        await started.wait()
        assert gateway.utterance_final.is_set()
        await gateway.stop("disconnect")
        await asyncio.wait_for(request, 1)
        assert not desktop.actions and not gateway.dictating
        await gateway.http.aclose()

    asyncio.run(run())


def test_confirmation_is_bound_to_target_and_interruption(desktop: Desktop) -> None:
    async def run() -> None:
        confirm = AsyncMock(return_value=True)
        runner = Executor("", "", desktop, AsyncMock(), confirm)
        runner.may_act.set()

        async def changed(action: dict) -> bool:
            desktop.window += 1
            return True

        confirm.side_effect = changed
        with pytest.raises(DesktopError, match="[Ww]indow changed"):
            await runner.allowed({"action": "key", "key": "Command+w"}, 1, 2)
        confirm.side_effect = None
        runner.stopped.set()
        assert not await runner.allowed({"action": "key", "key": "Enter"}, 2, 2)

    asyncio.run(run())


@pytest.mark.parametrize(
    "peer,host,origin,allowed",
    [
        ("127.0.0.1", "127.0.0.1:8900", None, False),
        ("::1", "localhost:8900", "http://localhost:8900", True),
        ("127.0.0.1", "localhost:8900", "http://localhost:8901", False),
        ("127.0.0.1", "other.example", "http://other.example", False),
        ("192.0.2.1", "localhost:8900", None, False),
    ],
)
def test_desktop_socket(peer: str, host: str, origin: str | None, allowed: bool) -> None:
    headers = [(b"host", host.encode())]
    if origin:
        headers.append((b"origin", origin.encode()))
    socket = WebSocket(
        {
            "type": "websocket",
            "scheme": "ws",
            "client": (peer, 1234),
            "path": "/ws",
            "headers": headers,
        },
        AsyncMock(),
        AsyncMock(),
    )
    assert local_client(socket) is allowed


def test_hold_during_command_then_confirm_once(desktop: Desktop, monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        gateway = Gateway()
        gateway.page = desktop
        asked = asyncio.Event()
        events = []

        async def record(event: dict) -> None:
            events.append(event["type"])
            if event["type"] == "confirm_request":
                asked.set()

        monkeypatch.setattr(gateway, "broadcast", record)
        monkeypatch.setattr(
            server,
            "route_request",
            AsyncMock(return_value={"action": "press_key", "key": "Command+w"}),
        )
        gateway.start_text("close the window", 0)
        request = gateway.pending
        await asyncio.wait_for(asked.wait(), 1)
        assert not desktop.actions
        gateway.start_text("确认", 1)
        await gateway.pending
        await asyncio.wait_for(request, 1)
        assert desktop.actions == ["press_key"]
        assert events.count("confirm_request") == 1
        assert gateway.pending_confirm is None
        await gateway.http.aclose()

    asyncio.run(run())


def test_declining_sensitive_label_from_hit_test_does_not_activate_target(
    desktop: Desktop, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        monkeypatch.setattr(desktop, "hit", lambda target, action: (8, "Submit"))
        confirm = AsyncMock(return_value=False)
        runner = Executor("", "", desktop, AsyncMock(), confirm)
        runner.may_act.set()
        action = {"action": "click", "element": "OK", "x": 400, "y": 200}
        assert not await runner.allowed(action, 1, 2)
        assert confirm.await_args.args[0]["target"] == "Submit"

    asyncio.run(run())


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Information", False),
        ("Sender", False),
        ("Format text", False),
        ("Format disk", True),
        ("Send message", True),
        ("Delete file", True),
        ("确认付款", True),
    ],
)
def test_click_confirmation(desktop: Desktop, label: str, expected: bool) -> None:
    async def run():
        confirm = AsyncMock(return_value=True)
        runner = Executor("", "", desktop, AsyncMock(), confirm)
        runner.may_act.set()
        assert await runner.allowed({"action": "click", "element": label, "x": 1, "y": 1}, 1, 2)
        assert confirm.await_count == int(expected)

    asyncio.run(run())


def test_interrupted_during_confirmation(desktop: Desktop) -> None:
    async def run():
        async def confirm(action):
            runner.stopped.set()
            return True

        runner = Executor("", "", desktop, AsyncMock(), confirm)
        runner.may_act.set()
        assert not await runner.allowed({"action": "key", "key": "Command+w"}, 1, 2)

    asyncio.run(run())
