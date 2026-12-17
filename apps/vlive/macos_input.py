# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the SGLang-Omni project
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
# Adapted from SGLive at 8873fe4e. Modified for vLive on macOS. See ATTRIBUTION.md.
"""Quartz mouse, keyboard and user takeover for the macOS desktop."""

from __future__ import annotations

import os
import threading
from typing import Protocol

import Quartz

from .desktop import DesktopError

# Virtual key codes are positions on the ANSI keyboard. Text bypasses the key map.
KEYS = {
    **dict(zip("asdfhgzxcv", range(10))),
    **dict(zip("bqweryt123465=97-80]ou[ip", range(11, 36))),
    **dict(zip("lj'k;\\,/nm.", range(37, 48))),
    "return": 36,
    "enter": 36,
    "tab": 48,
    "space": 49,
    "\u0060": 50,
    "backspace": 51,
    "delete": 51,
    "escape": 53,
    "esc": 53,
    "home": 115,
    "pageup": 116,
    "forwarddelete": 117,
    "end": 119,
    "pagedown": 121,
    "arrowleft": 123,
    "arrowright": 124,
    "arrowdown": 125,
    "arrowup": 126,
    **{f"f{number}": code for number, code in enumerate((122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111), 1)},
}
MODIFIERS = {
    "cmd": Quartz.kCGEventFlagMaskCommand,
    "command": Quartz.kCGEventFlagMaskCommand,
    "meta": Quartz.kCGEventFlagMaskCommand,
    "control": Quartz.kCGEventFlagMaskControl,
    "ctrl": Quartz.kCGEventFlagMaskControl,
    "option": Quartz.kCGEventFlagMaskAlternate,
    "alt": Quartz.kCGEventFlagMaskAlternate,
    "shift": Quartz.kCGEventFlagMaskShift,
}
EVENT_MASK = sum(
    1 << kind
    for kind in (
        Quartz.kCGEventKeyDown,
        Quartz.kCGEventLeftMouseDown,
        Quartz.kCGEventRightMouseDown,
        Quartz.kCGEventOtherMouseDown,
        Quartz.kCGEventScrollWheel,
    )
)
MARKER = int.from_bytes(b"vLive", "big")


def post(event: Quartz.CGEventRef) -> None:
    Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, MARKER)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def keypress(combo: str) -> None:
    *modifiers, key = [part.strip().lower() for part in combo.split("+")]
    if key not in KEYS or any(name not in MODIFIERS for name in modifiers):
        raise DesktopError(f"Unknown macOS shortcut {combo!r}")
    flags = 0
    for name in modifiers:
        flags |= MODIFIERS[name]
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, KEYS[key], down)
        Quartz.CGEventSetFlags(event, flags)
        post(event)


def click(x: float, y: float, double: bool) -> None:
    post(Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), Quartz.kCGMouseButtonLeft))
    for count in range(1, 3 if double else 2):
        for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            event = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), Quartz.kCGMouseButtonLeft)
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, count)
            post(event)


def scroll(pixels: int) -> None:
    post(Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, -pixels))


class OnInput(Protocol):
    def __call__(self, is_escape: bool, /) -> None: ...


class InputMonitor:
    """Listen on a dedicated run loop. Never suppress physical input."""

    def __init__(self, callback: OnInput) -> None:
        self.callback = callback
        self.generation = 0
        error, current, _ = Quartz.CGGetEventTapList(256, None, None)
        if error:
            raise RuntimeError("Could not inspect event taps")
        existing = {tap.eventTapID for tap in current}
        self.tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionListenOnly,
            EVENT_MASK,
            self.receive,
            None,
        )
        if not self.tap:
            raise RuntimeError("Allow Input Monitoring for the launching app and restart")
        # macOS may silently remove keyboard events from a successfully created tap.
        error, installed, _ = Quartz.CGGetEventTapList(256, None, None)
        if error or not any(
            tap.eventTapID not in existing
            and tap.tappingProcess == os.getpid()
            and tap.tapPoint == Quartz.kCGSessionEventTap
            and tap.options == Quartz.kCGEventTapOptionListenOnly
            and tap.eventsOfInterest & EVENT_MASK == EVENT_MASK
            for tap in installed
        ):
            Quartz.CFMachPortInvalidate(self.tap)
            raise RuntimeError("Missing input events. Check Input Monitoring.")
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        if not self.ready.wait(2):
            Quartz.CFMachPortInvalidate(self.tap)
            raise RuntimeError("Could not start the input monitor")

    def receive(self, proxy, kind: int, event: Quartz.CGEventRef, context) -> None:
        if kind in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            self.generation += 1
            self.callback(True)
        elif Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData) != MARKER:
            self.generation += 1
            self.callback(
                kind == Quartz.kCGEventKeyDown
                and Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode) == KEYS["escape"]
            )

    def run(self) -> None:
        self.loop = Quartz.CFRunLoopGetCurrent()
        source = Quartz.CFMachPortCreateRunLoopSource(None, self.tap, 0)
        Quartz.CFRunLoopAddSource(self.loop, source, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(self.tap, True)
        self.ready.set()
        Quartz.CFRunLoopRun()

    def stop(self) -> None:
        Quartz.CFMachPortInvalidate(self.tap)
        Quartz.CFRunLoopStop(self.loop)
        self.thread.join(timeout=2)
