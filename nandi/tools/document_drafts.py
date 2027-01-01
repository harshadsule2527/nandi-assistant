"""Session-private, versioned text drafts. Only an explicit export creates a file."""

from datetime import datetime
import os
from pathlib import PureWindowsPath
import re
import stat
import tempfile
import unicodedata

from ..redact import has_secret
from .base import ToolResult
from .document_text import DocumentError, _plain, read_file

HELP = ('Try "create draft notes.md with text Review the agenda." or "list my drafts". '
        'Use a simple .md or .txt filename.')
CHANGED = "The draft or source changed. Please review it again."
UNAVAILABLE = "I couldn't verify the local draft store. Check your draft before retrying."
NO_MODEL = ('I could not draft that with a verified local model. Nothing was saved. '
            'You can still dictate the text with "create draft".')
PROMPT = ("Write a concise draft in the user's language from only the supplied topic. "
          "Return only the draft text, no enclosing code fence or preamble. Use placeholders for missing facts. "
          "Do not claim to have taken actions. You have no tools.")
READ_ONLY = {"list", "read", "history", "invalid"}
_FILE = r"(.{1,90}?(?:\.| dot )(?:md|txt))"
_ITEM = r"(?:draft|document)"
_PATTERNS = {
    "create": rf"(?:create|write) (?:a )?{_ITEM} {_FILE}(?: with(?: text)?| saying|[:,])\s+(.+)",
    "compose": rf"draft (?:a )?document {_FILE} (?:about|for) (.+)",
    "copy": rf"copy (?:approved )?document {_FILE} to draft {_FILE}",
    "append": rf"append to {_ITEM} {_FILE}[:,]?\s+(.+)",
    "replace": rf'(?:edit|update) {_ITEM} {_FILE} replace "([^"\n]+)" with "([^"\n]+)"[.!?]?',
    "rewrite": rf"(?:rewrite|update) {_ITEM} {_FILE} with(?: text)?\s+(.+)",
    "history": rf"(?:show |list )?(?:draft history|versions of draft|history of draft) {_FILE}[.!?]?",
    "read": rf"(?:read|show) (?:my )?draft {_FILE}(?: version (\d{{1,8}}))?[.!?]?",
    "undo": rf"undo (?:last )?(?:edit to |change to )?{_ITEM} {_FILE}[.!?]?",
    "restore": rf"restore {_ITEM} {_FILE} (?:to )?version (\d{{1,8}})[.!?]?",
    "export": rf"export draft {_FILE}(?: as {_FILE})?[.!?]?",
    "delete": rf"delete draft {_FILE} and all versions[.!?]?",
}
_SPOKEN = {
    "create": rf"draft {_FILE} banao[,:]?\s+(.+)",
    "append": rf"draft {_FILE} (?:mein|me) (?:jodo|likho)[,:]?\s+(.+)",
    "read": rf"draft {_FILE} (?:padho|dikhao)[.!?]?",
}


def match(text):
    t = text.strip()
    if re.fullmatch(r"(?:list|show) (?:my )?drafts|mere drafts dikhao", t.rstrip(".!?"), re.I):
        return {"op": "draft", "action": "list"}
    for action, pattern in _SPOKEN.items():
        if m := re.fullmatch(pattern, t, re.I | re.S):
            return {"op": "draft", "action": action, "name": m[1], "values": list(m.groups()[1:])}
    for action, pattern in _PATTERNS.items():
        if m := re.fullmatch(pattern, t, re.I | re.S):
            name, *values = m.groups()
            if action == "copy":
                name, values = values[0], [name]
            return {"op": "draft", "action": action, "name": name, "values": values}
    # Keep malformed editing requests out of normal chat, reminders and other tools.
    if re.match(r"(?:(?:create|write|edit|update|rewrite|append to|undo(?: last)?(?: edit to| change to)?|"
                r"restore) (?:a )?(?:draft|document)|draft (?:a )?document|copy (?:approved )?document|"
                r"(?:read|show|delete|export) (?:my )?draft|(?:show )?draft history|"
                r"draft .{1,90} (?:banao|mein|me|padho|dikhao))\b", t, re.I):
        return {"op": "draft", "action": "invalid"}
    return None


def _name(raw):
    name = unicodedata.normalize("NFC", re.sub(r" dot (md|txt)$", r".\1", raw, flags=re.I))
    if (not re.fullmatch(r"[\w][\w -]{0,63}\.(?:txt|md)", name, re.I)
            or PureWindowsPath(name).is_reserved() or has_secret(name)):
        raise DocumentError(HELP)
    return name


def _body(text, limit=4000):
    if (not text.strip() or len(text) > limit or has_secret(text)
            or any(not ch.isprintable() and ch not in "\n\t" for ch in text)):
        raise DocumentError(f"Keep the text within {limit} characters and leave out secrets and control characters.")
    return text


def _destination(root, name):
    if str(root).replace("\\", "/").startswith("//"):
        raise DocumentError("Use a local document folder.")
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(root.anchor) == 4:  # DRIVE_REMOTE
            raise DocumentError("Use a local document folder.")
    for parent in (root.parent, root):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            continue
        if not _plain(info) or not stat.S_ISDIR(info.st_mode):
            raise DocumentError("Use a local document folder without links or cloud placeholders.")
    dest = root / name
    try:
        dest.lstat()
    except FileNotFoundError:
        return dest
    raise DocumentError("That export name already exists. Choose a new filename.")


