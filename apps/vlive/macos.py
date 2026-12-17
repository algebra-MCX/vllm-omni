# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the SGLang-Omni project
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
# Adapted from SGLive at 8873fe4e. Modified for vLive on macOS. See ATTRIBUTION.md.
"""Capture the active display and act through Accessibility and Quartz."""

from __future__ import annotations

import asyncio
import time
from concurrent.futures import Future

import AppKit
import ApplicationServices
import objc
import Quartz
import ScreenCaptureKit

from . import accessibility as ax
from .desktop import DesktopError, Target, display_for_window, insertion_verified
from .macos_input import InputMonitor, click, keypress, scroll

APP_IDS = {
    "textedit": "com.apple.TextEdit",
    "finder": "com.apple.finder",
    "calculator": "com.apple.calculator",
    "safari": "com.apple.Safari",
    "notes": "com.apple.Notes",
    "preview": "com.apple.Preview",
    "chrome": "com.google.Chrome",
    "calendar": "com.apple.iCal",
    "pages": "com.apple.iWork.Pages",
    "numbers": "com.apple.iWork.Numbers",
    "keynote": "com.apple.iWork.Keynote",
}


def screenshot(target: Target, quality: int) -> bytes:
    with objc.autorelease_pool():
        content_result = Future()
        ScreenCaptureKit.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
            True,
            True,
            lambda content, error: content_result.set_result((content, error)),
        )
        content, error = content_result.result(timeout=2)
        if error:
            raise DesktopError(str(error))
        display = next((d for d in content.displays() if d.displayID() == target.display_id), None)
        if display is None:
            raise DesktopError("Display disconnected during capture")
        capture = ScreenCaptureKit.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, [])
        config = ScreenCaptureKit.SCStreamConfiguration.new()
        width, height = target.image_size
        config.setWidth_(width)
        config.setHeight_(height)
        config.setShowsCursor_(False)
        image_result = Future()
        ScreenCaptureKit.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
            capture,
            config,
            lambda image, error: image_result.set_result((image, error)),
        )
        image, error = image_result.result(timeout=2)
        if error or image is None:
            raise DesktopError(f"Screen capture failed: {error}")
        output = AppKit.NSMutableData.data()
        encoder = Quartz.CGImageDestinationCreateWithData(output, "public.jpeg", 1, None)
        Quartz.CGImageDestinationAddImage(
            encoder,
            image,
            {Quartz.kCGImageDestinationLossyCompressionQuality: quality / 100},
        )
        if not Quartz.CGImageDestinationFinalize(encoder):
            raise DesktopError("JPEG encoding failed")
        return bytes(output)


def front_app() -> AppKit.NSRunningApplication:
    # NSWorkspace caches the front app until the main CFRunLoop processes activation changes.
    Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0, False)
    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None:
        raise DesktopError("No foreground application")
    return app


async def open_app(name: str) -> None:
    workspace = AppKit.NSWorkspace.sharedWorkspace()
    bundle = APP_IDS.get(name.casefold())
    url = workspace.URLForApplicationWithBundleIdentifier_(bundle) if bundle else None
    if not url and name and "/" not in name:
        path = workspace.fullPathForApplication_(name)
        if path:
            url = AppKit.NSURL.fileURLWithPath_(path)
    if not url or url.pathExtension() != "app":
        raise DesktopError(f"Application not found: {name!r}")
    result = Future()
    config = AppKit.NSWorkspaceOpenConfiguration.configuration()
    config.setActivates_(True)
    workspace.openApplicationAtURL_configuration_completionHandler_(
        url, config, lambda app, error: result.set_result((app, error))
    )
    # NSWorkspace can deliver its completion to the main run loop.
    async with asyncio.timeout(8):
        while not result.done():
            Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0, False)
            await asyncio.sleep(0.02)
    app, error = result.result()
    if error or app is None:
        raise DesktopError(str(error))
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        if front_app().processIdentifier() == app.processIdentifier():
            return
        await asyncio.sleep(0.05)
    raise DesktopError(f"{name} did not become the foreground application")


