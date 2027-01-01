"""Offline labels on synthetic controls. No desktop access or click dispatch."""

import io
import threading

import cairo

from codi_voice import bridge, markers, paths


def panel(dark, inverted, outline, size, duplicate=""):
    image = cairo.ImageSurface(cairo.FORMAT_RGB24, 840, 420)
    ctx = cairo.Context(image)

    def color(dark):
        ctx.set_source_rgb(*((0.06, 0.17, 0.13) if dark else (0.97, 0.98, 0.96)))

    color(dark)
    ctx.paint()
    ctx.select_font_face("DejaVu Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)

    def line(value, height):
        ext = ctx.text_extents(value)
        ctx.move_to(
            round(420 - ext.width / 2 - ext.x_bearing), round(height - ext.height / 2 - ext.y_bearing)
        )
        ctx.show_text(value)

    ctx.set_font_size(24)
    color(not dark)
    line("Example project", 50)

    def control(height, reverse, words):
        inside = bool(dark) ^ bool(reverse)
        color(inside)
        ctx.rectangle(124, height - 41, 592, 82)
        ctx.fill()
        if outline:
            color(not dark)
            ctx.set_line_width(3)
            ctx.rectangle(125, height - 40, 590, 80)
            ctx.stroke()
        ctx.set_font_size(size)
        color(not inside)
        line(words, height)

    control(186, inverted, "Save draft")
    if duplicate:
        control(322, duplicate == "mixed", "Save draft")
    out = io.BytesIO()
    image.write_to_png(out)
    return out.getvalue()


def main():
    assert paths.OCR.is_file()
    raw = bridge.Point("Save draft", 516, 488)
    stop = threading.Event()
    confirmed = []
    refused = []
    for size in (20, 30):
        for dark in (False, True):
            for inverse in (False, True):
                for outline in (False, True):
                    case = (dark, inverse, outline, size)
                    p = markers.refine(panel(*case), raw, stop)
                    if p.can_confirm:
                        assert 475 <= p.x <= 525 and 414 <= p.y <= 470, p
                        confirmed.append(case)
                    else:
                        refused.append(case)
    if refused:
        print("Manual review needed for dark, inverse, outlined, text size", refused)
    print(f"Centered {len(confirmed)} of 16 unique control labels. No click requested.")
    for case in (
        (False, False, True, 20),
        (True, False, True, 20),
        (False, True, False, 30),
        (True, True, False, 30),
    ):
        assert case in confirmed, case
    for dark in (False, True):
        for duplicate in ("matching", "mixed"):
            p = markers.refine(panel(dark, False, True, 30, duplicate), raw, stop)
            assert not p.can_confirm, (dark, duplicate, p)
        for label in ("Save", "Unknown"):
            p = markers.refine(panel(dark, False, True, 30), bridge.Point(label, 510, 440), stop)
            assert not p.can_confirm, (dark, label, p)
    print(
        "All duplicate, mixed-color duplicate, partial and absent label checks required manual placement."
    )


if __name__ == "__main__":
    main()
