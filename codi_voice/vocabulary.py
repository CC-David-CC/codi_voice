"""User-reviewed spelling preferences. Hints and explicit aliases serve different purposes."""

from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field

from . import config, paths, policy

DEVELOPMENT = """QCodex = cue codex | q codecs | q-code x
Qwen
llama.cpp = llama dot c p p | llama dot cpp
Codi Voice
SolidCraft = solid craft
WordCraft = word craft
SoundCraft = sound craft"""
MAX_HINT = 480


def clean(value, limit):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()


def terms(text):
    """A line is an exact spelling, optionally followed by spoken aliases."""
    if not isinstance(text, str) or len(text) > 12000:
        raise ValueError("Use a dictionary under 12,000 characters.")
    result = {}
    aliases_seen = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        name, eq, aliases = line.partition("=")
        name = name.strip()
        forms = [s.strip() for s in aliases.split("|")] if eq else []
        if not clean(name, 72) or "|" in name or any(not clean(s, 72) for s in forms):
            raise ValueError(f"Check dictionary line {n}. Use up to 72 characters per term or alias.")
        if len(forms) > 8 or len(result) >= 160:
            raise ValueError("Use up to 8 alternatives per term and 160 terms per dictionary.")
        if not any(s.isalnum() for s in name) or not all(any(c.isalnum() for c in s) for s in forms):
            raise ValueError(f"Add a word or number on dictionary line {n}.")
        if name in result:
            raise ValueError(f"Duplicate term on line {n}. Add alternate forms on the same line.")
        for value in (name, *forms):
            if aliases_seen.setdefault(value.casefold(), name) != name:
                raise ValueError(f"An alternate spelling on line {n} belongs to another term.")
        result[name] = forms
    return result


def corrections(before, after):
    """Only small replacement pairs from a reviewed draft qualify as suggestions."""
    if not before or not after or max(len(before), len(after)) > 5000 or before == after:
        return []
    left, right = before.split(), after.split()
    if len(left) > 500 or len(right) > 500:
        return []
    found = []
    for tag, a, b, x, y in difflib.SequenceMatcher(None, left, right).get_opcodes():
        if tag != "replace" or max(b - a, y - x) > 3:
            continue
        heard, intended = (" ".join(v).strip('.,:!?;"’‘“”()[]') for v in [left[a:b], right[x:y]])
        if heard == intended or not all(
            2 <= len(s) <= 48 and re.fullmatch(r"[\w.'’ +#-]+", s) and any(c.isalpha() for c in s)
            for s in (heard, intended)
        ):
            continue
        found.append((heard, intended))
    return list(dict.fromkeys(found))[:6]


def default_projects():
    return {"Development": DEVELOPMENT}


@dataclass
class Vocabulary:
    personal: str = ""
    projects: dict = field(default_factory=default_projects)
    active: str = ""
    learn: bool = False
    candidates: Counter = field(default_factory=Counter)
    document: config.Document | None = field(default=None, compare=False, repr=False)

    @staticmethod
    def source():
        return config.Document(paths.SETTINGS.parent / "vocabulary.json", 3 * 1024**2)

    @classmethod
    def load(cls):
        if not policy.allowed("dictionary"):
            return cls(projects={})
        source = cls.source()
        if source.raw is None and not source.blocked:
            return cls(document=source)
        try:
            data = source.load()
            projects = data["projects"]
            if (
                not isinstance(projects, dict)
                or len(projects) > 50
                or not all(clean(k, 40) for k in projects)
            ):
                raise ValueError()
            for body in [data["personal"], *projects.values()]:
                terms(body)
            active = data["active"] if data["active"] in projects else ""
            result = cls(
                data["personal"],
                projects,
                active,
                policy.allowed("learn_words") and data.get("learn") is True,
                document=source,
            )
            if result.learn:
                for scope, a, b, n in data.get("suggestions", [])[:80]:
                    if (
                        (not scope or scope in projects)
                        and clean(a, 48)
                        and clean(b, 48)
                        and type(n) is int
                        and n > 0
                    ):
                        result.candidates[(scope, a, b)] = n
            return result
        except ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError:
            source.repair = True
            return cls(document=source)

    def save(self):
        policy.require("dictionary")
        if self.learn:
            policy.require("learn_words")
        if (
            len(self.projects) > 50
            or not all(clean(k, 40) for k in self.projects)
            or (self.active and self.active not in self.projects)
        ):
            raise ValueError("Use up to 50 projects with names of 1–40 characters.")
        for body in [self.personal, *self.projects.values()]:
            terms(body)
        if not self.learn:
            self.candidates.clear()
        suggestions = [
            [scope, a, b, n]
            for (scope, a, b), n in self.candidates.most_common(80)
            if not scope or scope in self.projects
        ]
        data = dict(
            personal=self.personal,
            projects=self.projects,
            active=self.active,
            learn=self.learn,
            suggestions=suggestions,
        )
        if self.document is None:
            self.document = self.source()
        self.document.save(data)

    def selected(self):
        if not policy.allowed("dictionary"):
            return
        # First definition wins in a project, including duplicate personal aliases.
        yield from terms(self.projects.get(self.active, "")).items()
        yield from terms(self.personal).items()

    def prompt(self):
        hints = {}
        for spelling, _ in self.selected():
            hints.setdefault(spelling.casefold(), spelling)
            if len(", ".join(hints.values()).encode()) + 1 > MAX_HINT:
                hints.popitem()
                break
        return ", ".join(hints.values()) + "." if hints else ""

    def apply(self, text):
        if not self.personal and not self.active:
            return text
        changes = {}
        for name, alternates in self.selected():
            for form in [name, *alternates]:
                changes.setdefault(form.casefold(), name)
        if not changes:
            return text
        # Replace only complete forms, longest first, without feeding the result
        # through subsequent rules or interpreting backreferences in a name.
        pattern = (
            r"(?<!\w)(?:"
            + "|".join(re.escape(s) for s in sorted(changes, key=len, reverse=True))
            + r")(?!\w)"
        )
        return re.sub(pattern, lambda m: changes.get(m[0].casefold(), m[0]), text, flags=re.I)

    def observe(self, before, after):
        if not self.learn or not policy.allowed("learn_words") or not policy.allowed("dictionary"):
            return
        for heard, spelling in corrections(before, after):
            if self.apply(heard) != spelling:
                self.candidates[(self.active, heard, spelling)] += 1
        self.candidates = Counter(dict(self.candidates.most_common(80)))
        self.save()

    def suggestions(self):
        return [
            (a, b)
            for (scope, a, b), n in self.candidates.most_common()
            if scope == self.active and n >= 2 and self.apply(a) != b
        ]

    def set_current(self, text):
        terms(text)
        if self.active:
            self.projects[self.active] = text
        else:
            self.personal = text

    def accept(self, pairs):
        """Apply the reviewed choices together, rejecting conflicting replacements."""
        body = self.projects[self.active] if self.active else self.personal
        if not pairs:
            return
        items = terms(body)
        for heard, preferred in pairs:
            forms = items.setdefault(preferred, [])
            if heard.casefold() != preferred.casefold() and heard not in forms:
                forms.append(heard)
        self.set_current(
            "\n".join(name + (" = " + " | ".join(forms) if forms else "") for name, forms in items.items())
        )
        for a, b in pairs:
            self.candidates.pop((self.active, a, b), None)
