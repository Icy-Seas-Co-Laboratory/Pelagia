"""Open existing Registry databases with SQLite URI access modes."""

from __future__ import annotations

import sqlite3
from pathlib import PurePath, PureWindowsPath
from urllib.parse import quote


def _database_uri(path: PurePath, *, writable: bool) -> str:
    if not path.is_absolute():
        raise ValueError("Registry database paths must be absolute")
    if isinstance(path, PureWindowsPath):
        # Keep native separators and the extended-length prefix. Encoding the
        # path after file: keeps both verbatim and UNC paths out of the authority.
        uri = f"file:{quote(str(path), safe=':')}"
    else:
        uri = path.as_uri()
    return f"{uri}?mode={'rw' if writable else 'ro'}"


def connect_existing(path: PurePath, *, writable: bool = False) -> sqlite3.Connection:
    return sqlite3.connect(_database_uri(path, writable=writable), uri=True)
