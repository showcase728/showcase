"""Хранилище базы знаний: SQLite + векторы в BLOB.

Почему не Chroma/Qdrant/pgvector: у клиента база — это 200–2000 кусков текста.
Перебор в numpy по такому объёму занимает единицы миллисекунд. Отдельный
векторный сервис здесь добавил бы контейнер, порт и ещё одну точку отказа,
не дав ничего взамен. Если база вырастет за ~50 000 кусков — тогда Qdrant.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import numpy as np

DB_PATH = Path(os.getenv("DB_PATH", "data/knowledge.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    source    TEXT NOT NULL,   -- имя файла, чтобы бот мог сослаться на источник
    text      TEXT NOT NULL,
    embedding BLOB NOT NULL    -- float32, длина = размерности модели
);

CREATE TABLE IF NOT EXISTS questions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER,
    username   TEXT,
    question   TEXT,
    answered   INTEGER,        -- 1 если нашли ответ в базе, 0 если ушло на менеджера
    created_at TEXT DEFAULT (datetime('now'))
);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def replace_all_chunks(rows: list[tuple[str, str, list[float]]]) -> int:
    """rows: (source, text, embedding). Полностью заменяет базу — так проще
    объяснить клиенту: «перезалил папку, нажал ingest, база актуальна»."""
    conn = connect()
    with conn:
        conn.execute("DELETE FROM chunks")
        conn.executemany(
            "INSERT INTO chunks (source, text, embedding) VALUES (?, ?, ?)",
            [
                (source, text, np.asarray(vec, dtype=np.float32).tobytes())
                for source, text, vec in rows
            ],
        )
    count = conn.execute("SELECT COUNT(*) AS n FROM chunks").fetchone()["n"]
    conn.close()
    return count


def search(query_vec: list[float], top_k: int = 4) -> list[dict]:
    """Косинусная близость перебором. Возвращает top_k кусков со score."""
    conn = connect()
    rows = conn.execute("SELECT source, text, embedding FROM chunks").fetchall()
    conn.close()
    if not rows:
        return []

    matrix = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
    query = np.asarray(query_vec, dtype=np.float32)

    # Нормируем и берём скалярное произведение — это и есть косинус.
    # 1e-10 в знаменателе страхует от нулевого вектора (пустой кусок текста).
    matrix_norm = matrix / (np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-10)
    query_norm = query / (np.linalg.norm(query) + 1e-10)
    scores = matrix_norm @ query_norm

    best = np.argsort(scores)[::-1][:top_k]
    return [
        {"source": rows[i]["source"], "text": rows[i]["text"], "score": float(scores[i])}
        for i in best
    ]


def log_question(user_id: int, username: str | None, question: str, answered: bool) -> None:
    """Лог вопросов — это не аналитика ради аналитики. Через месяц показываешь
    клиенту, о чём его спрашивают чаще всего, и продаёшь доработку базы."""
    conn = connect()
    with conn:
        conn.execute(
            "INSERT INTO questions (user_id, username, question, answered) VALUES (?, ?, ?, ?)",
            (user_id, username, question, int(answered)),
        )
    conn.close()


def stats() -> dict:
    conn = connect()
    chunks = conn.execute("SELECT COUNT(*) AS n FROM chunks").fetchone()["n"]
    sources = conn.execute("SELECT COUNT(DISTINCT source) AS n FROM chunks").fetchone()["n"]
    asked = conn.execute("SELECT COUNT(*) AS n FROM questions").fetchone()["n"]
    missed = conn.execute("SELECT COUNT(*) AS n FROM questions WHERE answered = 0").fetchone()["n"]
    conn.close()
    return {"chunks": chunks, "sources": sources, "asked": asked, "missed": missed}
