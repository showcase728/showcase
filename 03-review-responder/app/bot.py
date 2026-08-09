"""Telegram-бот подтверждения ответов + фоновый опрос маркетплейсов.

Один процесс делает две вещи: тянет новые отзывы по таймеру и обслуживает
кнопки. Разносить это на два контейнера при таком объёме смысла нет —
получилась бы очередь, брокер и вдвое больше поводов упасть.

Запуск:  python -m app.bot
"""

from __future__ import annotations

import asyncio
import html
import logging
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app import llm, marketplace, reply, store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bot")

BOT_TOKEN = os.environ["BOT_TOKEN"]
OWNER_CHAT_ID = os.environ["OWNER_CHAT_ID"]
POLL_INTERVAL_MIN = int(os.getenv("POLL_INTERVAL_MIN", "30"))
BATCH = int(os.getenv("FETCH_LIMIT", "20"))
# Оценки не выше этой всегда помечаются как требующие внимания.
# Автоответ на разгромный отзыв виден всем и стоит дороже, чем сэкономленная минута.
NEGATIVE_MAX = int(os.getenv("NEGATIVE_RATING_MAX", "2"))

# Кто может нажимать кнопки. Пусто — только владелец из OWNER_CHAT_ID.
ALLOWED = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}

MARKET_NAME = {"wb": "Wildberries", "ozon": "Ozon"}

dp = Dispatcher()


def keyboard(review_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Отправить", callback_data=f"send:{review_id}"),
                InlineKeyboardButton(text="Переписать", callback_data=f"redo:{review_id}"),
                InlineKeyboardButton(text="Пропустить", callback_data=f"skip:{review_id}"),
            ]
        ]
    )


def card(row: dict) -> str:
    stars = "★" * int(row["rating"] or 0) + "☆" * (5 - int(row["rating"] or 0))
    header = f"<b>{MARKET_NAME.get(row['marketplace'], row['marketplace'])}</b>  {stars}"
    if (row["rating"] or 0) <= NEGATIVE_MAX:
        header += "\n<b>Требует внимания</b>"

    text = html.escape((row["text"] or "").strip() or "(отзыв без текста)")
    product = html.escape(row["product"] or "")

    return (
        f"{header}\n"
        f"{product}\n\n"
        f"<i>Отзыв:</i>\n{text}\n\n"
        f"<i>Черновик ответа:</i>\n<b>{html.escape(row['draft'] or '')}</b>"
    )


def allowed(user_id: int) -> bool:
    return user_id in ALLOWED if ALLOWED else str(user_id) == str(OWNER_CHAT_ID)


@dp.message(Command("start"))
async def on_start(message: Message) -> None:
    await message.answer(
        "Я присылаю новые отзывы с маркетплейсов и черновики ответов.\n\n"
        "Кнопки: Отправить — публикует ответ, Переписать — генерирует другой вариант, "
        "Пропустить — оставляет отзыв без ответа.\n\n"
        f"Ваш chat_id: <code>{message.chat.id}</code>",
        parse_mode="HTML",
    )


@dp.message(Command("stats"))
async def on_stats(message: Message) -> None:
    if not allowed(message.from_user.id):
        return
    s = store.stats()
    await message.answer(
        f"Всего отзывов: {s['total']}\n"
        f"Ждут решения: {s.get('pending', 0)}\n"
        f"Отвечено: {s.get('sent', 0)}\n"
        f"Пропущено: {s.get('skipped', 0)}\n"
        f"Ошибок отправки: {s.get('failed', 0)}"
    )


@dp.message(Command("check"))
async def on_check(message: Message) -> None:
    """Ручной запуск опроса — не ждать полчаса при демонстрации клиенту."""
    if not allowed(message.from_user.id):
        return
    await message.answer("Проверяю маркетплейсы...")
    found = await poll_once(message.bot)
    await message.answer(f"Новых отзывов: {found}")


