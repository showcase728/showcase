"""Подбор порога MIN_SCORE на реальной базе клиента.

Запуск:  python -m app.tune

Задаёшь вопросы, видишь score найденных фрагментов. Смысл: прогнать
10 вопросов, ответы на которые в базе ЕСТЬ, и 10, которых там нет.
Порог ставим между минимальным score первой группы и максимальным второй.

Это пятиминутное упражнение — но именно оно определяет, будет ли бот
выдумывать. Делай его на каждом проекте, значение по умолчанию не универсально.
"""

from __future__ import annotations

from app import db, llm


def main() -> None:
    if db.stats()["chunks"] == 0:
        print("База пуста. Сначала: python -m app.ingest")
        return

    print("Вводи вопросы. Пустая строка — выход.\n")
    while True:
        try:
            question = input("Вопрос: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not question:
            break

        vec = llm.embed([question], kind="query")[0]
        for hit in db.search(vec, top_k=5):
            preview = hit["text"][:110].replace("\n", " ")
            print(f"  {hit['score']:.3f}  [{hit['source']}]  {preview}...")
        print()


if __name__ == "__main__":
    main()
