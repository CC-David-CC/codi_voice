"""Score human-transcribed AMI meetings without distributing recordings or transcripts."""

from __future__ import annotations

import re
import zipfile
from collections import Counter
from xml.etree import ElementTree

import numpy as np
from rapidfuzz.distance import Levenshtein


def tokens(text):
    return re.findall("[a-z0-9']+", text.casefold().replace("’", "'").replace("‘", "'"))


def reference(archive, name):
    if not re.fullmatch(r"[A-Za-z0-9]+", name):
        raise ValueError("Invalid meeting identifier.")
    speech = []
    with zipfile.ZipFile(archive) as z:
        members = sorted(
            entry
            for entry in z.namelist()
            if entry.startswith("words/" + name + ".") and entry.endswith(".words.xml")
        )
        for k, member in enumerate(members):
            if z.getinfo(member).file_size > 32 * 1024**2:
                raise ValueError("Oversized annotation file.")
            for word in ElementTree.fromstring(z.read(member)):
                if word.tag != "w" or "punc" in word.attrib or "trunc" in word.attrib:
                    continue
                a, b = float(word.get("starttime")), float(word.get("endtime"))
                if b >= a:
                    speech.extend((a, b, k, w) for w in tokens(word.text or ""))
    if not speech or len(members) > 10:
        raise ValueError("Choose a reference containing 1–10 speakers.")
    return sorted(speech, key=lambda x: x[0])


def assign(votes, n, ids):
    # Maximum one-to-one matching permits systems to miss or split a voice.
    # Extra output clusters cannot all map to a single correct person.
    candidates = {0: (0, {})}
    for label in sorted(ids):
        for mask, (score, choice) in list(candidates.items()):
            for speaker in range(n):
                bit = 1 << speaker
                total = score + votes[label, speaker]
                if not (mask & bit) and total > candidates.get(mask | bit, (-1, None))[0]:
                    candidates[mask | bit] = total, {**choice, label: speaker}
    return max(candidates.values(), key=lambda x: x[0])[1]


def align(ref, spans):
    n = max(r[2] for r in ref) + 1
    # True words with a midpoint in another speaker's word are tagged as simultaneous.
    midpoints = np.array([(a + b) / 2 for a, b, _, _ in ref])
    labels = np.array([k for _, _, k, _ in ref])
    truth = np.zeros((len(ref), n), bool)
    order = midpoints.argsort()
    times = midpoints[order]
    for a, b, k, _ in ref:
        truth[order[times.searchsorted(a) : times.searchsorted(b)], k] = True
    ids = set(k for a, b, k in spans)
    active = [set() for _ in ref]
    votes = Counter()
    for a, b, k in spans:
        for j in order[times.searchsorted(a) : times.searchsorted(b)]:
            if k not in active[j]:
                votes[k, int(labels[j])] += 1
                active[j].add(k)
    mapping = assign(votes, n, ids)
    overlap = truth.sum(axis=1) > 1
    result = Counter(samples=len(ref), joined=int(overlap.sum()), voices=len(ids))
    for i, actual in enumerate(labels):
        found = {mapping.get(k, -1) for k in active[i]}
        if actual in found:
            result["hit"] += 1
            if overlap[i]:
                result["joined_hit"] += 1
        if not found:
            result["miss"] += 1
        if len(found) > 1:
            result["multiple"] += 1
    return result, mapping, overlap


def words(ref, output, mapping, overlap):
    actual = [(word, who) for _, who, text in output for word in tokens(text)]
    left = [w for a, b, k, w in ref]
    right = [w for w, _ in actual]
    score = Counter(
        words=len(left),
        produced=len(right),
        errors=Levenshtein.distance(left, right),
        overlap=int(overlap.sum()),
    )
    for op, i, j, x, _ in Levenshtein.opcodes(left, right):
        if op != "equal":
            continue
        for k in range(i, j):
            who = actual[x + k - i][1]
            score["aligned"] += 1
            if mapping.get(who) == ref[k][2]:
                score["right"] += 1
                score["right_overlap"] += int(overlap[k])
            elif not isinstance(who, int):
                score["unknown"] += 1
            else:
                score["wrong"] += 1
    return score


def summary(stats):
    if stats["words"]:
        n = stats["words"]
        return dict(
            reference=n,
            output=stats["produced"],
            aligned=stats["aligned"],
            wer=round(stats["errors"] * 100 / n, 2),
            matched_and_labeled=round(stats["right"] * 100 / n, 2),
            simultaneous_reference=stats["overlap"],
            simultaneous_matched_and_labeled=round(
                stats["right_overlap"] * 100 / max(1, stats["overlap"]), 2
            ),
        )
    return dict(
        speaker_count=stats["voices"], speaker_present=round(100 * stats["hit"] / stats["samples"], 2)
    )
