"""Check exact quotation binding independently of model accuracy."""

import copy
import json
import threading
import unittest
from unittest.mock import Mock

from codi_voice import evidence, projects

HEADER = "[00:11 · Morgan (Speaker 2) · Microphone] "
LINES = ("We agreed to use blue.", "I’ll bring the cameras on Friday.", "Who will sign?")
SOURCE = {"id": "first", "source": "Microphone", "path": "test.wav", "offset": 0, "time": "00:11"}


def meeting(lines=LINES):
    model = Mock()
    model.complete.return_value = json.dumps(
        {"items": [{"line": n, "category": "Decisions"} for n in range(1, len(lines) + 1)]}
    )
    text = HEADER + " ".join(lines)
    links = [dict(SOURCE)]
    notes, proofs = evidence.generate(model, text, links, threading.Event())
    return dict(text=text, links=links, notes=notes, evidence=proofs, memo="")


def edited(doc, text, links=None):
    if links is None:
        links = doc["links"]
    notes, proofs = evidence.revise(text, links, doc)
    updated = dict(doc, text=text, links=links, notes=notes, evidence=proofs)
    assert evidence.verified(updated)
    return updated


class Notes(unittest.TestCase):
    def test_same_turn_has_independently_selectable_citations(self):
        doc = meeting()
        self.assertEqual(projects.document(projects.pack(doc)), doc)
        choices = {evidence.key(p): p["category"] for p in doc["evidence"]}
        self.assertEqual(list(choices.values()), ["Decisions", "Action items", "Open questions"])
        self.assertEqual({ref["uid"] for ref in doc["evidence"]}, {"first"})
        parts = list(evidence.passages(doc["text"], doc["links"], doc["evidence"]))
        self.assertEqual([r["quote"] for r in parts], list(LINES))
        choices.pop(evidence.key(parts[0]))
        choices[evidence.key(parts[2])] = "Key points"
        notes, proofs = evidence.reviewed(parts, choices)
        self.assertNotIn("blue", notes)
        self.assertIn("cameras", notes)
        self.assertTrue(evidence.verified(dict(doc, notes=notes, evidence=proofs)))
        self.assertEqual(proofs[0]["category"], "Key points")

    def test_abbreviations_numbers_and_urls_are_intact(self):
        first = "Dr. Trajkova will review quarterly results at https://sample.test/v1.2."
        second = "Q. Li has $4.60."
        third = "How about 4 p.m. on Friday?"
        rows = evidence.passages(" ".join((first, second, third)), [])
        self.assertEqual([v["quote"] for v in rows], [first, second, third])

    def test_edited_sentence_does_not_inherit_nearby_review(self):
        doc = meeting()
        shifted = "🖥️ Discussion\n"
        links = [dict(SOURCE, offset=len(shifted))]
        text = shifted + HEADER.replace("Morgan", "Ana") + "A new idea. " + " ".join(reversed(LINES))
        same = edited(doc, text, links)
        self.assertNotIn("new idea", same["notes"])
        self.assertIn("Ana", same["notes"])
        self.assertEqual([r["category"] for r in same["evidence"]], list(evidence.SECTIONS[1:]))
        result = edited(same, text.replace("bring", "never bring"))
        self.assertNotIn("cameras", result["notes"])
        self.assertEqual(len(result["evidence"]), 2)
        self.assertFalse(edited(same, text.replace("00:11", "00:12"))["evidence"])
        self.assertFalse(edited(same, text, [dict(links[0], id="second")])["evidence"])
        duplicate = edited(doc, doc["text"] + " " + LINES[0])
        self.assertNotIn("blue", duplicate["notes"])

    def test_whole_quoted_turn_remains_reviewable(self):
        doc = meeting()
        old = list(evidence.entries(doc["text"], doc["links"]))
        doc["notes"], doc["evidence"] = evidence.reviewed(old, {0: "Key points"})
        self.assertTrue(evidence.verified(doc))
        self.assertEqual(list(evidence.passages(doc["text"], doc["links"], doc["evidence"])), old)
        self.assertEqual(
            edited(doc, doc["text"].replace("Morgan", "Rae"))["notes"],
            doc["notes"].replace("Morgan", "Rae"),
        )

    def test_additive_review_preserves_existing_turn_and_speaker_link(self):
        doc = meeting()
        proposed = doc["evidence"]
        rows = list(evidence.entries(doc["text"], doc["links"]))
        doc["notes"], doc["evidence"] = evidence.reviewed(rows, {0: "Key points"})
        additions, combined = evidence.combine(doc, proposed)
        self.assertEqual(additions, ("", []))
        self.assertEqual(combined, (doc["notes"], doc["evidence"]))
        doc["text"] += "\nWho will host?"
        new = list(evidence.passages(doc["text"], doc["links"]))[-1]
        additions, combined = evidence.combine(doc, [*proposed, dict(new, category="Open questions")])
        self.assertEqual(len(additions[1]), 1)
        self.assertEqual(len(combined[1]), 2)
        self.assertEqual(combined[1][0]["uid"], "first")
        self.assertEqual(combined[1][1]["uid"], "")
        self.assertTrue(evidence.verified(dict(doc, notes=combined[0], evidence=combined[1])))

    def test_prior_unlinked_notes_need_an_explicit_replacement(self):
        doc = meeting()
        old = dict(doc, notes="Earlier free text", evidence=[])
        self.assertEqual(evidence.combine(old, doc["evidence"]), (("", []), (old["notes"], [])))

    def test_single_line_correction_replacement_and_expansion(self):
        doc = meeting((LINES[1],))
        for new in ("I’ll never bring the cameras on Friday.", "Let’s do something else."):
            self.assertFalse(edited(doc, HEADER + new)["evidence"])
        corrected = edited(doc, doc["text"].replace("cameras", "new cameras"))
        self.assertIn("new cameras", corrected["notes"])
        appended = edited(corrected, corrected["text"] + " A new idea.")
        self.assertNotIn("new idea", appended["notes"])
        self.assertIn("new cameras", appended["notes"])

    def test_corrupt_ranges_duplicate_proofs_and_changed_quotes_fail(self):
        for value in ([False, 1], [0, 3], [7, 4], ["1"], {}, [1, 9000]):
            doc = meeting()
            doc["evidence"][0]["span"] = value
            with self.assertRaises(projects.Unreadable):
                projects.document(projects.pack(doc))
        doc = meeting()
        doc["evidence"].append(copy.deepcopy(doc["evidence"][1]))
        self.assertFalse(evidence.verified(doc))
        doc = meeting()
        doc["notes"] = doc["notes"].replace("blue", "pink")
        self.assertFalse(evidence.verified(doc))

    def test_clear_cues_do_not_require_a_good_model_guess(self):
        for line in (
            "David agreed to bring the cameras on Friday.",
            "Morgan will review the design on Friday.",
            "I'll send a link.",
            "We’ll prepare a report.",
        ):
            self.assertEqual(evidence.classify(line, None), "Action items")
        for line in ("The team agreed on blue.", "Team agreed to use blue.", "We approved the proposal."):
            self.assertEqual(evidence.classify(line, "Action items"), "Decisions")
        for line in (
            "I won't send it.",
            "I will send if you agree.",
            "I’ll never sign.",
            "We might agree.",
            "“I will sign,” she said.",
            "Will we approve that",
        ):
            self.assertEqual(evidence.classify(line, "Action items"), "Key points")
            self.assertIsNone(evidence.classify(line, None))
        self.assertEqual(evidence.classify("I will sign?", "Decisions"), "Open questions")
