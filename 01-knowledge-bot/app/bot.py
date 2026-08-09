"""Telegram-бот-консультант по базе знаний.

Запуск:  python -m app.bot
"""

from __future__ import annotations

import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message

from app import db, llm, rag

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("bot")

BOT_TOKEN = os.environ["BOT_TOKEN"]
COMPANY = os.getenv("COMPANY_NAME", "компании")
# Чат, куда падают вопросы без ответа. Обычно — группа менеджеров.
MANAGER_CHAT_ID = os.getenv("MANAGER_CHAT_ID", "").strip()
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x}

GREETING = (
    f"Здравствуйте! Я консультант {COMPANY}.\n\n"
    "Спрашивайте про услуги, цены, сроки и условия — отвечу по нашим документам. "
    "Если чего-то не знаю, честно скажу и передам менеджеру."
)

dp = Dispatcher()


@dp.message(Command("start"))
async def on_start(message: Message) -> None:
    await message.answer(GREETING)


@dp.message(Command("stats"))
async def on_stats(message: Message) -> None:
    if message.from_user.id not in ADMIN_IDS:
        return  # молча: посторонним не показываем даже факт существования команды
    s = db.stats()
    share = f"{100 * (s['asked'] - s['missed']) // s['asked']}%" if s["asked"] else "—"
    await message.answer(
        f"База: {s['chunks']} фрагментов из {s['sources']} документов\n"
        f"Вопросов задано: {s['asked']}\n"
        f"Без ответа: {s['missed']}\n"
        f"Доля закрытых ботом: {share}"
    )


@dp.message(F.text & ~F.text.startswith("/"))
async def on_question(message: Message) -> None:
    question = message.text.strip()
    if len(question) < 3:
        await message.answer("Напишите вопрос чуть подробнее, пожалуйста.")
        return

    await message.bot.send_chat_action(message.chat.id, "typing")

    try:
        # rag.answer ходит в сеть и считает векторы — синхронный код.
        # Уводим его в поток, иначе один медленный запрос заморозит бота для всех.
        reply, answered, sources = await asyncio.to_thread(rag.answer, question)
    except llm.LLMError:
        log.exception("Провайдер не ответил")
        await message.answer(
            "Сервис временно недоступен. Попробуйте через пару минут — "
            "или напишите менеджеру, он ответит быстрее."
        )
        return

    if answered and sources and os.getenv("SHOW_SOURCES", "false").lower() == "true":
        reply += "\n\nИсточник: " + ", ".join(sources)

    await message.answer(reply)

    db.log_question(message.from_user.id, message.from_user.username, question, answered)

    if not answered and MANAGER_CHAT_ID:
        user = message.from_user
        handle = f"@{user.username}" if user.username else f"id{user.id}"
        await message.bot.send_message(
            MANAGER_CHAT_ID,
            f"Вопрос без ответа в базе\n\nОт: {handle}\nВопрос: {question}",
        )


async def main() -> None:
    stats = db.stats()
    if stats["chunks"] == 0:
        log.warning("База знаний пуста. Запусти: python -m app.ingest")
    else:
        log.info("База: %s фрагментов из %s документов", stats["chunks"], stats["sources"])

    # Проверяем ключи на старте: пусть падает здесь, а не на первом клиенте
    log.info("Проверка LLM (%s)...", llm.PROVIDER)
    await asyncio.to_thread(llm.healthcheck)
    log.info("LLM отвечает, запускаюсь")

    bot = Bot(BOT_TOKEN)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
