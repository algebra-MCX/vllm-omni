# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the SGLang-Omni project
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
# Adapted from SGLive at 8873fe4e. Modified for vLive on macOS. See ATTRIBUTION.md.
"""Validation and confirmation rules shared by direct and screen-based actions."""

import regex as re

from .desktop import DesktopError

# Clicks on a control whose label reads like one of these pause for user confirmation.
RISKY = re.compile(
    r"\b(?:send|submit|delete|remove|pay|purchase|buy|checkout|confirm order|uninstall|shut ?down)\b|"
    r"\bformat\b(?!\s+(?:text|font|paragraph|selection|code|document)\b)|"
    r"发送|提交|删除|格式化|支付|付款|购买|下单|卸载|关机|close window|退出应用",
    re.IGNORECASE,
)
RISKY_KEY = re.compile(
    r"delete|\+(?:enter|return)|(?:cmd|command|meta)\+(?:\w+\+)*[wq]$",
    re.IGNORECASE,
)


def validate_action(action: dict) -> None:
    kind = action["action"]
    if kind in {"click", "double_click"}:
        if any(type(action.get(k)) is not int or not 0 <= action[k] <= 1000 for k in ("x", "y")):
            raise DesktopError("Invalid screen coordinates")
    elif kind in {"type", "type_text", "open_app", "press_key", "key"}:
        field = {"open_app": "name", "press_key": "key", "key": "key"}.get(kind, "text")
        value = action.get(field)
        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > (4096 if field == "text" else 100)
            or "\x00" in value
        ):
            raise DesktopError("Missing or invalid action value")
        if kind == "open_app" and ("/" in value or ":" in value or "\n" in value):
            raise DesktopError("Expected a Mac application name")
    elif kind == "scroll":
        if type(action.get("dy")) is not int or not 0 < abs(action["dy"]) <= 3000:
            raise DesktopError("Invalid scroll amount")
    elif kind not in ("enter", "wait"):
        raise DesktopError("This action is unavailable on macOS")


def needs_confirmation(action: dict, label: str = "") -> bool:
    key = str(action.get("key", "")).replace(" ", "")
    return bool(RISKY_KEY.search(key) or RISKY.search(label) or RISKY.search(str(action.get("element", ""))))