class DesktopPage:
    url = "desktop://macos"

    def __init__(self, monitor: InputMonitor) -> None:
        self.monitor = monitor
        if not ApplicationServices.AXIsProcessTrusted():
            raise RuntimeError("Allow Accessibility for the launching app and restart")
        if not Quartz.CGPreflightScreenCaptureAccess():
            raise RuntimeError("Allow Screen Recording for the launching app and restart")
        if not hasattr(ScreenCaptureKit, "SCScreenshotManager"):
            raise RuntimeError("Desktop capture requires macOS 14 or later")
        ApplicationServices.AXUIElementSetMessagingTimeout(ApplicationServices.AXUIElementCreateSystemWide(), 0.15)

    def foreground(self) -> Target:
        generation = self.monitor.generation
        app = front_app()
        pid = app.processIdentifier()
        window_id, bounds = 0, (0, 0, 0, 0)
        for item in Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
            Quartz.kCGNullWindowID,
        ):
            if item["kCGWindowOwnerPID"] == pid and item["kCGWindowLayer"] == 0:
                window_id = item["kCGWindowNumber"]
                rect = item["kCGWindowBounds"]
                x, y = rect["X"], rect["Y"]
                bounds = x, y, x + rect["Width"], y + rect["Height"]
                break
        error, ids, _ = Quartz.CGGetActiveDisplayList(32, None, None)
        if error or not ids:
            raise DesktopError("No active display")
        displays = {}
        for display_id in ids:
            rect = Quartz.CGDisplayBounds(display_id)
            x, y = rect.origin
            displays[display_id] = x, y, x + rect.size.width, y + rect.size.height
        selected = display_for_window(bounds, displays)
        return Target(pid, window_id, bounds, selected, displays[selected], generation)

    async def title(self) -> str:
        app = front_app()
        window = ax.attribute(
            ApplicationServices.AXUIElementCreateApplication(app.processIdentifier()), "AXFocusedWindow"
        )
        title = ax.attribute(window, "AXTitle") if window else None
        return f"{app.localizedName()} — {title}" if title else app.localizedName()

    async def screenshot(
        self,
        quality: int = 70,
        *,
        target: Target | None = None,
    ) -> bytes:
        target = target or self.foreground()
        self.check(target)
        ax.check_input(self.focus(target))
        data = await asyncio.to_thread(screenshot, target, quality)
        self.check(target)
        ax.check_input(self.focus(target))
        return data

    async def elements(self, target: Target) -> list[ax.Control]:
        return await asyncio.to_thread(ax.controls, target.pid, target.display)

    def focus(self, target: Target) -> ApplicationServices.AXUIElementRef | None:
        return ax.focus(target.pid)

    def hit(self, target: Target, action: dict) -> tuple[ApplicationServices.AXUIElementRef, str] | None:
        if action["action"] in ("click", "double_click"):
            element = ax.hit(*target.point(action["x"], action["y"]))
        elif action["action"] == "enter" or action.get("key", "").lower() in (
            "enter",
            "return",
            "space",
        ):
            element = ax.focus(target.pid)
        else:
            return None
        if element is None:
            return None
        return element, ax.label(element)

    def check(self, target: Target) -> None:
        if (
            not Quartz.CGEventTapIsEnabled(self.monitor.tap)
            or not ApplicationServices.AXIsProcessTrusted()
            or not Quartz.CGPreflightScreenCaptureAccess()
        ):
            raise DesktopError("Lost desktop control permission or input monitoring")
        if self.foreground() != target:
            raise DesktopError("The foreground window or display changed. Action cancelled.")

    async def type_text(self, target: Target, text: str) -> str | None:
        element = ax.focus(target.pid)
        ax.check_input(element)
        if element is None or not target.window:
            raise DesktopError("No focused text target")
        before = ax.selection(element)
        old = ax.short_text(element)
        self.check(target)
        if ax.focus(target.pid) != element:
            raise DesktopError("Text focus changed before insertion")
        if not ax.insert(element, text):
            with ax.Paste(text):
                self.check(target)
                ax.check_input(element)
                if ax.focus(target.pid) != element:
                    raise DesktopError("Text focus changed before paste")
                keypress("Command+v")
                await ax.wait_for_paste(element, before)
        self.check(target)
        if self.focus(target) != element:
            raise DesktopError("Text focus changed after insertion. Check the result manually.")
        if old is not None and before is not None:
            for _ in range(4):
                ax.check_input(element)
                if insertion_verified(old, before, text, ax.short_text(element)):
                    return "text_inserted"
                await asyncio.sleep(0.025)
                self.check(target)
            raise DesktopError("Text change could not be confirmed. Check the field before retrying.")
        return None

    async def act(self, target: Target, action: dict, control: ax.Control | None = None) -> str | None:
        self.check(target)
        ax.check_input(ax.focus(target.pid))
        kind = action["action"]
        if kind == "open_app":
            await open_app(action["name"])
            return "app_activated"
        elif kind in ("type", "type_text"):
            return await self.type_text(target, action["text"])
        elif kind in ("key", "press_key", "enter"):
            keypress("Enter" if kind == "enter" else action["key"])
        elif kind in ("click", "double_click"):
            x, y = target.point(action["x"], action["y"])
            double = kind == "double_click"
            if control is None or not ax.press_control(control, x, y, double):
                if target.generation != self.monitor.generation:
                    raise DesktopError("User took control before click")
                click(x, y, double)
            if control and control.get("state") in {" [checked]", " [unchecked]"}:
                old = int(control["state"] == " [checked]")
                for _ in range(4):
                    if ax.attribute(control["element"], "AXValue") == 1 - old:
                        return "toggle_changed"
                    await asyncio.sleep(0.025)
        elif kind == "scroll":
            scroll(action["dy"])
        else:
            raise DesktopError(f"Unsupported macOS action {kind!r}")
        return None
