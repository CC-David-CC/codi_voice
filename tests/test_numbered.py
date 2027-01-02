"""Bounded speech, coordinate conversion and untrusted accessibility metadata."""

import json
import math
import unittest
from dataclasses import replace

from codi_voice import control_scan, numbered


def item(n=1, *, label="Open", rect=None):
    return [":1.7", "/frame", f"/node/{n}", "Button", label, rect or [20 * n, 10, 18, 15], 0]


def decode(*rows):
    return numbered.decode(json.dumps(rows), 640, 360)


class Speech(unittest.TestCase):
    def test_only_standalone_requests(self):
        for s in ("Show numbers.", "Show control numbers", "Codi, number the controls!"):
            self.assertTrue(numbered.show_request(s))
        for s in (
            None,
            "show numbers on my receipt",
            "do not show numbers",
            "numbers",
            "Show numbers and click 2",
        ):
            self.assertFalse(numbered.show_request(s))

    def test_numbers(self):
        self.assertEqual(len(numbered.NUMBER), 60)
        for n in range(1, 61):
            self.assertEqual(numbered.number(f"Tap #{n}."), n)
        for word, n in numbered.NUMBER.items():
            self.assertEqual(numbered.number(f"Codi, number {word}."), n)
        self.assertEqual(numbered.number("Review control fifty-nine!"), 59)
        self.assertEqual(numbered.number("three"), 3)
        for s in (
            "",
            "0",
            "0003",
            "61",
            "sixty one",
            "no, two",
            "yes",
            "then click 1",
            "three or four",
            "unselect number 3",
            "3.5",
            "-3",
            "3 times",
            "four hundred",
            "42 and submit",
            True,
            "9" * 91,
        ):
            self.assertIsNone(numbered.number(s), s)


class Metadata(unittest.TestCase):
    def test_distinct_controls_with_duplicate_names(self):
        left, right, below = decode(item(8), item(1), item(3, rect=[0, 29, 30, 24]))
        self.assertEqual([i.path for i in (left, right, below)], ["/node/1", "/node/8", "/node/3"])
        self.assertEqual(left.name, right.name)
        self.assertNotEqual(left.point(640, 360), right.point(640, 360))
        self.assertNotEqual(left, replace(left, states=1))
        self.assertNotEqual(left, replace(left, path="/new"))
        self.assertNotEqual(left, replace(left, name="Update"))

    def test_invalid_payload(self):
        for field, bad in (
            (0, ""),
            (0, "browser"),
            (1, "frame"),
            (2, "/frame"),
            (2, None),
            (3, "Text"),
            (3, "Password"),
            (4, " may"),
            (4, "W" * 81),
            (4, "RTL\u202e"),
            (4, "New\nline"),
            (5, [0, 0, True, 23]),
            (5, [0, 0, 99]),
            (5, [-1, 2, 30, 30]),
            (5, [0, 0, 641, 10]),
            (5, [620, 0, 22, 10]),
            (5, [0, 340, 10, 21]),
            (5, [0, 0, 7, 7]),
            (6, True),
            (6, -1),
            (6, 32),
        ):
            example = item()
            example[field] = bad
            with self.assertRaises(ValueError, msg=repr(example)):
                decode(example)
        for corrupt in (b"{}", "[" * 131073, b"\xff", json.dumps([item()] * 61)):
            with self.assertRaises(ValueError):
                numbered.decode(corrupt, 640, 360)
        other = item(2)
        other[0] = ":1.8"
        with self.assertRaises(ValueError):
            decode(item(), other)
        with self.assertRaises(ValueError):
            decode(item(), item())

    def test_overlapping_centres_not_offered(self):
        self.assertEqual(decode(item(), item(2, rect=[20, 10, 18, 15])), ())
        self.assertEqual(len(decode(item(), item(2, rect=[60, 0, 45, 35]), item(3))), 2)

    def test_coordinates_and_rounding(self):
        c = decode(item())[0]
        point = c.point(640, 360)
        self.assertTrue(point.can_confirm)
        self.assertEqual((point.x, point.y), (45, 49))
        with self.assertRaises(ValueError):
            replace(c, rect=(1, 0, 8, 8)).point(10000, 10000)

    def test_decorated_and_mixed_scale_extents(self):
        client = (40, 110, 1540, 860)
        border = (6, 6, 44, 6)
        self.assertEqual(control_scan.units(client, client, border, 2), 1)
        self.assertEqual(control_scan.units((20, 55, 770, 430), client, border, 2), 2)
        self.assertEqual(control_scan.units((17, 33, 776, 455), client, border, 2), 2)
        self.assertIsNone(control_scan.units((17, 33, 776, 412), client, border, 2))

    def test_separate_badges_or_list_only(self):
        controls = decode(*(item(n + 1) for n in range(numbered.PAGE)))
        dots = numbered.badges(controls, 640, 360, 320, 180)
        self.assertEqual(len(dots), len(controls))
        for i, (x, y) in enumerate(dots):
            self.assertTrue(22 <= x <= 298 and 22 <= y <= 158)
            for pos in dots[i + 1 :]:
                self.assertGreaterEqual(math.dist((x, y), pos), 46)
        self.assertEqual(numbered.badges(controls, 640, 360, 55, 56), ())
        with self.assertRaises(ValueError):
            numbered.badges(controls * 2, 640, 360, 640, 360)
