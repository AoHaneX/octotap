"""Screen coordinates: virtual desktop, multiple monitors, negative origins, DPI and position resolution.

All coordinates are physical pixels (the process is per-monitor DPI aware), so a saved point stays valid when
the scale factor of a monitor changes; only a change of the monitor layout can invalidate it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .models import Position


@dataclass(frozen=True)
class Monitor:
    left: int
    top: int
    right: int  # exclusive
    bottom: int  # exclusive
    scale: float = 1.0  # 1.0 = 96 dpi

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom


class OffScreenError(ValueError):
    pass


def virtual_screen(monitors: list[Monitor]) -> tuple[int, int, int, int]:
    """Bounding box (left, top, right, bottom) of all monitors; may start at negative coordinates."""
    if not monitors:
        raise OffScreenError("no monitor")
    return (
        min(m.left for m in monitors), min(m.top for m in monitors),
        max(m.right for m in monitors), max(m.bottom for m in monitors),
    )  # fmt: skip


def on_screen(x: int, y: int, monitors: list[Monitor]) -> bool:
    return any(m.contains(x, y) for m in monitors)


def monitor_at(x: int, y: int, monitors: list[Monitor]) -> Monitor | None:
    return next((m for m in monitors if m.contains(x, y)), None)


def to_normalized(x: int, y: int, monitors: list[Monitor]) -> tuple[int, int]:
    """Map a physical point to the 0-65535 range of SendInput's MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK."""
    left, top, right, bottom = virtual_screen(monitors)
    width, height = max(right - left - 1, 1), max(bottom - top - 1, 1)
    return round((x - left) * 65535 / width), round((y - top) * 65535 / height)


def from_normalized(nx: int, ny: int, monitors: list[Monitor]) -> tuple[int, int]:
    left, top, right, bottom = virtual_screen(monitors)
    return round(left + nx * (right - left - 1) / 65535), round(top + ny * (bottom - top - 1) / 65535)


def resolve_point(
    pos: Position, *, origin: tuple[int, int] | None, cursor: tuple[int, int], rng: Any, index: int
) -> tuple[int, int]:
    """Concrete physical point for ``pos``. ``origin`` is the client origin of the target window."""
    if pos.mode == "current":
        return cursor
    dx, dy = (origin or (0, 0)) if pos.relative else (0, 0)
    if pos.mode == "points":
        x, y = pos.points[index % len(pos.points)]
        return x + dx, y + dy
    assert pos.area is not None
    ax, ay, width, height = pos.area
    return ax + dx + rng.randrange(width), ay + dy + rng.randrange(height)


def path_points(start: tuple[int, int], end: tuple[int, int], steps: int) -> list[tuple[int, int]]:
    """Intermediate points of a straight drag from start to end (end included)."""
    steps = max(1, steps)
    return [
        (round(start[0] + (end[0] - start[0]) * i / steps), round(start[1] + (end[1] - start[1]) * i / steps))
        for i in range(1, steps + 1)
    ]


def distance(a: tuple[int, int], b: tuple[int, int]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])
