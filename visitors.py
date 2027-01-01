"""The public copy (GRANDPA_VISITORS=<folder>): every browser gets its own portfolio.

A random cookie names the visitor, and their portfolio is one SQLite file of their
own. Until they change something they read the shared sample, so a passer-by leaves
nothing on disk. With GRANDPA_VISITORS unset none of this applies and the app keeps
its single portfolio.db.

    python visitors.py create backup.json    # a lasting private portfolio; prints its key
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
from contextvars import ContextVar

ROOT = os.environ.get("GRANDPA_VISITORS", "")
COOKIE = "gp_visitor"
COOKIE_SECONDS = 400 * 86400        # the longest a browser will keep one
MAX_VISITORS, IDLE_DAYS = 2000, 30

visitor: ContextVar[str | None] = ContextVar("visitor", default=None)
_lock = threading.Lock()


class NoRoom(Exception):
    """Nowhere to save this visitor's change; the message is shown to them."""


def on() -> bool:
    return bool(ROOT)


def valid(key: str | None) -> str | None:
    return key if key and re.fullmatch(r"[0-9a-f]{32}", key) else None


def new_key() -> str:
    return secrets.token_hex(16)


def folder(key: str) -> str:
    # Hashed, so a look at the disk does not hand over anyone's key.
    return os.path.join(ROOT, hashlib.sha256(key.encode()).hexdigest())


def sample_path() -> str:
    return os.path.join(ROOT, "sample.db")


def saved(key: str | None) -> str | None:
    """The visitor's own file, or None if they have not changed anything yet."""
    path = os.path.join(folder(key), "portfolio.db") if key else ""
    return path if path and os.path.exists(path) else None


def all_saved() -> list[str]:
    found = (os.path.join(e.path, "portfolio.db") for e in os.scandir(ROOT) if e.is_dir())
    return [p for p in found if os.path.exists(p)]


def database(write: bool) -> str:
    key = visitor.get()
    path = saved(key)
    if path:
        if time.time() - os.path.getmtime(folder(key)) > 3600:
            os.utime(folder(key))           # looking counts as use; _make_room goes by this
        return path
    if not write:
        return sample_path()
    if not key:
        raise NoRoom("Saving needs a cookie. Allow cookies for this site and reload the page.")
    with _lock:
        return saved(key) or _create(key)


def _create(key: str) -> str:
    """Give the visitor their own copy of the sample to change."""
    _make_room()
    home = folder(key)
    os.makedirs(home, mode=0o700, exist_ok=True)
    path = os.path.join(home, "portfolio.db")
    src, dst = sqlite3.connect(sample_path()), sqlite3.connect(path + ".new")
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    os.replace(path + ".new", path)         # never visible half-copied
    return path


def _make_room() -> None:
    homes = [e for e in os.scandir(ROOT) if e.is_dir()]
    if len(homes) < MAX_VISITORS:
        return
    old = [e for e in homes if time.time() - e.stat().st_mtime > IDLE_DAYS * 86400
           and not os.path.exists(os.path.join(e.path, "keep"))]
    if not old:
        raise NoRoom("The public copy has no room for another saved portfolio right now.")
    for e in old:
        shutil.rmtree(e.path, ignore_errors=True)


def backups() -> str:
    key = visitor.get()
    if not key:
        raise NoRoom("Saving needs a cookie. Allow cookies for this site and reload the page.")
    return os.path.join(folder(key), "backups")


if __name__ == "__main__":
    import json
    import sys

    if len(sys.argv) != 3 or sys.argv[1] != "create" or not on():
        raise SystemExit("usage: GRANDPA_VISITORS=<folder> python visitors.py create <backup.json | ->")
    import app

    with sys.stdin if sys.argv[2] == "-" else open(sys.argv[2]) as fh:
        data = json.load(fh)
    key = new_key()
    # `app` imported this file under its real name, with its own ContextVar.
    app.visitors.visitor.set(key)
    app.import_portfolio(data, "replace")
    open(os.path.join(folder(key), "keep"), "w").close()    # never cleared for being idle
    print(key)
