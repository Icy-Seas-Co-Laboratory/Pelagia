from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import PureWindowsPath
from urllib.parse import unquote, urlsplit

import pytest

from registry_sqlite import _database_uri, connect_existing


@pytest.mark.parametrize(
    "filename",
    [
        r"F:\export pelagia\café #%3F.sqlite",
        r"\\?\F:\export pelagia\café #%3F.sqlite",
        r"\\registry-host\share\café #%3F.sqlite",
        r"\\?\UNC\registry-host\share\café #%3F.sqlite",
    ],
)
def test_windows_uri_preserves_native_path_without_authority(filename):
    uri = urlsplit(_database_uri(PureWindowsPath(filename), writable=False))

    assert uri.scheme == "file"
    assert uri.netloc == uri.fragment == ""
    assert unquote(uri.path) == filename
    assert uri.query == "mode=ro"


def test_connect_existing_preserves_access_modes(tmp_path):
    path = tmp_path / "café #%3F.sqlite"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE sample(value INTEGER)")
        connection.execute("INSERT INTO sample VALUES (1)")
    if isinstance(path, PureWindowsPath):
        path = type(path)("\\\\?\\" + str(path))

    with closing(connect_existing(path)) as connection:
        assert connection.execute("SELECT value FROM sample").fetchone() == (1,)
        with pytest.raises(sqlite3.OperationalError) as error:
            connection.execute("UPDATE sample SET value = 2")
        assert error.value.sqlite_errorcode == sqlite3.SQLITE_READONLY

    with closing(connect_existing(path, writable=True)) as connection, connection:
        connection.execute("UPDATE sample SET value = 2")
    with closing(connect_existing(path)) as connection:
        assert connection.execute("SELECT value FROM sample").fetchone() == (2,)

    missing = path.with_name("missing.sqlite")
    with pytest.raises(sqlite3.OperationalError) as error:
        connect_existing(missing, writable=True)
    assert error.value.sqlite_errorcode == sqlite3.SQLITE_CANTOPEN
    assert not missing.exists()
