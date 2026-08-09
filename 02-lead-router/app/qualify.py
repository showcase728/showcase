"""Разбор заявки: контакты — регулярками, смысл — нейросетью.

Телефон и почту принципиально НЕ доверяем нейросети: она периодически
переставляет цифры местами. Ошибка в одной цифре телефона = потерянный лид,
и заметят это через неделю. Регулярка не фантазирует.

Нейросеть отвечает за то, что регуляркой не берётся: суть запроса,
бюджет словами («до сотки»), и насколько лид горячий.
"""

from __future__ import annotations

import json
import re

from app import llm

# Два прохода. Сначала ищем номер с кодом страны, потом — голый десятизначный.
# Порядок важен: если сделать префикс необязательным в одной регулярке, движок
# найдёт совпадение на позицию раньше и съест первую цифру номера как разделитель
# — на строке "тел 79161234567" получится "+7 (791) 612-34-56".
PHONE_WITH_PREFIX = re.compile(
    r"(?:\+7|\b8|\b7)[\s\-(]*(\d{3})[\s\-)]*(\d{3})[\s\-]*(\d{2})[\s\-]*(\d{2})(?!\d)"
)
PHONE_BARE = re.compile(r"(?<!\d)(\d{3})[\s\-)]*(\d{3})[\s\-]*(\d{2})[\s\-]*(\d{2})(?!\d)")
EMAIL_RE = re.compile(r"[\w.\-+]+@[\w\-]+\.[\w.\-]+")

SPAM_MARKERS = ("продвижение вашего сайта", "seo-продвижение", "выгодное предложение для бизнеса")

SYSTEM = """Ты разбираешь входящие заявки в отдел продаж. Отвечаешь ТОЛЬКО валидным JSON, без пояснений и без markdown-обёртки.

Поля:
- name: имя клиента или null, если не назвался
- service: что именно нужно клиенту, 3-7 слов
- budget: бюджет числом в рублях или null. "до сотки" = 100000, "около 50 тыс" = 50000
- temperature: "hot" | "warm" | "spam"
    hot  — конкретная задача, есть срок или бюджет, готов обсуждать
    warm — интерес есть, но размыто: "сколько стоит?", "расскажите подробнее"
    spam — реклама чужих услуг, массовая рассылка, бессмысленный текст
- summary: одно предложение для менеджера — что нужно и что делать

Если поле не определяется — ставь null, не выдумывай."""


def extract_phone(text: str) -> str | None:
    match = PHONE_WITH_PREFIX.search(text) or PHONE_BARE.search(text)
    if not match:
        return None
    return "+7 ({}) {}-{}-{}".format(*match.groups())


def extract_email(text: str) -> str | None:
    match = EMAIL_RE.search(text)
    return match.group(0) if match else None


def _parse_json(raw: str) -> dict:
    """Модели любят обернуть JSON в ```json ... ``` вопреки инструкции."""
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"в ответе нет JSON: {raw[:200]}")
    return json.loads(cleaned[start : end + 1])


def qualify(text: str, source: str) -> dict:
    """Возвращает разобранную заявку. Никогда не бросает исключение:
    потерять лид из-за сбоя нейросети хуже, чем показать его неразобранным."""
    result = {
        "source": source,
        "raw": text,
        "phone": extract_phone(text),
        "email": extract_email(text),
        "name": None,
        "service": None,
        "budget": None,
        "temperature": "warm",
        "summary": text[:200],
    }

    lowered = text.lower()
    if any(marker in lowered for marker in SPAM_MARKERS):
        result["temperature"] = "spam"
        result["summary"] = "Похоже на рекламную рассылку"
        return result

    try:
        parsed = _parse_json(
            llm.chat(
                [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
                temperature=0.1,
            )
        )
    except Exception as exc:  # сеть, кривой JSON, отвалившийся провайдер
        result["summary"] = f"Не удалось разобрать автоматически ({exc.__class__.__name__}). Текст ниже."
        result["temperature"] = "warm"  # в сомнении отдаём менеджеру, а не в мусор
        return result

    for field in ("name", "service", "summary"):
        value = parsed.get(field)
        if isinstance(value, str) and value.strip():
            result[field] = value.strip()

    budget = parsed.get("budget")
    if isinstance(budget, (int, float)) and budget > 0:
        result["budget"] = int(budget)

    if parsed.get("temperature") in {"hot", "warm", "spam"}:
        result["temperature"] = parsed["temperature"]

    # Есть контакт — значит человек хочет, чтобы с ним связались. Это не спам.
    if result["temperature"] == "spam" and (result["phone"] or result["email"]):
        result["temperature"] = "warm"

    return result
