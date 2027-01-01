"""Check a proposed marker against visible English text on this device."""

from __future__ import annotations

import os
import subprocess as sp
from collections import defaultdict

from . import paths
from .bridge import Point
from .engine import check


def find_label(rows, point, width, height):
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
            matches.append(span)
    if len(matches) != 1 or any(not 70 <= v[1] <= 100 for v in matches[0]):
        return point
    match = matches[0]
    x = round(500 * (min(v[2] for v in match) + max(v[4] for v in match)) / width)
    y = round(500 * (min(v[3] for v in match) + max(v[5] for v in match)) / height)
    if abs(x - point.x) > 155 or abs(y - point.y) > 155:
        return point
    return Point(point.label, x, y, "text")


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
    pgm = f"P5\n{w} {h}\n255\n".encode("ascii") + np.where(ink, 0, 255).astype("uint8").tobytes()
    root = paths.OCR.parents[1]
    env = {
        "PATH": os.defpath,
        "LC_ALL": "C.UTF-8",
        "OMP_THREAD_LIMIT": "1",
        "LD_LIBRARY_PATH": str(root / "lib/x86_64-linux-gnu"),
        "TESSDATA_PREFIX": str(root / "share/tesseract-ocr/5/tessdata"),
    }
    try:
        report = sp.run(
            [paths.OCR, "stdin", "stdout", "--psm", "11", "-l", "eng", "tsv"],
            input=pgm,
            env=env,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
            timeout=5,
            check=True,
        )
        check(stop)
        return find_label(report.stdout.decode(), point, w, h)
    except ValueError, OSError, sp.SubprocessError:
        return point
