"""Дозапись строки в Google Sheets.

Необязательный модуль: если GOOGLE_CREDENTIALS_FILE не указан, всё молча
выключается, а заявки продолжают падать в SQLite и Telegram. Так клиент,
который не хочет возиться с сервисным аккаунтом Google, всё равно получает
работающую систему.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime

log = logging.getLogger("sheets")

CREDENTIALS_FILE = os.getenv("GOOGLE_CREDENTIALS_FILE", "").strip()
SPREADSHEET_ID = os.getenv("GOOGLE_SPREADSHEET_ID", "").strip()
WORKSHEET = os.getenv("GOOGLE_WORKSHEET", "Заявки")

HEADER = ["Дата", "Источник", "Оценка", "Имя", "Телефон", "Почта", "Запрос", "Бюджет", "Комментарий"]

_worksheet = None


def enabled() -> bool:
    return bool(CREDENTIALS_FILE and SPREADSHEET_ID)


def _get_worksheet():
    """Ленивое подключение: держим один объект на всё время жизни процесса."""
    global _worksheet
    if _worksheet is not None:
        return _worksheet

    import gspread

    client = gspread.service_account(filename=CREDENTIALS_FILE)
    spreadsheet = client.open_by_key(SPREADSHEET_ID)
    try:
        _worksheet = spreadsheet.worksheet(WORKSHEET)
    except gspread.WorksheetNotFound:
        _worksheet = spreadsheet.add_worksheet(title=WORKSHEET, rows=1000, cols=len(HEADER))
        _worksheet.append_row(HEADER)
    return _worksheet


def append(lead: dict) -> bool:
    if not enabled():
        return False
    try:
        _get_worksheet().append_row(
            [
                datetime.now().strftime("%d.%m.%Y %H:%M"),
                lead.get("source", ""),
                lead.get("temperature", ""),
                lead.get("name") or "",
                lead.get("phone") or "",
                lead.get("email") or "",
                lead.get("service") or "",
                lead.get("budget") or "",
                lead.get("summary") or "",
            ],
            value_input_option="USER_ENTERED",
        )
        return True
    except Exception:
        # Квота Google, отозванный доступ, переименованный лист — что угодно.
        # Лид уже в SQLite и ушёл в Telegram, поэтому просто пишем в лог.
        log.exception("Не удалось записать строку в Google Sheets")
        return False
