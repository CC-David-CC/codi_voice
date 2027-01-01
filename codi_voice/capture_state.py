"""Capture telemetry uses independent device clocks and the written audio timeline."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass

from . import paths

RESERVE = 64 * 1024**2
STALL_SECONDS = 5.0
QUIET_SECONDS = 8.0


@dataclass
class Health:
    last_data: float = 0
    last_sound: float = 0
    clipped_until: float = 0

    def sample(self, elapsed, rms, block):
        self.last_data = elapsed
        if rms >= 0.001:
            self.last_sound = elapsed
        if rms >= 0.02 and len(block) >= 4:
            import numpy as np

            data = np.frombuffer(block[: len(block) & ~1], dtype="<i2")
            if np.count_nonzero((data >= 32700) | (data <= -32700)) >= max(2, len(data) * 0.002):
                self.clipped_until = elapsed + 2.0

    def stalled(self, now):
        return now - self.last_data >= STALL_SECONDS

    def describe(self, now):
        if self.stalled(now):
            return "stalled"
        if self.clipped_until > now:
            return "clipping"
        if now - self.last_sound >= QUIET_SECONDS:
            return "silent"
        return ""


class Controls:
    def __init__(self):
        self.paused = threading.Event()
        self.guard = None
        self.position = 0.0
        self.positions = {}
        self.remaining = 0
        self.health = {}
        self.warning = ""
        self.folder = None
        self.bookmarks = []

    def prepare(self, folder, devices):
        self.folder = folder
        self.health = {name: Health() for name in devices}

    def update(self, now, live, frames, allowance, free, rate, *, active_seconds=0):
        self.position = max(frames) / rate
        # Publish a complete snapshot. A bookmark must never mix meter ticks.
        self.positions = {
            name: count / rate
            for name, count in zip(self.health, frames, strict=True)
            if name in live and count
        }
        self.remaining = max(
            0,
            min(
                int(allowance - max(active_seconds, self.position)),
                (free - RESERVE) // (2 * rate * len(live)),
            ),
        )
        warnings = []
        for name, health in self.health.items():
            problem = health.describe(now) if name in live else "stopped"
            if problem:
                warnings.append(f"{name} {problem}")
        values = self.positions.values()
        if len(values) > 1 and max(values) - min(values) >= 0.5:
            warnings.append(f"Track times differ by {max(values) - min(values):.1f}s")
        self.warning = " · ".join(warnings)

    def bookmark(self):
        if not self.folder:
            return None
        positions = {key: round(at, 3) for key, at in self.positions.items()}
        if len(self.health) > 1 and (len(positions) < len(self.health) or len(set(positions.values())) > 1):
            if not positions:
                return None
            mark = positions
        else:
            mark = next(iter(positions.values()), round(self.position, 3))
        items = self.bookmarks + [mark]
        encoded = json.dumps(items, separators=(",", ":"))
        if len(encoded) > 1024**2 or len(items) > 50000:
            raise OSError("Too many bookmarks.")
        paths.write_private(self.folder / "bookmarks.json", encoded)
        self.bookmarks = items
        return max(positions.values(), default=self.position)
