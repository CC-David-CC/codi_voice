"""Deterministic English dictation tools. No spoken phrase sends or executes text."""

from __future__ import annotations

import re
from dataclasses import dataclass

STYLES = {
    "natural": "Natural",
    "punctuation": "Spoken punctuation",
    "file": "Filename",
    "code": "Code identifier",
    "url": "Web address",
    "number": "Number",
}
EXAMPLES = {
    "natural": "Speak normally. Review automatic punctuation before copying or pasting.",
    "punctuation": "Try “Hello comma Alex period new paragraph see you soon exclamation mark”.",
    "file": "Try “meeting notes dot pdf” for meeting_notes.pdf.",
    "code": "Try “project underscore ID dot value” for project_id.value.",
    "url": "Try “example dot org slash news” for example.org/news. Check case in the path.",
    "number": "Try “zero four two” for 042 or “three hundred and five point six” for 305.6.",
}

PUNCTUATION = {
    "new paragraph": "\n\n",
    "new line": "\n",
    "line break": "\n",
    "question mark": "?",
    "exclamation mark": "!",
    "exclamation point": "!",
    "comma": ",",
    "period": ".",
    "full stop": ".",
    "colon": ":",
    "semicolon": ";",
    "open parenthesis": "(",
    "close parenthesis": ")",
    "open quote": "“",
    "close quote": "”",
    "dash": "—",
    "ellipsis": "…",
}
SYMBOLS = {
    "forward slash": "/",
    "slash": "/",
    "backslash": "\\",
    "dot": ".",
    "period": ".",
    "underscore": "_",
    "under score": "_",
    "hyphen": "-",
    "dash": "-",
    "plus": "+",
    "colon": ":",
    "question mark": "?",
    "equals": "=",
    "at sign": "@",
    "hash": "#",
    "percent": "%",
    "ampersand": "&",
    "open parenthesis": "(",
    "close parenthesis": ")",
    "open bracket": "[",
    "close bracket": "]",
    "space": " ",
}
SMALL = dict(
    zip(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(),
        range(20),
        strict=True,
    )
)
TENS = dict(
    zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10), strict=True)
)
DIGITS = {**{v: str(n) for v, n in SMALL.items() if n < 10}, "oh": "0"}


def _pattern(mapping):
    return re.compile(
        r"(?<!\w)(" + "|".join(re.escape(k) for k in sorted(mapping, key=len, reverse=True)) + r")(?!\w)",
        re.I,
    )


MARKS = _pattern(PUNCTUATION)
STYLE_HINTS = {
    "natural": "Codi, replace, with, scratch that, new paragraph, new line.",
    "punctuation": "Spoken punctuation, comma, period, new paragraph, new line, question mark, exclamation mark, open quote, close quote.",
    "file": "Filename, underscore, dash, period, dot, PDF, CSV, PNG.",
    "code": "Identifiers, underscore, dot, ID, open bracket, close bracket.",
    "url": "Web address, HTTPS colon slash slash www dot, dot com, dot org, slash, question mark, equals.",
    "number": "Digits, zero, one, two, three, four, five, six, seven, eight, nine, decimal point.",
}


def hints(style, words, commands):
    extra = STYLE_HINTS[style] if style != "natural" or commands else ""
    return " ".join(x for x in [words.prompt(), extra] if x)


SIGNS = _pattern(SYMBOLS)
COMMAND = re.compile(r"^(?:codi(?: voice)?|cody|kodi|codie)\b[,\s.:!-]+(.+?)\s*[.?!]*$", re.I)


