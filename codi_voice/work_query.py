"""Small local grammar for the Work panel. Parsing never performs an action."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Request:
    kind: str
    target: str = ""
    draft: str = ""
    read: bool = False


def parse(text):
    text = " ".join(text.strip().split()).rstrip(" ?.!")
    text = re.sub(r"^(?:(?:hey )?codi,? |please |(?:could|can|would) you )+", "", text, flags=re.I)
    if len(text) > 3000 or not text:
        raise ValueError("Ask a short question about work or enter a worker’s name.")
    found = re.fullmatch(r"(?:tell|ask|message) (?!me\b)(?:the )?(.{1,100}?) (?:to |that )(.+)", text, re.I)
    if found:
        return Request("draft", found[1], found[2])
    query = text.casefold().replace("’", "'").rstrip(",")
    read = bool(re.match(r"^(?:read|say|speak|tell me)\b", query))
    if re.search(r"\bwhen .{1,64}(?:finishes|is done|completes|ends|is finished)\b", query):
        who = re.search(r"\bwhen (.+?) (?:finishes|is done|completes|ends|is finished)\b", query)
        if who and read:
            return Request("follow", who[1])
    gpu = bool(
        re.search(
            r"\b(?:g[ .-]*p[ .-]*u\.?s?)(?:[ -]+(?:workers?|agents?|jobs?|tasks?|projects?))\b", query
        )
    )
    if gpu and re.search(
        r"\b(?:waiting|awaiting|blocked|need(?:s)? (?:my |more )?(?:instructions?|input|approval|attention))\b",
        query,
    ):
        return Request("gpu_waiting", read=read)
    if gpu and re.fullmatch(
        r"(?:(?:show|list|read|tell|which|what|about|me|the|are|all|active|working|running|currently) )*g[ .-]*p[ .-]*u\.?s?[ -]+(?:workers?|agents?|jobs?|tasks?|projects?)(?: (?:are|active|working|running|currently|now))*",
        query,
    ):
        kind = "gpu_active" if re.search(r"\b(?:active|working|running)\b", query) else "gpu"
        return Request(kind, read=read)
    if re.search(
        r"\b(waiting (?:on|for) me|need(?:s)? (?:my )?(?:input|approval|attention)|blocked|(?:waiting|awaiting) (?:for )?(?:my |more )?(?:approval|instructions?|input))\b",
        query,
    ):
        return Request("waiting", read=read)
    if re.search(r"\b(fail(?:ed|ing|ures?)? tests?|test failures?|tests? (?:that )?failed)\b", query):
        who = re.search(
            r"\b(?:tests?|test failures?|tests? (?:that )?failed) (?:in|for|on|from) (.+)$", query
        )
        return Request("tests", who[1] if who else "", read=read)
    if re.search(r"\b(changes|changed files|what changed|patch|diff|edits)\b", query):
        who = re.search(
            r"\b(?:changes|changed files|changed|patch|diff|edits) (?:in|for|on|from|by) (.+)$", query
        )
        return Request("changes", who[1] if who else "", read=read)
    if re.search(r"^(?:stop|cancel|interrupt)(?: |$)", query):
        return Request("stop", re.sub(r"^\w+\s*", "", query))
    # Resolve a *named* status before matching the generic "is working"
    # overview. Keep names literal and never use this path for assignments.
    for pattern in (
        r"(?:(?:tell|read) me |say |speak )?(?:what |how )?(.+?) is (?:currently )?(?:working on|doing|running)(?: now| today| right now)?",
        r"(?:(?:tell|read) me |say |speak )?(?:what is|what's|what was) (.+?) (?:working on|doing|running)(?: now| today| right now)?",
        r"(?:read(?: me)?|show(?: me)?|tell me|say|speak) (.+?)'s (?:latest )?(?:status|progress|update)",
    ):
        match = re.fullmatch(pattern, query)
        if match and match[1] not in {"what", "who", "which", "everyone", "everybody"}:
            return Request("status", match[1], read=read)
    if re.search(
        r"\b(working now|currently working|running (?:jobs|tasks|projects)|is working|is running|active (?:jobs|projects|workers|tasks))\b",
        query,
    ):
        return Request("active", read=read)
    if re.search(
        r"(?:^|\b)(all (?:jobs|projects|workers|tasks)|(?:what's|what is) happening|overview|all)$", query
    ):
        return Request("all", read=read)
    for pattern in (
        r".*?(?:how is|how's) (.+?)(?: doing| going)?",
        r".*?\b(?:status|progress|update) (?:of|for|on|from) (.+)",
        r"(?:show|find|check|open|read about) (.+)",
    ):
        match = re.fullmatch(pattern, query)
        if match:
            return Request("status", match[1], read=read)
    if query in ("status", "read status", "read the status", "read me the status", "update"):
        return Request("status", read=read)
    if query.startswith(("tell ", "ask ", "message ", "send ", "approve ", "run ")):
        raise ValueError("Try “Tell the build worker to continue”. You’ll review the draft in Chats.")
    return Request("status", text, read=read)


def recognition_hint(personal, board, limit=480):
    """Only short announced nicknames from this filtered account. No previews or paths."""
    if not board:
        return personal
    names = []
    known = {term.strip().casefold() for term in personal.rstrip(".").split(",")}
    for chat in board.entries:
        name = chat.nickname.strip()
        if (
            len(names) >= 12
            or name.casefold() in known
            or not re.fullmatch(r"[^\W\d_][\w.-]{1,30}", name)
            or name.casefold()
            in {"stop", "approve", "tell", "run", "cancel", "send", "ask", "message", "interrupt"}
        ):
            continue
        combined = ", ".join([*names, name] + ([personal.rstrip(".")] if personal else [])) + "."
        if len(combined.encode()) <= limit:
            names.append(name)
            known.add(name.casefold())
    if not names:
        return personal
    return ", ".join(names + ([personal.rstrip(".")] if personal else [])) + "."


def voice_hint(personal, board):
    """Include panel vocabulary only when the user's terms still fit."""
    names = recognition_hint(personal, board)
    topics = "Work status. Projects, GPU workers, approval, waiting, failed tests"
    hint = f"{topics}, {names}" if names else topics + "."
    return hint if len(hint.encode()) <= 480 else names


