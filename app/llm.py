"""Free cloud LLM clients (OpenRouter, Groq, Gemini, OpenAI-compatible) + extractive KB fallback."""

from __future__ import annotations

import os
import re
from typing import Any

import httpx

from app.prompts import SYSTEM_PROMPT, format_kb_context, normalize_typography
from app.search import SearchHit, tokenize

DEFAULT_MODELS: dict[str, str] = {
    "openrouter": "openrouter/free",
    "groq": "llama-3.3-70b-versatile",
    "gemini": "gemini-2.5-flash",
    "openai_compatible": "gpt-4o-mini",
}

OPENROUTER_FALLBACK_MODELS: list[str] = [
    "openrouter/free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "google/gemma-3-27b-it:free",
    "qwen/qwen-2.5-72b-instruct:free",
]


def resolve_llm_config(override: dict[str, Any] | None = None) -> dict[str, str]:
    override = override or {}
    provider = (override.get("provider") or "").strip().lower()
    if not provider or provider == "server_default":
        provider = os.getenv("LLM_PROVIDER", "openrouter").strip().lower()

    api_key = (override.get("api_key") or "").strip() or os.getenv("LLM_API_KEY", "").strip()
    model = (override.get("model") or "").strip() or os.getenv("LLM_MODEL", "").strip()
    base_url = (override.get("base_url") or "").strip() or os.getenv("LLM_BASE_URL", "").strip()

    if not model and provider in DEFAULT_MODELS:
        model = DEFAULT_MODELS[provider]

    return {
        "provider": provider or "none",
        "api_key": api_key,
        "model": model,
        "base_url": base_url,
    }


def build_not_found_answer() -> str:
    return normalize_typography(
        "По этому вопросу в базах знаний uKit и RuSender не нашлось точной информации.\n\n"
        "Пожалуйста, уточните, к какому сервису относится вопрос (конструктор сайтов uKit или сервис рассылок RuSender) "
        "и опишите задачу подробнее - либо передайте вопрос оператору поддержки."
    )


def _extract_best_lines(query: str, text: str, max_chars: int = 460) -> str:
    q_tokens = set(tokenize(query))
    # Add stemmed pricing/action hints so extractive fallback picks lines with actual numbers/steps
    q_low = query.lower().replace("ё", "е")
    if any(w in q_low for w in ("скольк", "стоит", "стоимост", "цена", "тариф", "руб")):
        q_tokens.update({"тариф", "цен", "стоимост", "рубл", "месяц", "пробн"})

    raw_lines = [line.strip() for line in text.splitlines() if line.strip() and line.strip() != "..."]
    if not raw_lines:
        return ""

    # Break very long paragraphs into sentences while keeping short tariff/step descriptions intact
    units: list[str] = []
    for line in raw_lines:
        if len(line) > 340:
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if s.strip()]
            units.extend(sents)
        else:
            units.append(line)

    scored: list[tuple[float, int, str]] = []
    for idx, unit in enumerate(units[:30]):
        u_tokens = set(tokenize(unit))
        overlap = len(q_tokens & u_tokens)
        pos_bonus = 0.35 if idx < 2 else 0.0
        digit_bonus = 0.85 if re.search(r"\d+\s*(₽|руб|дн|час|%)", unit) else 0.0
        # Penalize stubby header/label lines that carry no answer on their own
        stub_penalty = -0.8 if (len(unit) < 40 and not digit_bonus) or unit.endswith(":") else 0.0
        score = overlap * 2.2 + pos_bonus + digit_bonus + stub_penalty
        scored.append((score, idx, unit))

    # Pick highest scoring lines while keeping original reading order
    top_indices = {idx for _, idx, _ in sorted(scored, key=lambda x: (-x[0], x[1]))[:4]}
    selected: list[str] = []
    total = 0
    for idx, unit in enumerate(units):
        if idx in top_indices:
            if total + len(unit) > max_chars and selected and total >= 120:
                break
            selected.append(unit)
            total += len(unit) + 1

    if not selected:
        selected = [units[0][:max_chars]]

    return "\n".join(selected)


