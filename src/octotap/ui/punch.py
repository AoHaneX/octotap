"""A fist flies at the screen: reusable « punch » easter egg.

`PunchLabel` is a label that throws a punch when clicked; `punch(host, origin)` does the same from any code,
over any widget. To reuse it elsewhere, drop images in `assets/punch/` or pass your own `images`.
"""

from __future__ import annotations

import random
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QLabel, QWidget

from .theme import ASSETS

PUNCH_DIR = ASSETS / "punch"
PUNCH_SOUND = ASSETS / "sounds" / "punch.wav"
DURATION_MS = 1800  # the whole punch: flight, hold, fade
IMPACT, FADE = 0.12, 0.70  # shares of the duration: the fist flies in fast, stays, then fades out
FILL = (1.5, 2.1)  # final size, in short sides of the host: the image has margins and may run off the window
MAX_ANGLE = 35  # degrees of tilt either side, picked per punch
MAX_FISTS = 12  # spam-clicking stacks fists, but not without limit
START_SIDE = 28  # the fist leaves the mascot at about its size


def frame(p: float) -> tuple[float, float]:
    """How far the fist has flown (0 at the mascot, 1 landed) and its opacity at progress p in 0..1."""
    if p < IMPACT:
        return 1 - (1 - p / IMPACT) ** 3, 1.0  # fast start, hard stop: a blow, not a zoom
    return 1.0, 1.0 if p < FADE else max(0.0, 1.0 - (p - FADE) / (1 - FADE))


def play_punch() -> None:
    """Fire and forget; a missing sound device must never break the window."""
    if sys.platform != "win32":
        return  # shortcut: OctoTap is Windows-only; no sound elsewhere, add QSoundEffect if that changes
    import winsound

    try:  # SND_ASYNC cannot play from memory: it needs the file on disk
        winsound.PlaySound(str(PUNCH_SOUND), winsound.SND_FILENAME | winsound.SND_ASYNC)
    except (OSError, RuntimeError):
        pass


def punch_images(folder: Path = PUNCH_DIR) -> list[Path]:
    return sorted(folder.glob("*.webp"))


@dataclass
class Fist:
    pixmap: QPixmap
    origin: QPointF  # where it leaves from (the mascot)
    target: QPointF  # where it lands
    side: float  # final size
    angle: float
    mirror: bool
    born: float

    def progress(self, now: float) -> float:
        return (now - self.born) * 1000 / DURATION_MS


class PunchOverlay(QWidget):
    """Covers its host, lets clicks through, and draws every fist in flight."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.fists: list[Fist] = []
        self.timer = QTimer(self, interval=16)
        self.timer.timeout.connect(self._tick)
        self.hide()

    def throw(self, pixmap: QPixmap, origin: QPoint) -> Fist:
        self.setGeometry(self.parentWidget().rect())
        w, h = self.width(), self.height()
        fist = Fist(
            pixmap,
            QPointF(origin),
            QPointF(
                w * random.uniform(0.3, 0.7), h * random.uniform(0.35, 0.65)
            ),  # lands near the middle, never twice the same
            min(w, h) * random.uniform(*FILL),
            random.uniform(-MAX_ANGLE, MAX_ANGLE),
            random.random() < 0.5,
            time.monotonic(),
        )
        self.fists = [*self.fists, fist][-MAX_FISTS:]
        self.raise_()
        self.show()
        self.timer.start()
        return fist

    def _tick(self) -> None:
        now = time.monotonic()
        self.fists = [f for f in self.fists if f.progress(now) < 1]
        if not self.fists:
            self.timer.stop()
            self.hide()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)  # nearest-neighbour scaling (the default): the pixel art stays crisp
        now = time.monotonic()
        for fist in self.fists:
            flown, opacity = frame(min(fist.progress(now), 1.0))
            side = START_SIDE + (fist.side - START_SIDE) * flown
            centre = fist.origin + (fist.target - fist.origin) * flown
            painter.save()
            painter.setOpacity(opacity)
            painter.translate(centre)
            painter.rotate(fist.angle * flown)  # it straightens its tilt on the way in
            painter.scale(-1 if fist.mirror else 1, 1)
            painter.drawPixmap(QRectF(-side / 2, -side / 2, side, side), fist.pixmap, QRectF(fist.pixmap.rect()))
            painter.restore()


def punch(
    host: QWidget, origin: QPoint | None = None, images: Sequence[Path] | None = None, sound: bool = True
) -> PunchOverlay | None:
    """Throw a random fist over `host` (usually the window), from `origin` (host coordinates; default: its middle)."""
    choices = list(images) if images is not None else punch_images()
    if not choices:
        return None
    overlay = host.findChild(PunchOverlay)
    if overlay is None:
        overlay = PunchOverlay(host)
    overlay.throw(QPixmap(str(random.choice(choices))), host.rect().center() if origin is None else origin)
    if sound:
        play_punch()
    return overlay


class PunchLabel(QLabel):
    """A label (the mascot) that sends a fist from itself into the whole window when left-clicked."""

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            host = self.window()
            punch(host, self.mapTo(host, self.rect().center()))
            event.accept()
        else:
            super().mousePressEvent(event)
