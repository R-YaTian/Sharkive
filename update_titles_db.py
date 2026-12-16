"""Create or incrementally synchronize the Switch title database (Python 3.11+)."""

import argparse
import json
import re
import sqlite3
import sys
import requests
from collections import defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path
from fetch import get_proxy_config
from title_storage import DATABASE_NAME, open_database, save_snapshot


CNMTS_URL = "https://raw.githubusercontent.com/blawar/titledb/master/cnmts.json"
VERSIONS_URL = "https://raw.githubusercontent.com/borntohonk/titledb/master/versions.json"


def hex_id(value, length):
    if not isinstance(value, str) or not re.fullmatch(rf"[0-9a-fA-F]{{{length}}}", value):
        raise ValueError(f"Invalid {length}-digit hex ID: {value!r}")
    return value.upper()


def read_title_names_and_regions(path):
    names_and_regions = {}
    with path.open(encoding="utf-8-sig") as source:
        if source.readline().rstrip("\r\n") != "id|name|region":
            raise ValueError(f"{path}: expected id|name|region")
        for number, line in enumerate(source, 2):
            if not line.strip():
                continue
            try:
                raw_id, rest = line.rstrip("\r\n").split("|", 1)
                name, region = rest.rsplit("|", 1)
                key = hex_id(raw_id.strip(), 16)
                entry = (name.strip() or None, region.strip() or "XX")
                if key in names_and_regions and names_and_regions[key] != entry:
                    raise ValueError(f"conflicting entries for {key}")
                names_and_regions[key] = entry
            except ValueError as error:
                raise ValueError(f"{path}:{number}: {error}") from error
    return names_and_regions


def read_overrides(path):
    overrides = {}
    with path.open(encoding="utf-8-sig") as source:
        if source.readline().rstrip("\r\n") != "id|name|region|buildids":
            raise ValueError(f"{path}: expected id|name|region|buildids")
        for number, line in enumerate(source, 2):
            if not line.strip():
                continue
            try:
                raw_id, rest = line.split("|", 1)
                name, region, raw_builds = rest.rsplit("|", 2)
                title = hex_id(raw_id.strip(), 16)
                short_ids = {hex_id(b.strip(), 16) for b in raw_builds.split(";") if b.strip()}
                if title in overrides:
                    raise ValueError(f"duplicate title {title}; separate build IDs with ';'")
                overrides[title] = (name.strip(), region.strip(), short_ids)
            except ValueError as error:
                raise ValueError(f"{path}:{number}: {error}") from error
    return overrides


def fetch_json(url, proxies=None, timeout=60):
    response = requests.get(url, proxies=proxies, timeout=timeout)
    response.raise_for_status()
    return json.loads(response.content.decode("utf-8-sig"))


def read_snapshot(directory):
    names_and_regions = read_title_names_and_regions(directory / "extra_db.csv")
    names_and_regions.update(read_title_names_and_regions(directory / "titles_db.csv"))
    overrides = read_overrides(directory / "override.csv")
    proxies = get_proxy_config()
    dates = {hex_id(k, 16): v for k, v in fetch_json(VERSIONS_URL, proxies=proxies).items()}
    metadata = fetch_json(CNMTS_URL, proxies=proxies)

    titles = {}
    versions = {}
    builds = defaultdict(set)
    for raw_id, records in metadata.items():
        for raw_version, record in records.items():
            kind = record["titleType"]
            if kind not in (128, 129):
                continue
            title = hex_id(raw_id, 16)
            if kind == 129:
                title = title[:-3] + "0" + title[-2:]
            version = int(raw_version)
            titles[title] = names_and_regions.get(title, (None, "XX"))
            versions.setdefault((title, 0), None)
            key = (title, version)
            versions.setdefault(key, None)
            if kind == 129 and version:
                day = dates.get(title, {}).get(str(version))
                if day:
                    versions[key] = date.fromisoformat(day).isoformat()
            for entry in record["contentEntries"]:
                if entry["type"] == 1 and entry.get("buildId"):
                    builds[key].add(hex_id(entry["buildId"], 64))

    apply_overrides(overrides, names_and_regions, titles, versions, builds)
    return titles, versions, builds


def apply_overrides(overrides, names_and_regions, titles, versions, builds):
    classified = defaultdict(set)
    for (title, version), values in builds.items():
        if title in overrides and version >= 0:
            classified[title].update(value[:16] for value in values)

    for title, (name, region, short_ids) in overrides.items():
        if title not in titles and not short_ids:
            continue
        default_name, default_region = names_and_regions.get(title, (None, "XX"))
        if default_region == "XX" and region:
            default_region = region
        titles[title] = (name or default_name, default_region)
        versions.setdefault((title, 0), None)
        # Recompute the unclassified set from the complete CNMT snapshot on every run.
        remaining = short_ids - classified[title]
        if remaining:
            versions[title, -1] = None
            builds[title, -1] = remaining


