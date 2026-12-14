import sqlite3
from pathlib import Path

from platformdirs import user_data_path


ROOT = user_data_path("ImageGopher", appauthor=False)


def library(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "library.db")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sites(host TEXT PRIMARY KEY, url TEXT);
        CREATE TABLE IF NOT EXISTS scans(
            id INTEGER PRIMARY KEY, capability TEXT, operation TEXT, query TEXT,
            inputs TEXT, urls TEXT, supported TEXT,
            created TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE INDEX IF NOT EXISTS scans_capability ON scans(capability, id);
        CREATE TABLE IF NOT EXISTS image_origins(
            image_id INTEGER PRIMARY KEY, provider TEXT, site TEXT
        );
        CREATE TABLE IF NOT EXISTS searches(
            id INTEGER PRIMARY KEY, provider TEXT, query TEXT, site TEXT,
            created TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS images(
            id INTEGER PRIMARY KEY, search_id INTEGER, url TEXT, source TEXT,
            title TEXT, width INTEGER, height INTEGER, preview BLOB, saved TEXT,
            UNIQUE(search_id, url)
        );
    """)
    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
        db.executescript("""
            BEGIN;
            ALTER TABLE images ADD COLUMN linked INTEGER;
            PRAGMA user_version = 1;
            COMMIT;
        """)
    if db.execute("PRAGMA user_version").fetchone()[0] == 1:
        db.executescript("""
            BEGIN;
            UPDATE scans SET capability='Links', operation='Scan' WHERE capability='Galleries';
            PRAGMA user_version = 2;
            COMMIT;
        """)
    return db
