"""Хранение отзывов и черновиков ответов.

Ключевое здесь — UNIQUE(marketplace, external_id). Опрос маркетплейса идёт
по кругу, и один и тот же отзыв приезжает снова и снова, пока на него не
ответили. Без этого ограничения менеджер получил бы один отзыв двадцать раз.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.getenv("DB_PATH", "data/reviews.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    marketplace TEXT NOT NULL,
    external_id TEXT NOT NULL,
    product     TEXT,
    rating      INTEGER,
    text        TEXT,
    draft       TEXT,
    status      TEXT NOT NULL DEFAULT 'pending',  -- pending | sent | skipped | failed
    created_at  TEXT DEFAULT (datetime('now', 'localtime')),
    sent_at     TEXT,
    UNIQUE (marketplace, external_id)
);
CREATE INDEX IF NOT EXISTS idx_reviews_status ON reviews (status);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def add_if_new(review: dict, draft: str) -> int | None:
    """Возвращает id новой записи или None, если отзыв уже видели."""
    conn = connect()
    with conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO reviews
               (marketplace, external_id, product, rating, text, draft)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                review["marketplace"],
                str(review["external_id"]),
                review.get("product", ""),
                review.get("rating", 0),
                review.get("text", ""),
                draft,
            ),
        )
    review_id = cur.lastrowid if cur.rowcount else None
    conn.close()
    return review_id


def get(review_id: int) -> dict | None:
    conn = connect()
    row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def set_draft(review_id: int, draft: str) -> None:
    conn = connect()
    with conn:
        conn.execute("UPDATE reviews SET draft = ? WHERE id = ?", (draft, review_id))
    conn.close()


def set_status(review_id: int, status: str) -> None:
    conn = connect()
    with conn:
        conn.execute(
            "UPDATE reviews SET status = ?, sent_at = datetime('now', 'localtime') WHERE id = ?",
            (status, review_id),
        )
    conn.close()


def stats() -> dict:
    conn = connect()
    rows = conn.execute("SELECT status, COUNT(*) AS n FROM reviews GROUP BY status").fetchall()
    total = conn.execute("SELECT COUNT(*) AS n FROM reviews").fetchone()["n"]
    conn.close()
    return {"total": total, **{r["status"]: r["n"] for r in rows}}