def build_extractive_answer(query: str, hits: list[SearchHit]) -> str:
    if not hits:
        return build_not_found_answer()

    top_hits = hits[:3]
    parts: list[str] = ["Вот что есть по вашему вопросу в базе знаний:"]

    for idx, hit in enumerate(top_hits, start=1):
        proj_name = "uKit" if hit.project == "ukit" else "RuSender"
        excerpt = _extract_best_lines(query, hit.text, max_chars=480 if idx == 1 else 380)
        parts.append(
            f'{idx}. "{hit.title}" ({proj_name})\n'
            f"{excerpt}\n"
            f"Подробнее: {hit.url}"
        )

    return normalize_typography("\n\n".join(parts))


def _format_http_error(provider: str, status_code: int, body: str) -> str:
    if status_code == 401:
        return f"Неверный API-ключ для {provider} (HTTP 401)"
    if status_code == 403:
        return f"Провайдер {provider} отклонил запрос (HTTP 403 - возможно, нужен VPN для этого IP)"
    if status_code == 429:
        return f"Превышен лимит бесплатных запросов у {provider} (HTTP 429)"
    snippet = re.sub(r"\s+", " ", body)[:140]
    return f"Ошибка {provider} (HTTP {status_code}): {snippet}"


def _http_timeout() -> float:
    return 12.0 if os.getenv("VERCEL") else 25.0


async def _call_openai_chat(
    endpoint: str,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    extra_headers: dict[str, str] | None = None,
) -> str:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        headers.update(extra_headers)

    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.25,
        "max_tokens": 700,
    }
    async with httpx.AsyncClient(timeout=_http_timeout()) as client:
        resp = await client.post(endpoint, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise httpx.HTTPStatusError(
                _format_http_error(endpoint, resp.status_code, resp.text),
                request=resp.request,
                response=resp,
            )
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        return content.strip()


async def _call_gemini_chat(
    api_key: str,
    model: str,
    system_prompt: str,
    history: list[dict[str, str]],
    user_message: str,
) -> str:
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    contents: list[dict[str, Any]] = []
    for item in history[-4:]:
        role = "model" if item.get("role") == "assistant" else "user"
        txt = (item.get("content") or "").strip()
        if txt:
            contents.append({"role": role, "parts": [{"text": txt}]})
    contents.append({"role": "user", "parts": [{"text": user_message}]})

    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.25, "maxOutputTokens": 700},
    }
    async with httpx.AsyncClient(timeout=_http_timeout()) as client:
        resp = await client.post(endpoint, json=payload)
        if resp.status_code >= 400:
            raise httpx.HTTPStatusError(
                _format_http_error("Gemini", resp.status_code, resp.text),
                request=resp.request,
                response=resp,
            )
        data = resp.json()
        candidates = data.get("candidates") or []
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "".join(p.get("text", "") for p in parts).strip()


async def _invoke_provider(
    cfg: dict[str, str],
    system_prompt: str,
    history: list[dict[str, str]],
    user_message: str,
) -> tuple[str, str]:
    provider = cfg["provider"]
    api_key = cfg["api_key"]
    model = cfg["model"]
    base_url = cfg["base_url"]

    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for item in history[-4:]:
        role = "assistant" if item.get("role") == "assistant" else "user"
        txt = (item.get("content") or "").strip()
        if txt:
            messages.append({"role": role, "content": txt})
    messages.append({"role": "user", "content": user_message})

    if provider == "openrouter":
        headers = {"HTTP-Referer": "https://ukit.com", "X-Title": "uKit RuSender Support Assistant"}
        if model and model != "openrouter/free":
            models_to_try = [model]
        elif os.getenv("VERCEL"):
            models_to_try = OPENROUTER_FALLBACK_MODELS[:2]
        else:
            models_to_try = OPENROUTER_FALLBACK_MODELS
        last_exc: Exception | None = None
        for m in models_to_try:
            try:
                text = await _call_openai_chat(
                    "https://openrouter.ai/api/v1/chat/completions",
                    api_key,
                    m,
                    messages,
                    extra_headers=headers,
                )
                return text, m
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if exc.response.status_code in (401, 403):
                    raise
            except Exception as exc:
                last_exc = exc
        if last_exc:
            raise last_exc

    if provider == "groq":
        text = await _call_openai_chat(
            "https://api.groq.com/openai/v1/chat/completions",
            api_key,
            model or DEFAULT_MODELS["groq"],
            messages,
        )
        return text, model or DEFAULT_MODELS["groq"]

    if provider == "gemini":
        m = model or DEFAULT_MODELS["gemini"]
        text = await _call_gemini_chat(api_key, m, system_prompt, history, user_message)
        return text, m

    if provider == "openai_compatible":
        if not base_url:
            raise ValueError("Не указан Base URL для OpenAI-совместимого провайдера")
        endpoint = base_url.rstrip("/")
        if not endpoint.endswith("/chat/completions"):
            endpoint = f"{endpoint}/chat/completions"
        m = model or DEFAULT_MODELS["openai_compatible"]
        text = await _call_openai_chat(endpoint, api_key, m, messages)
        return text, m

    raise ValueError(f"Неизвестный провайдер: {provider}")