VERSION_SCHEMA = (
    """CREATE TABLE title_versions (
        title_id TEXT COLLATE NOCASE NOT NULL REFERENCES titles(title_id),
        version INTEGER NOT NULL CHECK(typeof(version) = 'integer' AND version >= -1),
        release_date TEXT,
        PRIMARY KEY(title_id, version)) WITHOUT ROWID""",
    """CREATE TABLE version_builds (
        title_id TEXT COLLATE NOCASE NOT NULL, version INTEGER NOT NULL,
        buildid TEXT COLLATE NOCASE NOT NULL
            CHECK(length(buildid) IN (16, 64) AND buildid NOT GLOB '*[^0-9A-Fa-f]*'),
        buildid_short TEXT COLLATE NOCASE GENERATED ALWAYS AS (substr(buildid, 1, 16)) VIRTUAL,
        PRIMARY KEY(title_id, version, buildid),
        FOREIGN KEY(title_id, version) REFERENCES title_versions(title_id, version)) WITHOUT ROWID""",
    "CREATE INDEX idx_title_build ON version_builds(title_id, buildid_short)",
)


def ensure_schema(db) -> bool:
    """Return whether this transaction created or upgraded the schema."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == 2:
        return False
    if version == 0 and not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1"
    ).fetchone():
        db.execute("""CREATE TABLE titles (
            title_id TEXT COLLATE NOCASE PRIMARY KEY NOT NULL,
            name TEXT, region TEXT NOT NULL DEFAULT 'XX')""")
        db.execute("CREATE INDEX idx_title_name ON titles(name COLLATE NOCASE)")
    elif version == 1:
        # SQLite requires rebuilding both related tables to change CHECK constraints.
        db.execute("ALTER TABLE title_versions RENAME TO old_versions")
        db.execute("ALTER TABLE version_builds RENAME TO old_builds")
        db.execute("DROP INDEX idx_title_build")
    else:
        raise ValueError(f"Unsupported database schema version {version}")

    for statement in VERSION_SCHEMA:
        db.execute(statement)
    if version == 1:
        db.execute("INSERT INTO title_versions SELECT title_id, version, release_date FROM old_versions")
        db.execute("""INSERT INTO version_builds (title_id, version, buildid)
                      SELECT title_id, version, buildid FROM old_builds""")
        db.execute("DROP TABLE old_builds")
        db.execute("DROP TABLE old_versions")
    db.execute("PRAGMA user_version = 2")
    return True


def synchronize(db, snapshot):
    titles, versions, builds = snapshot
    tables = (
        ("titles", ("title_id",), ("name", "region"),
         ((k, *v) for k, v in titles.items())),
        ("title_versions", ("title_id", "version"), ("release_date",),
         ((*k, v) for k, v in versions.items())),
        ("version_builds", ("title_id", "version", "buildid"), (),
         ((*k, value) for k, values in builds.items() for value in values)),
    )
    db.execute("PRAGMA foreign_keys = ON")
    with db:
        db.execute("BEGIN IMMEDIATE")
        schema_changed = ensure_schema(db)

        # Stage the snapshot so stale rows can be removed in foreign-key order.
        for table, keys, fields, rows in tables:
            columns = ", ".join(keys + fields)
            db.execute(f"CREATE TEMP TABLE src_{table} AS SELECT {columns} FROM {table} LIMIT 0")
            db.execute(f"CREATE UNIQUE INDEX temp.idx_{table} ON src_{table} ({', '.join(keys)})")
            slots = ", ".join("?" for _ in keys + fields)
            db.executemany(f"INSERT INTO src_{table} VALUES ({slots})", rows)

        changes = {}
        for table, keys, fields, _ in tables:
            columns = ", ".join(keys + fields)
            action = "NOTHING"
            if fields:
                assignments = ", ".join(f"{f}=excluded.{f}" for f in fields)
                differs = " OR ".join(f"{table}.{f} IS NOT excluded.{f}" for f in fields)
                action = f"UPDATE SET {assignments} WHERE {differs}"
            changes[table] = db.execute(
                f"INSERT INTO {table} ({columns}) SELECT {columns} FROM src_{table} WHERE 1 "
                f"ON CONFLICT ({', '.join(keys)}) DO {action}"
            ).rowcount
        for table, keys, _, _ in reversed(tables):
            match = " AND ".join(f"s.{k}={table}.{k}" for k in keys)
            changes[table] += db.execute(
                f"DELETE FROM {table} WHERE NOT EXISTS (SELECT 1 FROM src_{table} s WHERE {match})"
            ).rowcount
            db.execute(f"DROP TABLE temp.src_{table}")
    # VACUUM must run after the import transaction commits.
    if schema_changed:
        try:
            db.execute("VACUUM")
        except sqlite3.Error as error:
            print(f"Warning: Import committed, but VACUUM failed: {error}", file=sys.stderr)
    return changes


def update_database(path, snapshot):
    archived = path.suffix.lower() == ".xz"
    previous = path.read_bytes() if archived and path.exists() else None
    with closing(open_database(path, writable=True)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        changes = synchronize(db, snapshot)
        if archived and (previous is None or any(changes.values()) or
                         version != db.execute("PRAGMA user_version").fetchone()[0]):
            save_snapshot(db, path, previous)
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=Path(__file__).resolve().parent / "db",
                        help="directory containing the input files")
    parser.add_argument("--db", type=Path, help=f"output database (default: SOURCE_DIR/{DATABASE_NAME})")
    args = parser.parse_args()
    path = args.db or args.source_dir / DATABASE_NAME
    try:
        snapshot = read_snapshot(args.source_dir)
        changes = update_database(path, snapshot)
        print(path.resolve())
        for table, count in changes.items():
            print(f"{table}: {count} rows changed")
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        parser.exit(1, f"Import failed: {error}\n")


if __name__ == "__main__":
    main()