def punctuate(text):
    # Discard ASR-inserted punctuation next to a spoken mark, not punctuation
    # in unrelated words such as a decimal or an abbreviation.
    parts = MARKS.split(text)
    if len(parts) == 1:
        return text
    result = ""
    for i, part in enumerate(parts):
        if i % 2:
            mark = PUNCTUATION[part.lower()]
            if mark in ("(", "“", "—") and result and not result.endswith(("\n", " ")):
                result += " "
            result += mark
        else:
            if i:
                part = part.lstrip(" .,!?;:")
            if i < len(parts) - 1:
                before_break = PUNCTUATION[parts[i + 1].lower()].startswith("\n")
                part = part.rstrip(" ," if before_break else " .,!?;:")
            if part:
                if result and not result.endswith(("\n", "(", "“")):
                    result += " "
                if not result or result.endswith(("\n", ". ", "? ", "! ")):
                    part = part[:1].upper() + part[1:]
                result += part
    return result


def _digits(parts):
    if not parts or not all(part in DIGITS or (part.isascii() and part.isdigit()) for part in parts):
        raise ValueError("Use digits, a number under one million or a decimal.")
    return "".join(DIGITS.get(part, part) for part in parts)


def _hundreds(parts):
    if not parts:
        raise ValueError("Say the whole number.")
    if len(parts) == 1 and parts[0].isdigit() and parts[0].isascii() and len(parts[0]) <= 3:
        return int(parts[0])
    scale = 0
    if len(parts) >= 2 and parts[1] == "hundred" and parts[0] in DIGITS and DIGITS[parts[0]] != "0":
        scale = int(DIGITS[parts[0]]) * 100
        parts = parts[2:]
        if not parts:
            return scale
        if parts[0] == "and":
            parts = parts[1:]
    if len(parts) == 1 and parts[0] in SMALL:
        return scale + SMALL[parts[0]]
    if parts and parts[0] in TENS:
        if len(parts) == 1:
            return scale + TENS[parts[0]]
        if len(parts) == 2 and parts[1] in DIGITS and DIGITS[parts[1]] != "0":
            return scale + TENS[parts[0]] + int(DIGITS[parts[1]])
    raise ValueError("Check this number. Say individual digits if needed.")


def number(text):
    lower = text.strip().lower().rstrip(".!?")
    lower = re.sub(r"(?<=\d),(?=\d{3}(?:,|\b))", "", lower)
    lower = re.sub(r"(?<=[a-z0-9]),\s+(?=[a-z0-9])", " ", lower)
    sign = ""
    if lower.startswith(("minus ", "negative ", "-")):
        sign = "-"
        lower = re.sub(r"^(?:minus |negative |-)\s*", "", lower)
    lower = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", lower)
    words = lower.replace(".", " point ").split()
    if "point" in words:
        idx = words.index("point")
        decimal = "." + _digits(words[idx + 1 :])
        words = words[:idx] or ["zero"]
    else:
        decimal = ""
    if "thousand" in words:
        idx = words.index("thousand")
        whole = _hundreds(words[:idx]) * 1000
        rest = words[idx + 1 :]
        if rest:
            whole += _hundreds(rest[1:] if rest[0] == "and" else rest)
        value = str(whole)
    else:
        try:
            value = _digits(words)
        except ValueError:
            value = str(_hundreds(words))
    return sign + value + decimal


def technical(text, style):
    """Spoken tokens become literal text only. Never open a path or URL."""
    text = text.strip().rstrip(".,!")
    if not text or len(text) > 800 or not text.isprintable():
        raise ValueError("Use a short, single-line name or address.")
    if style == "url":
        text = re.sub(
            r"^h\s*t\s*t\s*p(?:\s*s)?\b", lambda m: "".join(m[0].split()).lower(), text, flags=re.I
        )
        text = re.sub(r"\bdouble slash\b", "slash slash", text, flags=re.I)
    if style == "file":
        text = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", "_", text)
        text = re.sub(r"(?<=\.)([a-zA-Z](?:\s+[a-zA-Z]){1,5})$", lambda m: m[1].replace(" ", ""), text)
    bits = SIGNS.split(text)
    parts = []
    for i, part in enumerate(bits):
        if i % 2:
            parts.append(SYMBOLS[part.lower()])
            continue
        words = part.strip(" ,").split()
        if style == "url":
            parts.append("".join(words))
        else:
            if words and all(len(w) == 1 and w.isalpha() for w in words):
                words = ["".join(words)]
            parts.append("_".join(words).lower())
    value = "".join(parts)
    if style == "url":
        origin, sep, path = value.partition("://")
        if not sep:
            path, origin = value, ""
        host, boundary, rest = re.match(r"([^/?#]*)([/?#]?)(.*)", path).groups()
        value = (origin.lower() + sep if sep else "") + host.lower() + boundary + rest
        if not host or " " in value:
            raise ValueError("Check the host name and any spaces in the address.")
    if not value.strip():
        raise ValueError("Say a name or address first.")
    return value