def words(text):
    return " ".join(re.findall(r"\w+", text.replace("_", " ").casefold()))


def refers_to_selection(target):
    return words(target) in {
        "",
        "job",
        "task",
        "it",
        "this",
        "this chat",
        "this job",
        "the job",
        "the task",
        "this task",
        "current",
        "the current task",
        "current job",
    }


def resolve(request, entries, current=None):
    """Recover only a silent status lookup when the question opening was garbled.

    A short speech turn can lose the opening "what is", even with a
    perfectly recognized nickname and ending. Never infer an instruction,
    use a partial name, or start reading private results from this fallback.
    """
    result = matches(request.target, entries, current)
    if result or request.kind != "status" or request.read or request.draft:
        return result
    question = request.target.casefold().replace("’", "'").rstrip(" .,!?")
    tail = re.fullmatch(
        r"(?:(?:what|what's|while|how|why|is|his|has|have|had|was|the) ){0,3}"
        r"([^\W\d_][\w.-]{1,30}) (?:(?:is|been|currently) )?working on(?: (?:now|today))?",
        question,
    )
    if not tail:
        return ()
    return tuple(chat for chat in entries if chat.nickname and chat.nickname.casefold() == tail[1])


def matches(target, entries, current=None):
    """Use exact names first, surface ambiguity and never route by fuzzy guess."""
    if refers_to_selection(target):
        return tuple(c for c in entries if current and c.key == current.key)
    query = words(target)
    query = re.sub(r"^the | (?:worker|agent|job|thread|project|task)$", "", query)
    if not query:
        return ()
    ranked = []
    for chat in entries:
        fields = [words(i) for i in (chat.nickname, chat.role, chat.title, chat.project, chat.model) if i]
        rank = 0 if query in fields else 1 if any(" " + query + " " in " " + f + " " for f in fields) else 2
        if rank < 2:
            ranked.append((rank, chat))
    best = min((rank for rank, _ in ranked), default=2)
    return tuple(item for rank, item in ranked if rank == best)
