"""One SQLite file holds the loaded register, drafts, the simulated outbox and replies."""
import json
import os
import sqlite3
from pathlib import Path

PATH = Path(os.environ.get("LOOSE_ENDS_DB", Path(__file__).parent.parent / "loose-ends.db"))
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value);
CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, position INTEGER, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS contacts (name TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drafts (person TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (id INTEGER PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS replies (id INTEGER PRIMARY KEY, data TEXT NOT NULL);
"""


def connect():
    db = sqlite3.connect(PATH, timeout=10)
    db.executescript(SCHEMA)
    return db


def meta(db, key, default=None):
    row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(db, key, value):
    db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))


def replace_all(db, name, content, items, contacts, settings):
    for table in ("meta", "items", "contacts", "drafts", "outbox", "replies"):
        db.execute(f"DELETE FROM {table}")
    set_meta(db, "file", name)
    set_meta(db, "original", content)
    set_meta(db, "settings", json.dumps(settings))
    db.executemany("INSERT INTO items VALUES (?, ?, ?)",
                   [(i["id"], n, json.dumps(i)) for n, i in enumerate(items)])
    db.executemany("INSERT OR REPLACE INTO contacts VALUES (?, ?)", [(c["name"], json.dumps(c)) for c in contacts])


def items(db):
    return [json.loads(r[0]) for r in db.execute("SELECT data FROM items ORDER BY position")]


def contacts(db):
    return [json.loads(r[0]) for r in db.execute("SELECT data FROM contacts ORDER BY rowid")]


def save_item(db, item):
    db.execute("UPDATE items SET data = ? WHERE id = ?", (json.dumps(item), item["id"]))


def save_contact(db, contact):
    db.execute("INSERT OR REPLACE INTO contacts VALUES (?, ?)", (contact["name"], json.dumps(contact)))


def drafts(db):
    return {r[0]: (r[1], json.loads(r[2])) for r in db.execute("SELECT * FROM drafts")}


def save_draft(db, person, fingerprint, data):
    db.execute("INSERT OR REPLACE INTO drafts VALUES (?, ?, ?)", (person, fingerprint, json.dumps(data)))


def log(db, table):
    return [{"id": r[0], **json.loads(r[1])} for r in db.execute(f"SELECT id, data FROM {table} ORDER BY id DESC")]
