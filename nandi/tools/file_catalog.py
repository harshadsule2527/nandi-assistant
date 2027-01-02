"""Bounded local folder inspection. File contents are used only for reviewed duplicate checks."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import time

from ..redact import has_secret
from .document_text import _plain
from .permissions import load_permissions

CHANGED = "The files, folders or permissions changed. Please review again."
MAX_ENTRIES = 3000
MAX_BYTES = 256 * 1024 * 1024
_CLOUD_RECALL = 0x40000 | 0x400000  # FILE_ATTRIBUTE_RECALL_ON_OPEN and RECALL_ON_DATA_ACCESS
GROUPS = {
    "Documents": "pdf txt md doc docx rtf odt",
    "Spreadsheets": "xls xlsx ods csv tsv",
    "Presentations": "ppt pptx odp",
    "Images": "jpg jpeg png webp gif bmp heic tiff tif avif",
    "Videos": "mp4 mov mkv webm avi m4v",
    "Audio": "mp3 wav flac ogg m4a aac",
    "Archives": "zip rar 7z tar gz bz2 xz",
}
CATEGORY = {"." + ext: group for group, exts in GROUPS.items() for ext in exts.split()}
TYPES = {group.lower(): group for group in GROUPS}
TYPES.update(photos="Images", pictures="Images", music="Audio", pdfs=".pdf", pdf=".pdf")
TYPES.update({ext[1:]: ext for ext in CATEGORY})


class Refused(Exception):
    """Safe to present to the user without raw paths or OS error messages."""


def safe_name(name):
    return (bool(re.fullmatch(r"[\w][\w .()+,&'-]{0,119}", name)) and not name.endswith((" ", "."))
            and not PureWindowsPath(name).is_reserved() and not has_secret(name))


def local_path(path):
    # Reject network paths before doing even a metadata lookup.
    if (not path.is_absolute() or path == path.parent or ".." in path.parts
            or str(path).replace("\\", "/").startswith("//")
            or any(part.casefold().startswith(("onedrive", "dropbox", "google drive", "icloud drive"))
                   for part in path.parts)):
        return False
    if os.name == "nt":
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(path.anchor) in (2, 3, 6)
    return True


def visible(info):
    return _plain(info) and not getattr(info, "st_file_attributes", 0) & (
        stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | _CLOUD_RECALL)


def directory(path):
    """Check every ancestor, including junctions above the configured folder."""
    if not local_path(path):
        raise Refused("Use an approved, unsynced local folder.")
    for parent in (*reversed(path.parents), path):
        info = parent.lstat()
        if (not _plain(info) or not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & _CLOUD_RECALL):
            raise Refused("Use a local folder without links or cloud placeholders.")
    if not visible(info):
        raise Refused("Choose a visible local folder.")
    return info.st_dev, info.st_ino


@dataclass(frozen=True)
class Folder:
    path: Path
    identity: tuple
    writable: bool


def folders(config):
    perms = load_permissions(config)
    writes = perms.configured_dirs("allow_write")
    approved = dict.fromkeys(perms.configured_dirs("allow_read") + writes)
    result = []
    for path in approved:
        try:
            identity = directory(path)
        except (OSError, Refused):
            continue
        result.append(Folder(path, identity, path in writes))
    return result


def select(config, label):
    roots = folders(config)
    if m := re.fullmatch(r"([a-z]) drive (.+)", label, re.I):
        roots = [f for f in roots if f.path.drive.casefold() == m[1].lower() + ":"]
        label = m[2]
    found = [f for f in roots if label.casefold() == f.path.name.casefold()
             or label.replace("\\", "/").casefold() == f.path.as_posix().casefold()]
    if len(found) == 1:
        return found[0]
    if found:
        raise Refused('Several folders match. Say "show file folders" and use the full listed path.')
    raise Refused('Choose an existing approved local folder. Say "show file folders" for the list.')


def stamp(info):
    if not visible(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Refused("Skipped a hidden, linked or nonlocal file.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@dataclass(frozen=True)
class Item:
    path: Path
    identity: tuple

    @property
    def size(self):
        return self.identity[2]

    @property
    def modified(self):
        return self.identity[3] / 1e9

    def check(self):
        if stamp(self.path.lstat()) != self.identity:
            raise Refused(CHANGED)


def scan(folder):
    if directory(folder.path) != folder.identity:
        raise Refused(CHANGED)
    deadline = time.monotonic() + 3
    items = []
    with os.scandir(folder.path) as entries:
        for index, entry in enumerate(entries):
            if index >= MAX_ENTRIES or time.monotonic() > deadline:
                raise Refused("That folder is too large or slow to check safely. Choose a smaller folder.")
            if not safe_name(entry.name):
                continue
            path = folder.path / entry.name
            if path.suffix.lower() not in CATEGORY:
                continue
            try:
                items.append(Item(path, stamp(path.lstat())))
            except (Refused, OSError):
                continue
    return sorted(items, key=lambda item: item.path.name.casefold())


def find(items, query):
    words = re.sub(r"\b(?:my|the|files?|named|called|matching|from|modified|in)\b", " ",
                   query.casefold()).split()
    text = " ".join(words)
    today = date.today()
    recent = "recent" in words
    large = "large" in words or "largest" in words
    if "last week" in text:
        end = today - timedelta(days=today.weekday())
        start = end - timedelta(days=7)
    elif "this week" in text:
        start, end = today - timedelta(days=today.weekday()), today + timedelta(days=1)
    elif "yesterday" in words:
        start, end = today - timedelta(days=1), today
    elif recent or "today" in words:
        start, end = today - timedelta(days=6 if recent else 0), today + timedelta(days=1)
    else:
        start = end = None
    text = re.sub(r"\b(?:last week|this week|yesterday|today|recent|latest|newest|largest|large)\b", "", text)
    terms = text.split()
    kind = next((TYPES[t] for t in terms if t in TYPES), None)
    keys = [t for t in terms if t not in TYPES]
    hits = []
    for item in items:
        suffix = item.path.suffix.lower()
        if kind and kind not in (suffix, CATEGORY[suffix]):
            continue
        if start and not start <= date.fromtimestamp(item.modified) < end:
            continue
        if all(k in item.path.name.casefold() for k in keys):
            hits.append(item)
    hits.sort(key=lambda f: f.size if large else f.modified, reverse=True)
    if not hits:
        return "No matching supported files in that folder."
    shown = [f"{item.path.name} ({item.size:,} bytes)" for item in hits[:10]]
    return f"Found {len(hits)}. " + ", ".join(shown) + (" Showing the first ten." if len(hits) > 10 else "")


def candidates(items):
    groups = defaultdict(list)
    for item in items:
        groups[item.size].append(item)
    pairs = tuple(f for group in groups.values() if len(group) > 1 for f in group)
    if len(pairs) > 100 or sum(item.size for item in pairs) > MAX_BYTES:
        raise Refused("Too many possible duplicates. Use a folder with at most 100 candidates and 256 MiB.")
    return pairs


def duplicates(folder, pairs, cancelled):
    groups = defaultdict(list)
    deadline = time.monotonic() + 12
    for item in pairs:
        if directory(folder.path) != folder.identity:
            raise Refused(CHANGED)
        item.check()
        digest = hashlib.sha256()
        with item.path.open("rb") as stream:
            if stamp(os.fstat(stream.fileno())) != item.identity:
                raise Refused(CHANGED)
            remaining = item.size
            while remaining:
                if cancelled() or time.monotonic() > deadline:
                    raise Refused("Duplicate check stopped. No files changed.")
                block = stream.read(min(1024 * 1024, remaining))
                if not block:
                    raise Refused(CHANGED)
                remaining -= len(block)
                digest.update(block)
        item.check()
        groups[digest.digest()].append(item.path.name)
    for item in pairs:
        item.check()
    matches = [", ".join(names) for names in groups.values() if len(names) > 1]
    if not matches:
        return "No duplicate content found among the checked files."
    noun = "group" if len(matches) == 1 else "groups"
    return f"Found {len(matches)} duplicate {noun}. " + ". ".join(matches) + ". No files changed."
