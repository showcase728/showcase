"""Локальное хранение заявок.

SQLite здесь — страховка, а не основное место жизни лида. Менеджер работает
в Telegram и в таблице. Но если Google Sheets отвалится или у клиента
кончится квота — заявки всё равно записаны и их можно выгрузить.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.getenv("DB_PATH", "data/leads.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT,
    name        TEXT,
    phone       TEXT,
    email       TEXT,
    service     TEXT,
    budget      INTEGER,
    temperature TEXT,
    summary     TEXT,
    raw         TEXT,
    created_at  TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_leads_created ON leads (created_at);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def save(lead: dict) -> int:
    conn = connect()
    with conn:
        cur = conn.execute(
            """INSERT INTO leads (source, name, phone, email, service, budget,
                                  temperature, summary, raw)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                lead.get("source"),
                lead.get("name"),
                lead.get("phone"),
                lead.get("email"),
                lead.get("service"),
                lead.get("budget"),
                lead.get("temperature"),
                lead.get("summary"),
                json.dumps(lead.get("raw"), ensure_ascii=False),
            ),
        )
    lead_id = cur.lastrowid
    conn.close()
    return lead_id


def counters() -> dict:
    conn = connect()
    rows = conn.execute(
        "SELECT temperature, COUNT(*) AS n FROM leads GROUP BY temperature"
    ).fetchall()
    total = conn.execute("SELECT COUNT(*) AS n FROM leads").fetchone()["n"]
    conn.close()
    return {"total": total, **{r["temperature"]: r["n"] for r in rows}}
