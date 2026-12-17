# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the SGLang-Omni project
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
# Adapted from SGLive at 8873fe4e. Modified for vLive on macOS. See ATTRIBUTION.md.
"""Desktop safety checks. These tests do not capture the screen or post events."""

import asyncio
import sys
from unittest.mock import Mock

import pytest

from apps.vlive import desktop as geometry
from apps.vlive.desktop import DesktopError

if sys.platform == "darwin":
    from apps.vlive import accessibility as ax
    from apps.vlive import macos_input


def test_retina_and_secondary_screen_mapping() -> None:
    displays = {1: (0, 0, 1470, 956), 2: (-1920, -100, 0, 980), 3: (0, -1440, 2560, 0)}
    window = (-700, 50, 200, 800)
    assert geometry.display_for_window(window, displays) == 2
    target = geometry.Target(7, 9, window, 2, displays[2], 0)
    assert target.point(500, 500) == (-960, 440)
    assert target.point(1000, 1000) == (-1, 979)
    assert target.image_size == (1280, 720)
    retina = geometry.Target(7, 9, window, 1, displays[1], 0)
    assert retina.point(500, 500) == (735, 478)
    assert geometry.display_for_window((100, -700, 800, 50), displays) == 3
    with pytest.raises(DesktopError):
        target.point(-1, 1000)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Accessibility")
def test_secure_input_never_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ax, "secure_input", lambda: False)
    monkeypatch.setattr(ax, "attribute", lambda element, name: "AXSecureTextField")
    with pytest.raises(DesktopError, match="Secure input"):
        ax.check_input(1)
    monkeypatch.setattr(ax, "secure_input", lambda: True)
    with pytest.raises(DesktopError, match="Secure input"):
        ax.check_input(None)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS pasteboard")
@pytest.mark.parametrize("changed", [False, True])
def test_paste_restores_only_its_own_contents(monkeypatch: pytest.MonkeyPatch, changed: bool) -> None:
    board = Mock()
    board.pasteboardItems.return_value = []
    board.types.return_value = []
    board.changeCount.side_effect = [5, 5, 6, 7 if changed else 6]
    monkeypatch.setattr(ax.AppKit, "NSPasteboard", Mock(generalPasteboard=lambda: board))
    with pytest.raises(asyncio.CancelledError):
        with ax.Paste("text"):
            raise asyncio.CancelledError
    assert board.clearContents.call_count == (1 if changed else 2)


@pytest.mark.skipif(sys.platform != "darwin", reason="Quartz event injection")
def test_shortcut_is_tagged_and_balanced(monkeypatch: pytest.MonkeyPatch) -> None:
    quartz = macos_input.Quartz
    sent = []
    monkeypatch.setattr(quartz, "CGEventPost", lambda tap, event: sent.append(event))
    macos_input.keypress("Command+Shift+z")
    assert [quartz.CGEventGetType(event) for event in sent] == [
        quartz.kCGEventKeyDown,
        quartz.kCGEventKeyUp,
    ]
    for event in sent:
        assert quartz.CGEventGetFlags(event) == quartz.kCGEventFlagMaskCommand | quartz.kCGEventFlagMaskShift
        assert quartz.CGEventGetIntegerValueField(event, quartz.kCGEventSourceUserData) == macos_input.MARKER
    with pytest.raises(DesktopError):
        macos_input.keypress("not-a-modifier+q")
    assert len(sent) == 2


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Accessibility")
def test_press_timeout_never_retries_as_a_coordinate_click(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ax, "hit", lambda x, y: 1)
    monkeypatch.setattr(ax, "attribute", lambda element, key: True)
    monkeypatch.setattr(ax, "label", lambda element: "Enable demo")
    monkeypatch.setattr(ax.ApplicationServices, "AXUIElementCopyActionNames", lambda element, out: (0, ["AXPress"]))
    monkeypatch.setattr(
        ax.ApplicationServices,
        "AXUIElementPerformAction",
        lambda element, name: ax.ApplicationServices.kAXErrorCannotComplete,
    )
    control = ax.Control(element=1, name="Enable demo", role="checkbox", rect=(0, 0, 100, 100), state="")
    with pytest.raises(DesktopError, match="AXPress"):
        ax.press_control(control, 50, 50, False)