def _export(root, name, text):
    """Publish verified bytes without replacing a file created during review."""
    dest = _destination(root, name)
    root.mkdir(exist_ok=True)
    _destination(root, name)
    payload = text.encode("utf-8")
    fd, temp = tempfile.mkstemp(dir=root, prefix=".draft-")
    try:
        with os.fdopen(fd, "w+b") as out:
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
            out.seek(0)
            if out.read() != payload:
                raise DocumentError("The local copy failed verification.")
        _destination(root, name)
        if os.name == "nt":
            os.rename(temp, dest)  # Windows refuses an existing destination.
        else:
            os.link(temp, dest)  # POSIX rename would overwrite.
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def prepare(tool, args):
    action = args["action"]
    if action == "invalid":
        raise DocumentError(HELP)
    if action == "list":
        return
    session = args["session"]
    name = args["name"] = _name(args["name"])
    values = args["values"]
    row = tool.memory.draft(session, name.casefold())
    current = row["id"] if row else None
    if args.setdefault("expected", current) != current:
        raise DocumentError(CHANGED)
    if action in {"create", "compose", "copy"}:
        if row:
            raise DocumentError("This draft already exists. Edit it or choose another name.")
    elif not row:
        raise DocumentError('No such draft in this session. Say "list my drafts".')
    args["version"] = row["version"] if row else 0
    if action in {"history", "delete"}:
        return
    if action == "compose":
        _body(values[0], 500)
        if "generated" not in args:
            return  # Validate the topic and name before reaching the local model.
        body = args["generated"]
    elif action == "copy":
        revision, docs = tool.memory.document_access(session)
        if args.setdefault("source_revision", revision) != revision:
            raise DocumentError(CHANGED)
        source = _name(values[0])
        source = next((n for n in docs if os.path.normcase(n) == os.path.normcase(source)), None)
        if not source:
            raise DocumentError("Index that text or Markdown document in this session first.")
        data, _ = read_file(tool.root, source, docs[source])
        try:
            body = data.decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeError:
            raise DocumentError("Use a UTF-8 text document.") from None
        args["source"] = source
    elif action in {"create", "rewrite"}:
        body = values[0].replace("\r\n", "\n")
    elif action == "append":
        addition = _body(values[0].replace("\r\n", "\n"))
        body = row["body"] + ("" if row["body"].endswith("\n") else "\n") + addition
    elif action == "replace":
        old, new = values
        if row["body"].count(old) != 1:
            raise DocumentError("Quote an exact passage that occurs once in this draft.")
        body = row["body"].replace(old, new, 1)
    elif action in {"undo", "restore", "read"}:
        number = args["version"]
        if action == "undo":
            number -= 1
        elif values and values[0]:
            number = int(values[0])
        selected = tool.memory.draft(session, name.casefold(), number)
        if not selected:
            raise DocumentError("No such version. Check the draft history.")
        args["selected"] = number
        body = selected["body"]
    elif action == "export":
        args["dest"] = _name(values[0] or name)
        _destination(tool.root, args["dest"])
        body = row["body"]
    else:
        raise DocumentError(HELP)
    if action not in {"read", "export"} and row and row["body"] == body:
        raise DocumentError("The draft is already identical. No new version needed.")
    if args.setdefault("body", _body(body)) != body:
        raise DocumentError(CHANGED)


def describe(args):
    action, name, version = args["action"], args["name"], args["version"]
    if action == "delete":
        return f'delete "{name}" and all {version} saved versions in this session, leaving exports intact'
    if action == "export":
        return (f'copy version {version} of "{name}" to data/documents/{args["dest"]} as a new file '
                'outside this session, without indexing it')
    if action == "append":
        return f'append "{args["values"][0]}" to "{name}" as version {version + 1}'
    if action == "replace":
        old, new = args["values"]
        return f'replace "{old}" with "{new}" in "{name}" as version {version + 1}'
    if action in {"undo", "restore"}:
        effect = f'restore version {args["selected"]} of "{name}" as version {version + 1}'
    elif action == "copy":
        effect = f'copy "{args["source"]}" into the private draft "{name}"'
    else:
        effect = f'save version {version + 1} of private draft "{name}"'
    return f'{effect}? Proposed text follows.\n{args["body"]}\nSave this version'


def run(tool, args):
    session, action = args["session"], args["action"]
    memory = tool.memory
    if action == "list":
        rows = memory.draft_summary(session)
        return ToolResult(True, "Drafts. " + ", ".join(f"{n} (v{v})" for n, v in rows) if rows else "No saved drafts.")
    name = args["name"]
    key = name.casefold()
    version = args["version"]
    if action == "history":
        entries = memory.draft_summary(session, key)
        return ToolResult(True, f'Latest versions of {name}. ' + " ".join(
            f'Version {v}, {op}, {datetime.fromtimestamp(ts):%d %b %Y %H:%M}.' for v, op, ts in entries))
    if action in {"read", "export"}:
        row = memory.draft(session, key)
        if not row or row["id"] != args["expected"]:
            return ToolResult(False, CHANGED)
        if action == "read":
            return ToolResult(True, f'{name}, version {args["selected"]}.\n{args["body"]}')
        _export(tool.root, args["dest"], args["body"])
        return ToolResult(True, f'Exported version {version} to data/documents/{args["dest"]}. '
                          'Library access is unchanged.')
    if not memory.save_draft(session, key, args["expected"], action, args.get("body"),
                             source_revision=args.get("source_revision")):
        return ToolResult(False, CHANGED)
    if action == "delete":
        return ToolResult(True, "Draft and its version history deleted. Exported files are unchanged.")
    return ToolResult(True, f'Saved {name}, version {version + 1}. Say "read draft {name}" to review it.')
