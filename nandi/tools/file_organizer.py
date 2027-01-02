"""Direct, session-private file commands. No model functions or persistent path history."""

from pathlib import Path
import re
from threading import RLock

from . import file_catalog as catalog
from . import file_moves
from .base import Tool, ToolResult
from .file_catalog import CHANGED, Refused

HELP = ('Try "show file folders", "find PDFs in Downloads", "find duplicates in Downloads", '
        '"organize Downloads by type" or "undo file changes".')
READ_ONLY = ("That folder is read-only. To enable changes, add that exact folder to "
             "[filesystem] allow_write in config/permissions.toml.")
MAX_MOVES = 10
_CANDIDATE = re.compile(
    r"\b(?:file organizer|file folders|organizer folders|organize|organise|sort|file changes?|"
    r"file moves?|file organization|file rename|duplicates?|duplicate files|files? undo)\b"
    r"|\b(?:find|show|list|locate|move|rename|search for)\b.+\b(?:in|inside|under)\s"
    r"|\b(?:move|rename)\s+.*(?:\.\w+| dot \w+)\b|\bmein\b.*\b(?:dikhao|dhundo)\b", re.I)


def organizer_candidate(text):
    return bool(_CANDIDATE.search(text))


def _filename(name):
    return re.sub(r" dot (\w{1,5})$", r".\1", name.strip('"'), flags=re.I)


def _folder(name):
    return re.sub(r"^(?:my|the) ", "", name.strip().strip('"'), flags=re.I)


def _match(text, folder_names):
    t = text.strip().rstrip(".!?").strip()
    if re.fullmatch(r"(?:show|list) (?:my )?(?:file folders|organizer folders|approved file folders)", t, re.I):
        return {"op": "folders"}
    if re.fullmatch(r"(?:undo (?:the )?(?:last )?file (?:changes?|moves?|organization|rename)|files undo karo)", t, re.I):
        return {"op": "undo"}
    if re.fullmatch(r"(?:show )?file organizer(?: help)?", t, re.I):
        return {"op": "help"}
    def folder_hint(label):
        return (_folder(label).casefold() in folder_names or "/" in label or "\\" in label
                or re.fullmatch(r"[a-z] drive .+", label, re.I))

    if m := re.fullmatch(r"(?:preview )?(?:organi[sz]e|sort) (?:files in )?(.+?)(?: by (?:file )?type)?", t, re.I):
        if not folder_hint(m[1]) and not re.search(r"\b(?:folder|files in|by (?:file )?type)\b", t, re.I):
            return None  # e.g. "organize my day"
        return {"op": "sort", "folder": _folder(m[1]), "preview": t.lower().startswith("preview ")}
    if m := re.fullmatch(r"(.+?) (?:ko )?organi[sz]e karo", t, re.I):
        return {"op": "sort", "folder": _folder(m[1])} if folder_hint(m[1]) else None
    if m := re.fullmatch(r"(rename|move) (?:file )?(.+?) (?:to|into|as) (.+) in (.+)", t, re.I):
        if "." not in _filename(m[2]) and not re.match(r"(?:rename|move) file ", t, re.I):
            return None
        return {"op": m[1].lower(), "source": _filename(m[2]), "dest": _filename(m[3]),
                "folder": _folder(m[4])}
    m = re.fullmatch(r"(?:find|show|list|locate|search for) (.+) (?:in|inside|under) (.+)", t, re.I)
    if m:
        query, label = m.groups()
    elif m := re.fullmatch(r"(.+?) mein (.+) (?:dikhao|dhundo)", t, re.I):
        label, query = m.groups()
    else:
        if re.match(r"(?:(?:move|rename) .*?(?:\.\w+| dot \w+)|(?:find|show) duplicate|"
                    r"undo (?:last )?file (?:change|move|rename)|file organizer)", t, re.I):
            return {"op": "help"}
        return None
    if re.fullmatch(r"(?:my )?duplicate(?:s| files)?", query, re.I):
        return {"op": "duplicates", "folder": _folder(label)}
    # Leave ordinary knowledge questions, private memories and document searches to their own handlers.
    if (re.search(r"\b(?:files?|pdfs?|photos|pictures|"
                  r"music|videos|images|archives|spreadsheets|presentations|audio)\b|\.\w+$", query, re.I)
            or folder_hint(label)):
        return {"op": "search", "query": query, "folder": _folder(label)}
    return None


def _specific(folder, items, args):
    source, dest = args["source"], args["dest"]
    if not catalog.safe_name(source) or not catalog.safe_name(dest):
        raise Refused("Use simple names without paths or reserved characters.")
    found = [f for f in items if f.path.name.casefold() == source.casefold()]
    if len(found) != 1:
        raise Refused("Choose one existing supported file by its exact name.")
    item = found[0]
    if args["op"] == "rename":
        if Path(dest).suffix.lower() != item.path.suffix.lower():
            raise Refused("Keep the original file extension.")
        target = folder.path / dest
    else:
        if Path(dest).suffix:
            raise Refused("Use a single subfolder name without an extension.")
        target = folder.path / dest / item.path.name
    return [file_moves.Move(item, target)]


