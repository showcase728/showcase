"""Клиенты API Wildberries и Ozon: забрать неотвеченные отзывы, отправить ответ.

ВАЖНО про Ozon: работа с отзывами через API доступна только на подписке
Premium Plus. Проверь это на брифе, до того как назвал срок и цену — иначе
проект встанет на середине и виноват будешь ты.

Оба API периодически меняют формат полей. Если что-то отвалилось —
сверься с текущей документацией продавца, тут ровно два места на маркетплейс.
"""

from __future__ import annotations

import logging
import os

import httpx

log = logging.getLogger("marketplace")

TIMEOUT = httpx.Timeout(30.0, connect=10.0)

WB_TOKEN = os.getenv("WB_API_TOKEN", "").strip()
OZON_CLIENT_ID = os.getenv("OZON_CLIENT_ID", "").strip()
OZON_API_KEY = os.getenv("OZON_API_KEY", "").strip()


class MarketplaceError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Wildberries
# --------------------------------------------------------------------------


def wb_enabled() -> bool:
    return bool(WB_TOKEN)


def wb_fetch(limit: int = 20) -> list[dict]:
    """Неотвеченные отзывы. Приводим к общему виду, чтобы остальной код
    не знал, с какого маркетплейса пришёл отзыв."""
    resp = httpx.get(
        "https://feedbacks-api.wildberries.ru/api/v1/feedbacks",
        headers={"Authorization": WB_TOKEN},
        params={"isAnswered": "false", "take": limit, "skip": 0, "order": "dateDesc"},
        timeout=TIMEOUT,
    )
    if resp.status_code != 200:
        raise MarketplaceError(f"WB {resp.status_code}: {resp.text[:300]}")

    feedbacks = (resp.json().get("data") or {}).get("feedbacks") or []
    return [
        {
            "marketplace": "wb",
            "external_id": item["id"],
            "product": (item.get("productDetails") or {}).get("productName", ""),
            "rating": item.get("productValuation", 0),
            "text": " ".join(
                part
                for part in (
                    item.get("text", ""),
                    item.get("pros", "") and f"Плюсы: {item['pros']}",
                    item.get("cons", "") and f"Минусы: {item['cons']}",
                )
                if part
            ).strip(),
        }
        for item in feedbacks
    ]


def wb_answer(external_id: str, text: str) -> None:
    resp = httpx.patch(
        "https://feedbacks-api.wildberries.ru/api/v1/feedbacks",
        headers={"Authorization": WB_TOKEN},
        json={"id": external_id, "text": text},
        timeout=TIMEOUT,
    )
    if resp.status_code not in (200, 204):
        raise MarketplaceError(f"WB ответ {resp.status_code}: {resp.text[:300]}")


# --------------------------------------------------------------------------
# Ozon
# --------------------------------------------------------------------------


def ozon_enabled() -> bool:
    return bool(OZON_CLIENT_ID and OZON_API_KEY)


def _ozon_headers() -> dict:
    return {"Client-Id": OZON_CLIENT_ID, "Api-Key": OZON_API_KEY}


def ozon_fetch(limit: int = 20) -> list[dict]:
    resp = httpx.post(
        "https://api-seller.ozon.ru/v1/review/list",
        headers=_ozon_headers(),
        json={"limit": limit, "status": "UNPROCESSED", "sort_dir": "DESC"},
        timeout=TIMEOUT,
    )
    if resp.status_code == 403:
        raise MarketplaceError(
            "Ozon 403: скорее всего нет подписки Premium Plus — без неё API отзывов закрыт"
        )
    if resp.status_code != 200:
        raise MarketplaceError(f"Ozon {resp.status_code}: {resp.text[:300]}")

    return [
        {
            "marketplace": "ozon",
            "external_id": item["id"],
            "product": item.get("sku", ""),
            "rating": item.get("rating", 0),
            "text": (item.get("text") or "").strip(),
        }
        for item in (resp.json().get("reviews") or [])
    ]


def ozon_answer(external_id: str, text: str) -> None:
    resp = httpx.post(
        "https://api-seller.ozon.ru/v1/review/comment/create",
        headers=_ozon_headers(),
        json={"review_id": external_id, "text": text, "mark_review_as_processed": True},
        timeout=TIMEOUT,
    )
    if resp.status_code != 200:
        raise MarketplaceError(f"Ozon ответ {resp.status_code}: {resp.text[:300]}")


# --------------------------------------------------------------------------
# Общий вход
# --------------------------------------------------------------------------


def fetch_all(limit: int = 20) -> list[dict]:
    """Сбой одного маркетплейса не должен останавливать второй."""
    reviews: list[dict] = []
    for name, enabled, fetch in (
        ("WB", wb_enabled, wb_fetch),
        ("Ozon", ozon_enabled, ozon_fetch),
    ):
        if not enabled():
            continue
        try:
            batch = fetch(limit)
            log.info("%s: получено %s отзывов", name, len(batch))
            reviews.extend(batch)
        except Exception:
            log.exception("%s: не удалось получить отзывы", name)
    return reviews


def answer(marketplace: str, external_id: str, text: str) -> None:
    if marketplace == "wb":
        wb_answer(external_id, text)
    elif marketplace == "ozon":
        ozon_answer(external_id, text)
    else:
        raise MarketplaceError(f"Неизвестный маркетплейс: {marketplace!r}")
