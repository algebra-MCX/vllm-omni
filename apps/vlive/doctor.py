# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
"""Check the Mac runtime and TCC permissions without capturing a screen or requesting access."""

import importlib
import platform
import sys


def check() -> bool:
    print(
        f"vLive • {platform.system()} {platform.mac_ver()[0]} • {platform.machine()} • "
        f"Python {platform.python_version()}"
    )
    if sys.platform != "darwin" or int(platform.mac_ver()[0].split(".")[0]) < 14:
        print("Desktop control requires macOS 14 or newer and a logged-in GUI session.")
        return False
    try:
        import AppKit
        import ApplicationServices
        import Quartz
        import ScreenCaptureKit

        for module in ("macos", "macos_input", "accessibility", "executor", "router", "smoke"):
            importlib.import_module("." + module, __package__)
    except (ImportError, OSError, AttributeError) as exc:
        print("Could not load the Mac client.", type(exc).__name__, str(exc))
        return False
    checks = {
        "Python 3.11+": sys.version_info >= (3, 11),
        "GUI session": bool(Quartz.CGSessionCopyCurrentDictionary())
        and AppKit.NSWorkspace.sharedWorkspace().frontmostApplication() is not None,
        "ScreenCaptureKit": hasattr(ScreenCaptureKit, "SCScreenshotManager"),
        "Accessibility": ApplicationServices.AXIsProcessTrusted(),
        "Screen & System Audio Recording": Quartz.CGPreflightScreenCaptureAccess(),
        "Input Monitoring": Quartz.CGPreflightListenEventAccess(),
    }
    for label, ok in checks.items():
        print("PASS" if ok else "MISSING", label)
    if not all(checks.values()):
        print("Check System Settings → Privacy & Security for the app running Python. Then restart that app.")
    print("The browser requests microphone access separately when you start speaking.")
    return all(checks.values())


if __name__ == "__main__":
    raise SystemExit(0 if check() else 1)
