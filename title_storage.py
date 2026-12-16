"""Load SQLite snapshots into memory and publish XZ files atomically."""

import lzma
import sqlite3
from contextlib import closing
from pathlib import Path


DATABASE_NAME = "titles_db.sqlite3.xz"


def default_database(directory: Path) -> Path:
    path = directory / DATABASE_NAME
    legacy = path.with_suffix("")
    return legacy if not path.exists() and legacy.is_file() else path


def open_database(path: Path, *, writable=False) -> sqlite3.Connection:
    if path.suffix.lower() != ".xz":
        if writable:
            return sqlite3.connect(path, timeout=30)
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)

    if not hasattr(sqlite3.Connection, "deserialize"):
        raise sqlite3.NotSupportedError("XZ databases require Python 3.11+ with SQLite deserialize support")
    db = sqlite3.connect(":memory:")
    try:
        if writable and not path.exists():
            legacy = path.with_suffix("")
            if legacy.is_file():
                with closing(open_database(legacy)) as source:
                    source.backup(db)
        else:
            try:
                data = lzma.decompress(path.read_bytes(), format=lzma.FORMAT_XZ)
            except lzma.LZMAError as error:
                raise sqlite3.DatabaseError(f"Cannot decompress {path}: {error}") from error
            if not data.startswith(b"SQLite format 3\0"):
                raise sqlite3.DatabaseError(f"Invalid SQLite database in {path}")
            db.deserialize(data)
        if not writable:
            db.execute("PRAGMA query_only = ON")
        return db
    except Exception:
        db.close()
        raise


def save_snapshot(db: sqlite3.Connection, path: Path, previous: bytes | None):
    """Publish only if the original archive is still current."""
    data = db.serialize()
    compressed = lzma.compress(data, format=lzma.FORMAT_XZ)
    pending = path.with_name(path.name + ".tmp")
    # Exclusive creation serializes concurrent publishers of the same archive.
    stream = pending.open("xb")
    try:
        with stream:
            stream.write(compressed)
        if lzma.decompress(pending.read_bytes()) != data:
            raise OSError("XZ verification failed")
        current = path.read_bytes() if path.exists() else None
        if current != previous:
            raise OSError(f"{path} changed during synchronization. Retry the update.")
        pending.replace(path)
    except Exception:
        pending.unlink(missing_ok=True)
        raise
