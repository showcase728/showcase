"""HTTP-приёмник заявок.

Один вход для всех каналов: сайт, Авито, лендинг на Tilda, форма обратной связи.
Отдаёт 200 сразу, разбирает заявку в фоне.

Почему так: Tilda и большинство форм считают заявку недоставленной, если ответ
пришёл дольше чем через несколько секунд, и начинают ретраить. Нейросеть
отвечает 2-4 секунды. Без фоновой задачи один и тот же лид приезжал бы дважды.

Запуск:  uvicorn app.main:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import logging
import os

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

from app import notify, qualify, sheets, store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("api")

# Общий секрет. Без него любой, кто узнает адрес, засыпет менеджера мусором.
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()

app = FastAPI(title="Приёмник заявок", docs_url=None, redoc_url=None)

# Поля, которые не несут смысла для менеджера и только засоряют текст заявки
SKIP_FIELDS = {"secret", "token", "formid", "formname", "tranid", "cookies", "utm_term"}


def flatten(payload: dict) -> str:
    """Форма может прислать что угодно и как угодно. Собираем всё осмысленное
    в один текст и отдаём разбор нейросети — это надёжнее, чем угадывать
    названия полей у каждого нового клиента."""
    parts = []
    for key, value in payload.items():
        if key.lower() in SKIP_FIELDS or value in (None, "", [], {}):
            continue
        if isinstance(value, (dict, list)):
            value = str(value)
        parts.append(f"{key}: {value}")
    return "\n".join(parts)


def process(text: str, source: str) -> None:
    """Фоновая обработка. Порядок важен: сначала сохранить, потом всё остальное."""
    lead = qualify.qualify(text, source)
    lead_id = store.save(lead)
    log.info("Лид #%s [%s] из %s", lead_id, lead["temperature"], source)
    notify.send(lead, lead_id)
    sheets.append(lead)


@app.post("/lead/{source}")
async def receive(source: str, request: Request, background: BackgroundTasks):
    if WEBHOOK_SECRET:
        provided = request.headers.get("x-secret") or request.query_params.get("secret")
        if provided != WEBHOOK_SECRET:
            raise HTTPException(status_code=403, detail="forbidden")

    content_type = request.headers.get("content-type", "")
    if content_type.startswith("application/json"):
        payload = await request.json()
        text = flatten(payload) if isinstance(payload, dict) else str(payload)
    elif "form" in content_type:
        text = flatten(dict(await request.form()))
    else:
        text = (await request.body()).decode("utf-8", errors="ignore")

    if not text.strip():
        raise HTTPException(status_code=400, detail="пустая заявка")

    background.add_task(process, text, source)
    return {"ok": True}


@app.get("/health")
async def health():
    return {
        "ok": True,
        "sheets": sheets.enabled(),
        "telegram": bool(notify.BOT_TOKEN and notify.CHAT_ID),
        "leads": store.counters(),
    }
