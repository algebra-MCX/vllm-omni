# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the SGLang-Omni project
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
# Adapted from SGLive at 8873fe4e. Modified for vLive on macOS. See ATTRIBUTION.md.
"""Mac display geometry in logical points. Coordinates may have negative origins."""

from __future__ import annotations

from dataclasses import dataclass

Rectangle = tuple[float, float, float, float]
IMAGE_WIDTH = 1280


class DesktopError(RuntimeError):
    """The current action cannot safely proceed."""


@dataclass(frozen=True)
class Target:
    pid: int
    window: int
    bounds: Rectangle
    display_id: int
    display: Rectangle
    generation: int

    @property
    def size(self) -> tuple[float, float]:
        left, top, right, bottom = self.display
        return right - left, bottom - top

    @property
    def image_size(self) -> tuple[int, int]:
        width, height = self.size
        return IMAGE_WIDTH, round(IMAGE_WIDTH * height / width)

    def point(self, x: int, y: int) -> tuple[float, float]:
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise DesktopError("Click outside the captured display")
        left, top, right, bottom = self.display
        width, height = self.size
        return min(right - 1, left + x * width / 1000), min(bottom - 1, top + y * height / 1000)


def display_for_window(window: Rectangle, displays: dict[int, Rectangle]) -> int:
    x1, y1, x2, y2 = window

    def area(display_id: int) -> float:
        left, top, right, bottom = displays[display_id]
        return max(0, min(right, x2) - max(left, x1)) * max(0, min(bottom, y2) - max(top, y1))

    if not displays:
        raise DesktopError("No active display")
    return max(displays, key=area)


def insertion_verified(before: str | None, selected: tuple[int, int] | None, inserted: str, after: str | None) -> bool:
    """AX ranges use UTF-16 code units. Compare locally without logging another document."""
    if before is None or after is None or selected is None or before == after:
        return False
    offset, length = selected
    raw = before.encode("utf-16-le")
    if offset < 0 or length < 0 or (offset + length) * 2 > len(raw):
        return False
    expected = raw[: offset * 2] + inserted.encode("utf-16-le") + raw[(offset + length) * 2 :]
    return expected == after.encode("utf-16-le")
