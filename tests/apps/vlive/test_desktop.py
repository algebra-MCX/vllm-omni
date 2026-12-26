# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from aiohttp import WSMsgType, WSServerHandshakeError, test_utils

from apps.vlive.desktop.demo import executor
from apps.vlive.desktop.demo.executor import Executor, Field
from apps.vlive.desktop.serve import application

pytestmark = [pytest.mark.core_model, pytest.mark.cpu]

EDIT = {"do": "type", "on": 1, "text": "Ada"}


class Form:
    def __init__(self):
        self.field = Field("Name", "", False, 40, 30, 50, 20)
        self.allowed = True
        self.dispatches = 0

    def poll_control(self):
        return self.allowed

    def fields(self):
        return (self.field,)

    def capture(self):
        return "frame", 100, 60, 2

    def apply(self, index, text):
        assert index == 0
        self.dispatches += 1
        self.field = replace(self.field, focused=True, value=self.field.value if text is None else text)


@pytest.fixture
def session():
    form = Form()
    client = Executor(form)
    client.call("open", [])
    client.call("look")
    return client, form


def test_click_edit_and_read_back(session):
    client, form = session
    assert client.call("act", {"do": "click", "x": 40, "y": 30})["result"] == "focused Name"
    image = client.call("look")
    assert image["controls"][0]["isFocused"]
    assert image["scale"] == 2 and image["part"]["width"] == 100
    assert client.call("act", EDIT) == {"result": "updated Name", "over": False}
    assert client.call("look")["controls"][0]["value"] == "Ada"
    assert form.dispatches == 2


@pytest.mark.parametrize(
    "step",
    [
        None,
        {"do": "key", "key": "Enter"},
        {"do": "click", "x": 0, "y": 0},
        {"do": "click", "x": 10**350, "y": 0},
        dict(EDIT, on=True),
        dict(EDIT, on=2),
        dict(EDIT, text="a\nb"),
        dict(EDIT, text="x" * 81),
    ],
)
def test_rejected_step_also_consumes_observation(session, step):
    client, form = session
    assert client.call("act", step)["result"].startswith("nothing was done")
    assert "look again" in client.call("act", EDIT)["result"]
    assert form.dispatches == 0


@pytest.mark.parametrize("change", [{"focused": True}, {"value": "Grace"}, {"x": 41}])
def test_diverged_window(session, change):
    client, form = session
    form.field = replace(form.field, **change)
    assert "look again" in client.call("act", EDIT)["result"]
    assert form.dispatches == 0


def test_expiry(session, monkeypatch):
    client, form = session
    monkeypatch.setattr(executor, "monotonic", lambda: client.captured + 16)
    assert "look again" in client.call("act", EDIT)["result"]
    assert form.dispatches == 0


def test_takeover_before_dispatch_is_permanent(session):
    client, form = session
    form.allowed = False
    assert client.call("act", EDIT)["over"]
    form.allowed = True
    with pytest.raises(ValueError, match="revoked"):
        client.call("open")
    assert client.call("act", EDIT)["over"]
    assert form.dispatches == 0


def test_failed_verification_ends_session(session, monkeypatch):
    client, form = session
    monkeypatch.setattr(form, "apply", lambda index, text: None)
    assert client.call("act", EDIT)["over"]
    with pytest.raises(ValueError, match="revoked"):
        client.call("look")


def test_local_pairing_and_disconnect(tmp_path: Path):
    (tmp_path / "index.html").write_text("<head></head>")
    module = tmp_path / "tasks/job/task.mjs"
    module.parent.mkdir(parents=True)
    module.write_text("export class JobScreen {}")
    client = Executor(Form())

    async def exercise():
        async with test_utils.TestClient(test_utils.TestServer(application(tmp_path, client, "key"))) as web:
            origin = str(web.make_url("/").origin())
            assert "globalThis.tabCall" in await (await web.get("/")).text()
            assert (await web.get("/tasks/job/task.mjs")).status == 200
            assert (await web.get("/index.html")).status == 404
            with pytest.raises(WSServerHandshakeError) as denied:
                await web.ws_connect("/_desktop", origin="https://example.org")
            assert denied.value.status == 403

            async def refused_connection(token):
                other = await web.ws_connect("/_desktop", origin=origin)
                await other.send_str(token)
                assert (await other.receive()).type == WSMsgType.CLOSE
                assert other.close_code == 1008

            await refused_connection("wrong")
            socket = await web.ws_connect("/_desktop", origin=origin)
            await socket.send_str("key")
            await socket.send_json(["act", EDIT])
            assert "error" in await socket.receive_json()
            await socket.send_json(["open", []])
            assert await socket.receive_json() == {}
            await refused_connection("key")
            await socket.send_json(["look", None])
            assert (await socket.receive_json())["picture"] == "frame"
            await socket.close()
        assert client.revoked
        assert client.call("act", EDIT)["over"]

    asyncio.run(exercise())


@pytest.mark.parametrize("event", ["escape", "mouse", "focus", "close"])
def test_appkit_revocation(event):
    import os

    if os.environ.get("VLIVE_TEST_APPKIT") != "1":
        pytest.skip("set VLIVE_TEST_APPKIT=1 on macOS")
    import AppKit
    from Foundation import NSNotificationCenter

    from apps.vlive.desktop.demo.form import OrderForm

    form = OrderForm()
    try:
        client = Executor(form)
        client.call("open")
        client.call("look")
        assert not form.window.isKeyWindow()
        assert client.call("act", EDIT)["result"] == "updated Name"
        client.call("look")
        assert not form.window.isKeyWindow()
        if event == "escape":
            key = AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
                AppKit.NSEventTypeKeyDown, (0, 0), 0, 0, form.window.windowNumber(), None, "\x1b", "\x1b", False, 53
            )
            AppKit.NSApp().postEvent_atStart_(key, True)
        elif event == "mouse":
            click = AppKit.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
                AppKit.NSEventTypeOtherMouseDown, (5, 5), 0, 0, form.window.windowNumber(), None, 1, 1, 1.0
            )
            AppKit.NSApp().postEvent_atStart_(click, True)
        elif event == "focus":
            NSNotificationCenter.defaultCenter().postNotificationName_object_(
                AppKit.NSWindowDidResignKeyNotification, form.window
            )
        else:
            form.window.close()
        assert client.call("act", dict(EDIT, text="Paris"))["over"]
        assert form.fields()[0].value == "Ada"
    finally:
        form.close()