async def generate_support_answer(
    query: str,
    hits: list[SearchHit],
    is_relevant: bool,
    history: list[dict[str, str]] | None = None,
    llm_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not is_relevant or not hits:
        return {
            "answer": build_not_found_answer(),
            "mode": "not_found",
            "model_used": None,
            "notice": None,
        }

    cfg = resolve_llm_config(llm_override)
    provider = cfg["provider"]
    needs_key = provider in ("openrouter", "groq", "gemini")

    if provider == "none" or (needs_key and not cfg["api_key"]):
        return {
            "answer": build_extractive_answer(query, hits),
            "mode": "kb_only",
            "model_used": None,
            "notice": None,
        }

    context_block = format_kb_context(hits)
    user_prompt = (
        f"Вопрос клиента: {query}\n\n"
        f"Фрагменты базы знаний:\n{context_block}\n\n"
        "Сформируй короткий, понятный и полезный ответ для клиента строго по этим материалам."
    )

    try:
        raw_answer, used_model = await _invoke_provider(
            cfg,
            SYSTEM_PROMPT,
            history or [],
            user_prompt,
        )
        return {
            "answer": normalize_typography(raw_answer),
            "mode": "llm",
            "model_used": f"{provider}:{used_model}",
            "notice": None,
        }
    except httpx.HTTPStatusError as exc:
        err_msg = _format_http_error(provider, exc.response.status_code, exc.response.text)
    except Exception as exc:
        err_msg = f"Не удалось связаться с {provider}: {exc}"

    return {
        "answer": build_extractive_answer(query, hits),
        "mode": "kb_only",
        "model_used": None,
        "notice": normalize_typography(f"{err_msg} - показан ответ по локальному поиску БЗ."),
    }


async def test_llm_connection(llm_override: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = resolve_llm_config(llm_override)
    provider = cfg["provider"]

    if provider == "none":
        return {
            "ok": True,
            "provider": "none",
            "model": "",
            "message": "Выбран режим только локального поиска по базе знаний (API-ключ не требуется).",
        }

    if provider in ("openrouter", "groq", "gemini") and not cfg["api_key"]:
        return {
            "ok": False,
            "provider": provider,
            "model": cfg["model"],
            "message": "Укажите API-ключ или выберите режим локального поиска по БЗ.",
        }

    try:
        reply, used_model = await _invoke_provider(
            cfg,
            'Ответь одним словом: "ОК".',
            [],
            "Проверка подключения.",
        )
        return {
            "ok": True,
            "provider": provider,
            "model": used_model,
            "message": normalize_typography(f'Подключение работает! Модель {used_model} ответила: "{reply[:40]}"'),
        }
    except httpx.HTTPStatusError as exc:
        msg = _format_http_error(provider, exc.response.status_code, exc.response.text)
    except Exception as exc:
        msg = f"Ошибка подключения к {provider}: {exc}"

    return {
        "ok": False,
        "provider": provider,
        "model": cfg["model"],
        "message": normalize_typography(msg),
    }
