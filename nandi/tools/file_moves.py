"""Reversible organizer moves within a single approved folder and filesystem."""

from dataclasses import dataclass
import os
from pathlib import Path
import sys

from .file_catalog import CATEGORY, CHANGED, Folder, Item, Refused, directory, local_path, safe_name

EXISTS = "The destination already exists. Choose another name. No files were overwritten."


@dataclass(frozen=True)
class Move:
    item: Item
    target: Path

    def reverse(self):
        return Move(Item(self.target, self.item.identity), self.item.path)


@dataclass(frozen=True)
class Batch:
    folder: Folder
    moves: tuple[Move, ...]
    parents: tuple
    cleanup: tuple = ()

    def summary(self):
        root = self.folder.path
        return ". ".join(f'"{m.item.path.relative_to(root)}" to "{m.target.relative_to(root)}"'
                         for m in self.moves)


def _available(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise Refused(EXISTS)


def _parent(root, path):
    if path == root.path:
        if directory(path) != root.identity:
            raise Refused(CHANGED)
        return root.identity
    if path.parent != root.path or not safe_name(path.name) or not local_path(path):
        raise Refused("Choose one simple local subfolder name.")
    try:
        identity = directory(path)
    except FileNotFoundError:
        return None
    if identity[0] != root.identity[0]:
        raise Refused("Use the same local drive.")
    return identity


def by_type(folder, items, limit):
    """Skip collisions instead of blocking an entire folder behind one repeated name."""
    moves = []
    for item in items:
        target = folder.path / CATEGORY[item.path.suffix.lower()] / item.path.name
        if _parent(folder, target.parent) is not None:
            try:
                _available(target)
            except Refused:
                continue
        moves.append(Move(item, target))
        if len(moves) == limit:
            break
    if items and not moves:
        raise Refused("All matching destinations already exist. No files changed.")
    return moves


def inspect(folder, moves, cleanup=()):
    parents = {}
    for move in moves:
        src, dst = move.item.path, move.target
        for path in (src.parent, dst.parent):
            if path not in parents:
                parents[path] = _parent(folder, path)
        if parents[src.parent] is None or move.item.identity[0] != folder.identity[0]:
            raise Refused(CHANGED)
        move.item.check()
        _available(dst)
    return Batch(folder, tuple(moves), tuple(parents.items()), cleanup)


def _rename(src, dst):
    # Never fall back to shutil.move or a POSIX rename that can replace another file.
    if os.name == "nt":
        os.rename(src, dst)
    elif sys.platform.startswith("linux"):
        import ctypes
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is None or rename(-100, os.fsencode(src), -100, os.fsencode(dst), 1) != 0:
            raise OSError("Exclusive rename unavailable")
    else:
        raise Refused("Reviewed file moves require Windows or Linux with exclusive rename.")


def _transfer(folder, parents, move):
    src, dst = move.item.path, move.target
    for path in (src.parent, dst.parent):
        if not parents[path] or _parent(folder, path) != parents[path]:
            raise Refused(CHANGED)
    move.item.check()
    _available(dst)
    _rename(src, dst)


def _remove_empty(folder, created):
    for path, identity in created:
        try:
            if _parent(folder, path) == identity:
                path.rmdir()  # Only our own directory, and only while still empty.
        except (Refused, OSError):
            continue


def apply(batch, cancelled):
    folder = batch.folder
    if not folder.writable or inspect(folder, batch.moves, batch.cleanup) != batch:
        raise Refused(CHANGED)
    parents = dict(batch.parents)
    created, done = [], []
    try:
        for move in batch.moves:
            if cancelled():
                raise Refused("Interrupted.")
            parent = move.target.parent
            if parents[parent] is None:
                _parent(folder, folder.path)
                parent.mkdir()
                parents[parent] = _parent(folder, parent)
                created.append((parent, parents[parent]))
            _transfer(folder, parents, move)
            done.append(move.reverse())
            done[-1].item.check()
        if cancelled():
            raise Refused("Interrupted.")
        undo = inspect(folder, tuple(reversed(done)), tuple(created))
        if dict(undo.parents) != parents:
            raise Refused(CHANGED)
    except (Refused, OSError):
        uncertain = []
        for reverse in reversed(done):
            try:
                _transfer(folder, parents, reverse)
                reverse.reverse().item.check()
            except (Refused, OSError):
                uncertain.append(str(reverse.item.path.relative_to(folder.path)))
        _remove_empty(folder, created)
        if uncertain:
            raise Refused("I couldn't restore every file. Check these locations before retrying. "
                          + ", ".join(uncertain)) from None
        raise Refused("File operation stopped. No moves remain in effect.") from None
    _remove_empty(folder, batch.cleanup)
    return undo
