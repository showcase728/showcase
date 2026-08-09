"""Загрузка базы знаний: папка с документами -> куски -> векторы -> SQLite.

Запуск:  python -m app.ingest
Читает всё из data/knowledge/: .pdf, .docx, .txt, .md

Гоняется вручную после того, как клиент прислал новые документы.
Это осознанно: автоматическое переиндексирование по таймеру означает, что
база может молча испортиться ночью, а разбираться придётся утром по звонку.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from app import db, llm

KNOWLEDGE_DIR = Path(os.getenv("KNOWLEDGE_DIR", "data/knowledge"))
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "800"))       # символов
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "150"))  # хвост предыдущего куска
EMBED_BATCH = 16


def read_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def read_docx(path: Path) -> str:
    import docx

    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs]
    # Прайсы и условия часто лежат в таблицах, а не в абзацах — их тоже забираем
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def read_any(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return read_pdf(path)
    if suffix == ".docx":
        return read_docx(path)
    if suffix in {".txt", ".md"}:
        return path.read_text(encoding="utf-8", errors="ignore")
    return ""


def split(text: str) -> list[str]:
    """Режем по абзацам, набирая куски до CHUNK_SIZE.

    Границы абзацев уважаем специально: разрыв посреди предложения ломает
    смысл куска, и нейросеть потом отвечает обрывками.
    """
    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    chunks: list[str] = []
    buffer = ""

    for paragraph in paragraphs:
        if len(buffer) + len(paragraph) + 1 <= CHUNK_SIZE:
            buffer = f"{buffer}\n{paragraph}" if buffer else paragraph
            continue
        if buffer:
            chunks.append(buffer)
            buffer = buffer[-CHUNK_OVERLAP:] + "\n" + paragraph
        else:
            # Один абзац длиннее лимита — режем его напрямую
            for i in range(0, len(paragraph), CHUNK_SIZE):
                chunks.append(paragraph[i : i + CHUNK_SIZE])
            buffer = ""

    if buffer.strip():
        chunks.append(buffer)
    return [c for c in chunks if len(c.strip()) > 40]  # мусорные обрывки отбрасываем


def main() -> int:
    if not KNOWLEDGE_DIR.exists():
        print(f"Нет папки {KNOWLEDGE_DIR}. Создай её и положи документы.")
        return 1

    files = [p for p in sorted(KNOWLEDGE_DIR.rglob("*")) if p.is_file()]
    if not files:
        print(f"В {KNOWLEDGE_DIR} пусто. Положи туда .pdf / .docx / .txt / .md")
        return 1

    pending: list[tuple[str, str]] = []
    for path in files:
        text = read_any(path)
        if not text.strip():
            print(f"  пропуск: {path.name} — не удалось извлечь текст")
            continue
        pieces = split(text)
        pending.extend((path.name, piece) for piece in pieces)
        print(f"  {path.name}: {len(pieces)} кусков")

    if not pending:
        print("Не набралось ни одного куска. Проверь, что PDF не сканы картинками.")
        return 1

    print(f"\nСчитаю векторы для {len(pending)} кусков...")
    rows: list[tuple[str, str, list[float]]] = []
    for i in range(0, len(pending), EMBED_BATCH):
        batch = pending[i : i + EMBED_BATCH]
        vectors = llm.embed([text for _, text in batch], kind="doc")
        rows.extend((source, text, vec) for (source, text), vec in zip(batch, vectors))
        print(f"  {min(i + EMBED_BATCH, len(pending))}/{len(pending)}")

    total = db.replace_all_chunks(rows)
    print(f"\nГотово. В базе {total} кусков из {len({s for s, _ in pending})} документов.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
