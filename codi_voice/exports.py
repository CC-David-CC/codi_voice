"""Build explicit text selections. No media, credentials, project IDs or private file paths."""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import evidence, paths, policy, speakers


@dataclass(frozen=True)
class Part:
    name: str
    content: str
    enabled: bool = False
    numbered: str = ""
    heading: bool = False


def meeting(doc):
    """Recreate category boundaries from validated quotation ranges, never from headings in speech."""
    notes = doc["notes"]
    proofs = doc["evidence"]
    text = doc["text"]
    parts = []
    if notes and proofs and evidence.verified(doc):
        buckets = {section: [] for section in evidence.SECTIONS}
        takes = {}
        sources = {}
        for link in sorted(doc["links"], key=lambda link: link["offset"]):
            take = link.get("take") or str(Path(link["path"]).parent)
            number = takes.setdefault(str(take), len(takes) + 1)
            sources[link["id"]] = f"Take {number} · {link['source']} · "
        for proof in proofs:
            segment = notes[proof["start"] : proof["end"]]
            brief = segment
            header = speakers.HEADER.match(text, proof["offset"])
            if header and header["name"]:
                when = header["time"] if proof["uid"] else "Text only"
                prefix = when + " · " + header["name"] + "    "
                if segment.startswith(prefix):
                    brief = when + " · Speaker " + header["number"] + "    " + segment[len(prefix) :]
            origin = sources.get(proof["uid"], "")
            buckets[proof["category"]].append((origin + segment, origin + brief))
        for name, rows in buckets.items():
            if rows:
                regular = "\n".join(a for a, _ in rows)
                brief = "\n".join(b for _, b in rows)
                parts.append(Part(name, regular, True, brief if brief != regular else "", True))
    elif notes:
        parts.append(Part("Saved notes", notes, True, heading=True))
    if text.strip():
        names = {int(h["number"]): "" for h in speakers.HEADER.finditer(text) if h["name"]}
        brief = speakers.rename(text, names) if names else ""
        parts.append(Part("Full transcript", text, not notes, brief, True))
    if doc["memo"].strip():
        parts.append(Part("Personal notes", doc["memo"], heading=True))
    return parts


def sections(mode, draft, dialogue=(), document=None, selection=""):
    if mode == "Meeting":
        choices = meeting(document)
    elif mode == "Dictate":
        choices = [Part("Draft", draft, True)] if draft.strip() else []
    elif mode in ("Screen", "Talk"):
        choices = []
        if dialogue:
            question, _, reply = dialogue[-1]
            prior = "\n\n".join(f"You    {q}\n{who}    {a}" for q, who, a in dialogue[-12:-1])
            if prior:
                choices.append(Part("Earlier exchanges", prior))
            if question.strip():
                choices.append(Part("Last question", question))
            choices.append(Part("Latest answer", reply, True))
        if draft.strip() and (not dialogue or dialogue[-1][0] != draft):
            choices.append(Part("Draft", draft, not dialogue))
    else:
        return []
    if selection.strip():
        choices = [Part("Selected text", selection, True)] + [
            Part(p.name, p.content, False, p.numbered, p.heading) for p in choices if p.content != selection
        ]
    return choices


def render(parts, chosen, numbered=False):
    items = [p for p in parts if p.name in chosen]
    lines = []
    for item in items:
        text = item.numbered if numbered and item.numbered else item.content
        title = item.name + "\n" if item.heading or len(items) > 1 else ""
        lines.append(title + text.rstrip("\n"))
    return "\n\n".join(lines) + "\n" if lines else ""


class SavedWithWarning(OSError):
    """The file is visible but syncing the directory failed."""


def new_file(path, content):
    """Publish only a complete, reviewed UTF-8 file under a new name."""
    policy.require("files")
    if policy.current.shared:
        raise PermissionError("Shared sessions cannot save files.")
    if not path.name or not content.strip() or "\0" in content:
        raise ValueError("Choose a name and review the text first.")
    parent = path.parent.resolve(strict=True)
    for reserved in (paths.DATA, paths.RECORDINGS, paths.CACHE, paths.RUN, paths.SETTINGS.parent):
        if parent.is_relative_to(reserved.resolve()):
            raise ValueError("Choose a folder outside Codi’s private app files.")
    folder = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
    scratch = ".codi-" + uuid.uuid4().hex + ".partial"
    original = None
    try:
        fd = os.open(
            scratch,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_CLOEXEC | os.O_NOFOLLOW,
            0o600,
            dir_fd=folder,
        )
        with os.fdopen(fd, "wb") as stream:
            original = os.fstat(fd)
            stream.write(content.encode("utf-8"))
            stream.flush()
            os.fsync(fd)
            identity = os.fstat(fd)
        policy.require("files")
        staged = os.stat(scratch, dir_fd=folder, follow_symlinks=False)
        if (
            identity.st_nlink != 1
            or not os.path.samestat(identity, staged)
            or staged.st_ctime_ns != identity.st_ctime_ns
            or not os.path.samestat(os.fstat(folder), path.parent.stat())
        ):
            raise ValueError("The destination changed. Choose the file again.")
        paths.publish(scratch, path.name, directory=folder)
        original = None
        try:
            os.fsync(folder)
        except OSError as exc:
            raise SavedWithWarning("File created. Verify it before disconnecting the drive.") from exc
    finally:
        try:
            if original and os.path.samestat(
                original, os.stat(scratch, dir_fd=folder, follow_symlinks=False)
            ):
                os.unlink(scratch, dir_fd=folder)
        except FileNotFoundError:
            pass
        finally:
            os.close(folder)
