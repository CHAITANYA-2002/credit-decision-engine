"""SQLite access layer for CreditLens.

The database path comes from the DATABASE_PATH env var (or Flask config),
defaulting to ./creditlens.db locally. On Hugging Face Spaces set
DATABASE_PATH=/tmp/creditlens.db (the only writable path).
"""

import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    id               TEXT PRIMARY KEY,
    created_at       TEXT NOT NULL,
    payload_json     TEXT NOT NULL,
    status           TEXT NOT NULL,
    risk_probability REAL,
    risk_band        TEXT,
    decision         TEXT,
    decided_at       TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id TEXT NOT NULL,
    stage          TEXT NOT NULL,
    result         TEXT NOT NULL,
    reason_code    TEXT NOT NULL,
    detail_json    TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    FOREIGN KEY (application_id) REFERENCES applications (id)
);

CREATE INDEX IF NOT EXISTS idx_audit_application
    ON audit_log (application_id, id);
CREATE INDEX IF NOT EXISTS idx_applications_status
    ON applications (status, created_at);
"""

VALID_STATUSES = {
    "received", "docs_verified", "income_validated", "scored",
    "auto_approved", "auto_rejected", "pending_review", "approved", "rejected",
}


def get_db():
    """Per-request connection, closed automatically on teardown."""
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE_PATH"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(app):
    """Create tables if missing. Safe to call on every boot."""
    with sqlite3.connect(app.config["DATABASE_PATH"]) as conn:
        conn.executescript(SCHEMA)


def init_app(app):
    app.teardown_appcontext(close_db)
    init_db(app)