@dp.callback_query(F.data.regexp(r"^(send|redo|skip):\d+$"))
async def on_action(callback: CallbackQuery) -> None:
    if not allowed(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    action, raw_id = callback.data.split(":")
    review_id = int(raw_id)
    row = store.get(review_id)

    if not row:
        await callback.answer("Отзыв не найден", show_alert=True)
        return
    if row["status"] != "pending":
        # Кто-то уже нажал кнопку с другого устройства
        await callback.answer(f"Уже обработан: {row['status']}", show_alert=True)
        return

    if action == "skip":
        store.set_status(review_id, "skipped")
        await callback.message.edit_text(
            card(row) + "\n\n<i>Пропущен</i>", parse_mode="HTML"
        )
        await callback.answer("Пропущено")
        return

    if action == "redo":
        await callback.answer("Пишу другой вариант...")
        try:
            draft = await asyncio.to_thread(reply.build, dict(row), True)
        except llm.LLMError:
            log.exception("Не удалось перегенерировать ответ на отзыв #%s", review_id)
            await callback.answer("Нейросеть не ответила, попробуйте ещё раз", show_alert=True)
            return
        store.set_draft(review_id, draft)
        await callback.message.edit_text(
            card(store.get(review_id)), parse_mode="HTML", reply_markup=keyboard(review_id)
        )
        return

    # action == "send"
    await callback.answer("Отправляю...")
    try:
        await asyncio.to_thread(
            marketplace.answer, row["marketplace"], row["external_id"], row["draft"]
        )
    except Exception as exc:
        log.exception("Не удалось опубликовать ответ на отзыв #%s", review_id)
        store.set_status(review_id, "failed")
        await callback.message.edit_text(
            card(row) + f"\n\n<b>Ошибка отправки:</b> {html.escape(str(exc)[:200])}",
            parse_mode="HTML",
        )
        return

    store.set_status(review_id, "sent")
    await callback.message.edit_text(card(row) + "\n\n<b>Ответ отправлен</b>", parse_mode="HTML")


async def poll_once(bot: Bot) -> int:
    """Забирает новые отзывы, готовит черновики, шлёт карточки. Возвращает,
    сколько новых нашлось."""
    reviews = await asyncio.to_thread(marketplace.fetch_all, BATCH)
    new_count = 0

    for review in reviews:
        try:
            draft = await asyncio.to_thread(reply.build, review, False)
        except llm.LLMError:
            log.exception("Черновик не сгенерирован для %s", review.get("external_id"))
            continue

        review_id = await asyncio.to_thread(store.add_if_new, review, draft)
        if review_id is None:
            continue  # уже видели этот отзыв

        new_count += 1
        await bot.send_message(
            OWNER_CHAT_ID,
            card(store.get(review_id)),
            parse_mode="HTML",
            reply_markup=keyboard(review_id),
        )
        await asyncio.sleep(0.5)  # не упираемся в лимиты Telegram на пачке отзывов

    return new_count


async def poller(bot: Bot) -> None:
    while True:
        try:
            found = await poll_once(bot)
            if found:
                log.info("Новых отзывов: %s", found)
        except Exception:
            # Никогда не даём циклу умереть: маркетплейс полежит и вернётся
            log.exception("Сбой в цикле опроса")
        await asyncio.sleep(POLL_INTERVAL_MIN * 60)


async def main() -> None:
    if not marketplace.wb_enabled() and not marketplace.ozon_enabled():
        raise SystemExit("Не задан ни один маркетплейс: заполни WB_API_TOKEN или ключи Ozon")

    log.info("Проверка LLM (%s)...", llm.PROVIDER)
    await asyncio.to_thread(llm.healthcheck)
    log.info(
        "Запуск. WB: %s, Ozon: %s, опрос раз в %s мин",
        marketplace.wb_enabled(),
        marketplace.ozon_enabled(),
        POLL_INTERVAL_MIN,
    )

    bot = Bot(BOT_TOKEN)
    asyncio.create_task(poller(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
