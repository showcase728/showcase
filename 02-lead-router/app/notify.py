"""Уведомление менеджера в Telegram.

Голый HTTP к Bot API, без aiogram: здесь нужно только отправлять сообщения,
тащить ради этого фреймворк незачем.
"""

from __future__ import annotations

import html
import logging
import os

import httpx

log = logging.getLogger("notify")

BOT_TOKEN = os.getenv("NOTIFY_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("MANAGER_CHAT_ID", "").strip()
# Горячие лиды можно уводить в отдельный чат — например, руководителю отдела
HOT_CHAT_ID = os.getenv("HOT_CHAT_ID", "").strip() or CHAT_ID
# Спам по умолчанию не шлём никуда, он лежит в базе
NOTIFY_SPAM = os.getenv("NOTIFY_SPAM", "false").lower() == "true"

LABEL = {
    "hot": "ГОРЯЧИЙ",
    "warm": "Тёплый",
    "spam": "Спам",
}


def format_lead(lead: dict, lead_id: int) -> str:
    def row(title: str, value) -> str:
        return f"{title}: {html.escape(str(value))}\n" if value else ""

    text = f"<b>{LABEL.get(lead['temperature'], 'Заявка')} #{lead_id}</b>\n"
    text += f"Источник: {html.escape(lead.get('source', '—'))}\n\n"
    text += row("Имя", lead.get("name"))
    text += row("Телефон", lead.get("phone"))
    text += row("Почта", lead.get("email"))
    text += row("Запрос", lead.get("service"))
    if lead.get("budget"):
        text += f"Бюджет: {lead['budget']:,} ₽\n".replace(",", " ")
    text += f"\n{html.escape(lead.get('summary') or '')}\n"

    raw = str(lead.get("raw") or "")
    if raw:
        text += f"\n<i>Исходный текст:</i>\n<code>{html.escape(raw[:600])}</code>"
    return text


def send(lead: dict, lead_id: int) -> bool:
    if not BOT_TOKEN or not CHAT_ID:
        log.warning("Telegram не настроен — уведомление пропущено (лид #%s сохранён)", lead_id)
        return False
    if lead["temperature"] == "spam" and not NOTIFY_SPAM:
        return False

    chat = HOT_CHAT_ID if lead["temperature"] == "hot" else CHAT_ID
    try:
        resp = httpx.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={
                "chat_id": chat,
                "text": format_lead(lead, lead_id),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15.0,
        )
        if resp.status_code != 200:
            log.error("Telegram %s: %s", resp.status_code, resp.text)
            return False
        return True
    except httpx.HTTPError:
        # Сеть моргнула — лид уже в базе, ничего не потеряно
        log.exception("Не удалось отправить уведомление по лиду #%s", lead_id)
        return False
