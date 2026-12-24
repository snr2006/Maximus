"""The saved search-bar pack runs as far as chat deletion needs them. Standard library only: no ``core`` import.

The file sits beside the chat database, and each run is tagged with a hash of the chat it belongs to."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from memory import db


def path():
    return Path(db.DB_PATH).with_name('pack_replay.db')


def owner(session_id):
    return hashlib.sha256(json.dumps(['pack-owner', session_id], separators=(',', ':')).encode()).hexdigest()


def forget(session_id):
    """Remove every saved run of one chat, overwriting its bytes. Raises sqlite3.Error or OSError if it cannot."""
    if not path().is_file():
        return 0
    with closing(sqlite3.connect(path(), timeout=5)) as connection, connection:
        connection.execute('PRAGMA secure_delete=ON')
        return connection.execute('DELETE FROM pack_runs WHERE owner=?', (owner(session_id),)).rowcount