def format_text(text, style):
    if style == "natural":
        return text
    if style == "punctuation":
        return punctuate(text)
    if style == "number":
        return number(text)
    if style in ("file", "code", "url"):
        return technical(text, style)
    raise ValueError("Choose a dictation style.")


@dataclass(frozen=True)
class Edit:
    text: str
    status: str
    changed: bool = True


class Draft:
    """Keep one reversible speech edit and a baseline for a reviewed correction."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.before = self.after = self.baseline = None
        self.scope = ""
        self.last_take = ""

    def can_undo(self, current):
        return self.before is not None and current == self.after

    def undo(self, current):
        if not self.can_undo(current):
            return Edit(current, "No unchanged voice edit to undo.", False)
        previous = self.before
        self.clear()
        return Edit(previous, "Undid the last voice edit.")

    def accept(self, current, take, style, vocabulary, commands=True):
        source = take.strip()
        self.last_take = source[:20000]
        command = COMMAND.fullmatch(source) if commands else None
        if command:
            body = command[1].strip()
            if body.lower() in ("undo", "undo that", "scratch that", "undo last edit"):
                return self.undo(current)
            if body.lower() in ("new line", "new paragraph"):
                return self._change(
                    current, current + PUNCTUATION[body.lower()], vocabulary.active, "Added a line break."
                )
            if match := re.fullmatch(r"replace\s+(.+?)\s+with\s+(.+)", body, re.I):
                old = match[1].strip(' "“”')
                new = vocabulary.apply(match[2].strip(' "“”'))
                if not old or not new or len(old) > 180 or len(new) > 300:
                    return Edit(current, "Try a shorter correction.", False)
                matches = list(re.finditer(r"(?<!\w)" + re.escape(old) + r"(?!\w)", current, flags=re.I))
                if not matches:
                    return Edit(current, "Those words weren’t found. Your draft is unchanged.", False)
                found = matches[-1]
                changed = current[: found.start()] + new + current[found.end() :]
                return self._change(
                    current,
                    changed,
                    vocabulary.active,
                    "Replaced the last match. Check the wording.",
                    correction=True,
                )
        try:
            text = vocabulary.apply(format_text(source, style))
            status = "Local transcript ready. Review before sharing."
            if style == "url":
                status = "Check the protocol, host and capitalization before copying the address."
            elif style != "natural":
                status = "Review the formatting. Choose Original to see the words I heard."
        except ValueError as error:
            text = source
            status = str(error) + " Kept what I heard."
        sep = (
            ""
            if not current or current[-1].isspace() or text.startswith(("\n", ",", ".", "!", "?", ":", ";"))
            else " "
        )
        return self._change(current, current + sep + text, vocabulary.active, status)

    def _change(self, old, new, scope, status, *, correction=False):
        if not correction or self.baseline is None or self.scope != scope:
            self.baseline = (old if correction else new) if len(new) <= 5000 else None
        self.scope = scope
        self.before, self.after = (old, new) if max(len(old), len(new)) <= 50000 else (None, None)
        return Edit(new, status)

    def observe(self, vocabulary, text):
        if self.baseline is not None and vocabulary.active == self.scope:
            before, self.baseline = self.baseline, None
            vocabulary.observe(before, text)