class FileOrganizerTool(Tool):
    name = "file_organizer"
    description = "Find and organize files in approved local folders with a reviewed undo."
    answers_directly = True

    def __init__(self, config, permissions):
        self.config = config
        self._labels = {"downloads", "documents", "desktop", "pictures", "music", "videos"}
        for key in ("allow_read", "allow_write"):
            self._labels.update(p.name.casefold() for p in permissions.configured_dirs(key))
        self._lock = RLock()
        self._undo = {}

    def match(self, text):
        return _match(text, self._labels)

    def confirm_action_for(self, args):
        if args["op"] in {"help", "folders", "search"} or args.get("preview"):
            return None
        return "organizer_review"

    def _prepare(self, args):
        op = args["op"]
        if op in {"help", "folders"}:
            return
        if op == "undo":
            batch = self._undo.get(args["session"])
            if batch is None:
                raise Refused("No verified file change to undo in this session.")
            if args.setdefault("batch", batch) is not batch:
                raise Refused(CHANGED)
            args["folder"] = str(batch.folder.path)
        folder = catalog.select(self.config, args["folder"])
        if args.setdefault("root", folder) != folder:
            raise Refused(CHANGED)
        if "batch" in args:
            batch = args["batch"]
            if folder != batch.folder or file_moves.inspect(folder, batch.moves, batch.cleanup) != batch:
                raise Refused(CHANGED)
            return
        if op == "search":
            return
        if op == "duplicates":
            if "pairs" in args:
                for item in args["pairs"]:
                    item.check()
                return
            args["pairs"] = catalog.candidates(catalog.scan(folder))
            if not args["pairs"]:
                raise Refused("No same-size candidates among supported files. No file contents were read.")
            return
        if op != "sort" and not folder.writable:
            raise Refused(READ_ONLY)
        items = catalog.scan(folder)
        if op == "sort":
            args["preview"] = args.get("preview", False) or not folder.writable
            moves = file_moves.by_type(folder, items, MAX_MOVES)
            if not moves:
                raise Refused("No supported files to organize at the top of this folder.")
            args["remaining"] = len(items) - len(moves)
        else:
            moves = _specific(folder, items, args)
        args["batch"] = file_moves.inspect(folder, moves)

    def validate(self, args):
        with self._lock:
            try:
                self._prepare(args)
            except Refused as exc:
                return ToolResult(False, str(exc))
            except (OSError, ValueError, RuntimeError):
                return ToolResult(False, "I couldn't verify the local files or permissions. Please check the folder.")

    def describe(self, args):
        root = args["root"].path
        if args["op"] == "duplicates":
            items = args["pairs"]
            size = sum(item.size for item in items)
            names = ", ".join(f.path.name for f in items[:5])
            if len(items) > 5:
                names += f" and {len(items) - 5} others"
            return (f'check {len(items)} same-size candidates in "{root}" for duplicates? '
                    f'I would read {size:,} bytes locally from {names}. No files will change. Proceed')
        batch = args["batch"]
        if args["op"] == "rename":
            return f'rename {batch.summary()} in "{root}"'
        verb = "undo these file changes" if args["op"] == "undo" else "move these files"
        extra = f' Leave {args["remaining"]} more for later.' if args.get("remaining") else ""
        create = [p.name for p, identity in batch.parents if identity is None]
        setup = " I would create " + ", ".join(create) + "." if create else ""
        cleanup = " Remove the folders I created only if still empty." if batch.cleanup else ""
        return f'{verb} in "{root}"?{setup} {batch.summary()}.{extra}{cleanup} Proceed'

    def run(self, args, cancelled=lambda: False):
        with self._lock:
            if error := self.validate(args):
                return error
            try:
                return self._run(args, cancelled)
            except Refused as exc:
                return ToolResult(False, str(exc))
            except (OSError, ValueError, RuntimeError):
                return ToolResult(False, "I couldn't verify that operation. Please check the folder.")

    def _run(self, args, cancelled):
        op = args["op"]
        if op == "help":
            return ToolResult(True, HELP)
        if op == "folders":
            names = [f'{f.path} ({"writable" if f.writable else "read-only"})' for f in catalog.folders(self.config)]
            return ToolResult(True, "\n".join(names) or "No approved local folders available.")
        folder = args["root"]
        if op == "search":
            return ToolResult(True, catalog.find(catalog.scan(folder), args["query"]))
        if op == "duplicates":
            return ToolResult(True, catalog.duplicates(folder, args["pairs"], cancelled))
        batch = args["batch"]
        if args.get("preview"):
            note = READ_ONLY if not folder.writable else 'Say "organize" with the folder name to review the move.'
            more = f' Leaving {args["remaining"]} other supported files in place.' if args["remaining"] else ""
            return ToolResult(True, "Preview only. " + batch.summary() + "." + more + " " + note)
        undo = file_moves.apply(batch, cancelled)
        session = args["session"]
        count = len(batch.moves)
        noun = "file" if count == 1 else "files"
        if op == "undo":
            del self._undo[session]
            return ToolResult(True, f"Restored {count} {noun}.")
        self._undo[session] = undo
        verb = "Renamed" if op == "rename" else "Moved"
        return ToolResult(True, f'{verb} {count} {noun}. Say "undo file changes" to reverse this.')
