"""Поиск по базе + формирование ответа.

Главное правило продукта: бот не выдумывает. Если в найденных кусках нет
ответа — он говорит об этом и зовёт менеджера. Один выдуманный срок гарантии,
показанный клиенту клиента, стоит дороже всей автоматизации.
"""

from __future__ import annotations

import os

from app import db, llm

# Порог косинусной близости. Ниже — считаем, что база про это ничего не знает.
# 0.45 подобран под GigaChat Embeddings. Для другой модели — и вообще на
# каждом новом проекте — прогони `python -m app.tune` и поправь значение.
MIN_SCORE = float(os.getenv("MIN_SCORE", "0.45"))
TOP_K = int(os.getenv("TOP_K", "4"))

COMPANY = os.getenv("COMPANY_NAME", "компании")

SYSTEM_PROMPT = f"""Ты — консультант {COMPANY}. Отвечаешь клиентам в Telegram.

Правила, нарушать нельзя:
1. Отвечай ТОЛЬКО тем, что есть в предоставленных фрагментах документов.
2. Если во фрагментах нет ответа — напиши ровно: НЕТ_ОТВЕТА
   Не догадывайся, не рассуждай по аналогии, не подставляй типичные для отрасли цифры.
3. Никогда не выдумывай цены, сроки, условия гарантии и возврата.
4. Отвечай коротко и по делу: 2–4 предложения, живым языком, без канцелярита.
5. Не упоминай слова «фрагмент», «документ», «контекст» — клиент их не видит.
"""

NO_ANSWER_REPLY = (
    "На этот вопрос у меня нет точного ответа в базе, а гадать не буду — "
    "чтобы не ввести вас в заблуждение.\n\n"
    "Передал вопрос менеджеру, с вами свяжутся."
)


def answer(question: str) -> tuple[str, bool, list[str]]:
    """Возвращает (текст ответа, нашли ли ответ, список источников)."""
    query_vec = llm.embed([question], kind="query")[0]
    hits = db.search(query_vec, top_k=TOP_K)

    relevant = [h for h in hits if h["score"] >= MIN_SCORE]
    if not relevant:
        return NO_ANSWER_REPLY, False, []

    context = "\n\n---\n\n".join(f"[{h['source']}]\n{h['text']}" for h in relevant)
    reply = llm.chat(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Фрагменты документов:\n\n{context}\n\nВопрос клиента: {question}",
            },
        ],
        temperature=0.2,  # низкая: нам нужна точность, а не красота слога
    )

    if "НЕТ_ОТВЕТА" in reply.upper() or "НЕТ ОТВЕТА" in reply.upper():
        return NO_ANSWER_REPLY, False, []

    sources = sorted({h["source"] for h in relevant})
    return reply, True, sources
