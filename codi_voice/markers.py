"""Check a proposed marker against visible English text on this device."""

from __future__ import annotations

import os
import subprocess as sp
import time
from collections import defaultdict

from . import paths
from .bridge import Point
from .engine import check


def spans(rows, point, width, height):
    """Require a single nearby phrase. A model never certifies its own coordinates."""
    lines = defaultdict(list)
    for row in rows.splitlines():
        fields = row.split("\t", 11)
        if len(fields) != 12 or fields[0] != "5":
            continue
        x, y, w, h = map(int, fields[6:10])
        if not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
            continue
        lines[tuple(fields[1:5])].append(
            (fields[11].strip().casefold(), float(fields[10]), x, y, x + w, y + h)
        )
    words = point.label.casefold().split()
    if not words:
        return []
    matches = []
    for line in lines.values():
        for i in range(len(line) - len(words) + 1):
            span = line[i : i + len(words)]
            if [v[0] for v in span] != words:
                continue
            if any(
                b[2] - a[4] > 2 * max(a[5] - a[3], b[5] - b[3])
                for a, b in zip(span, span[1:], strict=False)
            ):
                continue
            # Don't certify part of a different phrase, e.g. Save in Save as.
            adjacent = []
            if i:
                adjacent.append((line[i - 1], span[0]))
            if i + len(words) < len(line):
                adjacent.append((span[-1], line[i + len(words)]))
            crowded = any(b[2] - a[4] <= max(a[5] - a[3], b[5] - b[3]) for a, b in adjacent)
            confident = not crowded and all(70 <= v[1] <= 100 for v in span)
            bounds = (
                min(v[2] for v in span),
                min(v[3] for v in span),
                max(v[4] for v in span),
                max(v[5] for v in span),
            )
            matches.append((bounds, confident))
    return matches


def find_label(rows, point, width, height, *alternatives):
    """All readings of the phrase must agree on one nearby, confident location."""
    found = None
    for report in (rows, *alternatives):
        matches = spans(report, point, width, height)
        if not matches:
            continue
        if len(matches) > 1 or not matches[0][1]:
            return point
        bounds = matches[0][0]
        if found is not None:
            # Small changes of an antialiased edge are fine. A second
            # location in another color or a distant label requires review.
            tolerance = max(3, (found[3] - found[1]) // 4)
            if any(abs(a - b) > tolerance for a, b in zip(found, bounds, strict=True)):
                return point
        else:
            found = bounds
    if found is None:
        return point
    x = round(500 * (found[0] + found[2]) / width)
    y = round(500 * (found[1] + found[3]) / height)
    if abs(x - point.x) > 155 or abs(y - point.y) > 155:
        return point
    return Point(point.label, x, y, "text")


def without_rules(ink):
    """Remove continuous border strokes from the OCR mask only."""
    import numpy as np

    out = ink.copy()
    for original, clean, limit in ((ink, out, 58), (ink.T, out.T, 54)):
        padded = np.pad(original, ((0, 0), (1, 1)))
        ys, xs = np.nonzero(padded[:, 1:] != padded[:, :-1])
        starts, ends = xs[::2], xs[1::2]
        for index in np.nonzero(ends - starts >= limit)[0]:
            clean[ys[2 * index], starts[index] : ends[index]] = False
    return out


def refine(png, point, stop):
    """Use in-memory OCR. Missing or ambiguous text requires manual placement."""
    if point is None or not png or not paths.OCR.is_file():
        return point
    import gi
    import numpy as np

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    check(stop)
    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    loader.write(png)
    loader.close()
    im = loader.get_pixbuf()
    w, h, channels = im.get_width(), im.get_height(), im.get_n_channels()
    pixels = np.ndarray(
        (h, w, channels), np.uint8, buffer=im.get_pixels(), strides=(im.get_rowstride(), channels, 1)
    )
    # Drop faint decorative lines that can hide button text from sparse OCR.
    brightness = pixels[:, :, :3].mean(axis=2)
    dark = np.median(brightness) < 128
    ink = (brightness > 140) if dark else (brightness < 120)
    clean = without_rules(ink)
    inverse = without_rules(brightness < 120 if dark else brightness > 140)
    layouts = [ink]
    if not np.array_equal(clean, ink):
        layouts.append(clean)
    if np.any(inverse):
        layouts.append(inverse)
    root = paths.OCR.parents[1]
    env = {
        "PATH": os.defpath,
        "LC_ALL": "C.UTF-8",
        "OMP_THREAD_LIMIT": "1",
        "LD_LIBRARY_PATH": str(root / "lib/x86_64-linux-gnu"),
        "TESSDATA_PREFIX": str(root / "share/tesseract-ocr/5/tessdata"),
    }
    try:
        deadline = time.monotonic() + 5
        readings = []
        for layout in layouts:
            check(stop)
            left = deadline - time.monotonic()
            if left <= 0:
                return point
            pgm = f"P5\n{w} {h}\n255\n".encode("ascii") + np.where(layout, 0, 255).astype("uint8").tobytes()
            report = sp.run(
                [paths.OCR, "stdin", "stdout", "--psm", "11", "-l", "eng", "tsv"],
                input=pgm,
                env=env,
                stdout=sp.PIPE,
                stderr=sp.DEVNULL,
                timeout=left,
                check=True,
            )
            check(stop)
            readings.append(report.stdout.decode())
        return find_label(readings[0], point, w, h, *readings[1:])
    except ValueError, OSError, sp.SubprocessError:
        return point
