"""Единая точка входа к нейросети.

Меняешь LLM_PROVIDER в .env — меняется движок, остальной код не трогаем.
Поддержаны: gigachat (Сбер), yandex (Яндекс Облако), openai (любой
OpenAI-совместимый endpoint — OpenRouter, прокси, локальная модель).

Нарочно на голом httpx без SDK: когда что-то ломается, видно живой
HTTP-запрос и живой ответ, а не десять слоёв чужой библиотеки.
"""

from __future__ import annotations

import os
import time
import uuid

import httpx

PROVIDER = os.getenv("LLM_PROVIDER", "gigachat").lower()
TIMEOUT = httpx.Timeout(60.0, connect=10.0)


class LLMError(RuntimeError):
    """Провайдер не ответил или ответил ошибкой. Текст ошибки — как есть, без прикрас."""


# --------------------------------------------------------------------------
# GigaChat (Сбер)
# --------------------------------------------------------------------------

_giga_token: str | None = None
_giga_token_expires: float = 0.0


def _giga_verify() -> bool:
    # У Сбера сертификат от НУЦ Минцифры. Если корневой сертификат в систему
    # не поставлен — ставим GIGACHAT_VERIFY_SSL=false. Это снижает защиту
    # соединения, поэтому на боевом сервере лучше поставить сертификат:
    # https://developers.sber.ru/docs/ru/gigachat/certificates
    return os.getenv("GIGACHAT_VERIFY_SSL", "true").lower() != "false"


def _giga_access_token() -> str:
    """Токен живёт 30 минут. Держим в памяти и обновляем за минуту до конца."""
    global _giga_token, _giga_token_expires
    if _giga_token and time.time() < _giga_token_expires - 60:
        return _giga_token

    auth_key = os.environ["GIGACHAT_AUTH_KEY"]  # base64(client_id:client_secret) из личного кабинета
    resp = httpx.post(
        "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
        headers={
            "Authorization": f"Basic {auth_key}",
            "RqUID": str(uuid.uuid4()),
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={"scope": os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")},
        timeout=TIMEOUT,
        verify=_giga_verify(),
    )
    if resp.status_code != 200:
        raise LLMError(f"GigaChat auth {resp.status_code}: {resp.text}")

    payload = resp.json()
    _giga_token = payload["access_token"]
    _giga_token_expires = payload["expires_at"] / 1000  # приходит в миллисекундах
    return _giga_token


def _giga_post(path: str, body: dict) -> dict:
    resp = httpx.post(
        f"https://gigachat.devices.sberbank.ru/api/v1{path}",
        headers={"Authorization": f"Bearer {_giga_access_token()}"},
        json=body,
        timeout=TIMEOUT,
        verify=_giga_verify(),
    )
    if resp.status_code != 200:
        raise LLMError(f"GigaChat {path} {resp.status_code}: {resp.text}")
    return resp.json()


# --------------------------------------------------------------------------
# YandexGPT
# --------------------------------------------------------------------------


def _yandex_post(url: str, body: dict) -> dict:
    resp = httpx.post(
        url,
        headers={
            "Authorization": f"Api-Key {os.environ['YANDEX_API_KEY']}",
            "x-folder-id": os.environ["YANDEX_FOLDER_ID"],
        },
        json=body,
        timeout=TIMEOUT,
    )
    if resp.status_code != 200:
        raise LLMError(f"YandexGPT {resp.status_code}: {resp.text}")
    return resp.json()


# --------------------------------------------------------------------------
# OpenAI-совместимый endpoint
# --------------------------------------------------------------------------


def _openai_post(path: str, body: dict) -> dict:
    base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    resp = httpx.post(
        f"{base}{path}",
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
        json=body,
        timeout=TIMEOUT,
    )
    if resp.status_code != 200:
        raise LLMError(f"OpenAI-совместимый {path} {resp.status_code}: {resp.text}")
    return resp.json()


# --------------------------------------------------------------------------
# Публичный интерфейс — только эти две функции использует остальной код
# --------------------------------------------------------------------------


def chat(messages: list[dict], temperature: float = 0.3, max_tokens: int = 800) -> str:
    """messages — список {"role": "system"|"user"|"assistant", "content": "..."}"""
    if PROVIDER == "gigachat":
        data = _giga_post(
            "/chat/completions",
            {
                "model": os.getenv("GIGACHAT_MODEL", "GigaChat"),
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            },
        )
        return data["choices"][0]["message"]["content"].strip()

    if PROVIDER == "yandex":
        folder = os.environ["YANDEX_FOLDER_ID"]
        model = os.getenv("YANDEX_MODEL", "yandexgpt-lite")
        data = _yandex_post(
            "https://llm.api.cloud.yandex.net/foundationModels/v1/completion",
            {
                "modelUri": f"gpt://{folder}/{model}/latest",
                "completionOptions": {
                    "temperature": temperature,
                    "maxTokens": str(max_tokens),
                },
                # У Яндекса роль системного промпта называется "system", остальное совпадает
                "messages": [{"role": m["role"], "text": m["content"]} for m in messages],
            },
        )
        return data["result"]["alternatives"][0]["message"]["text"].strip()

    if PROVIDER == "openai":
        data = _openai_post(
            "/chat/completions",
            {
                "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            },
        )
        return data["choices"][0]["message"]["content"].strip()

    raise LLMError(f"Неизвестный LLM_PROVIDER: {PROVIDER!r}. Ожидается gigachat, yandex или openai.")


def embed(texts: list[str], kind: str = "doc") -> list[list[float]]:
    """Векторы для поиска. kind='doc' — для кусков базы, kind='query' — для вопроса.

    Это различие важно только для Яндекса: у него две разные модели эмбеддингов,
    и если перепутать — поиск заметно деградирует.
    """
    if not texts:
        return []

    if PROVIDER == "gigachat":
        data = _giga_post("/embeddings", {"model": "Embeddings", "input": texts})
        return [item["embedding"] for item in data["data"]]

    if PROVIDER == "yandex":
        folder = os.environ["YANDEX_FOLDER_ID"]
        model = "text-search-doc" if kind == "doc" else "text-search-query"
        vectors = []
        for text in texts:  # у Яндекса эндпоинт принимает ровно один текст за раз
            data = _yandex_post(
                "https://llm.api.cloud.yandex.net/foundationModels/v1/textEmbedding",
                {"modelUri": f"emb://{folder}/{model}/latest", "text": text},
            )
            vectors.append([float(x) for x in data["embedding"]])
        return vectors

    if PROVIDER == "openai":
        data = _openai_post(
            "/embeddings",
            {"model": os.getenv("OPENAI_EMBED_MODEL", "text-embedding-3-small"), "input": texts},
        )
        return [item["embedding"] for item in sorted(data["data"], key=lambda d: d["index"])]

    raise LLMError(f"Неизвестный LLM_PROVIDER: {PROVIDER!r}")


def healthcheck() -> str:
    """Дёргается при старте бота: если ключи кривые, узнаём сразу, а не от клиента."""
    reply = chat([{"role": "user", "content": "Ответь одним словом: работает"}], max_tokens=20)
    return reply
