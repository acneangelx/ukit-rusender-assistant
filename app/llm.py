"""Free cloud LLM clients (Gemini auto-discovery, OpenRouter, Groq, OpenAI-compatible) + silent KB fallback."""

from __future__ import annotations

import logging
import os
import re
from typing import Any

import httpx

from app.prompts import SYSTEM_PROMPT, format_kb_context, normalize_typography
from app.search import SearchHit, tokenize

logger = logging.getLogger(__name__)

_CACHED_GEMINI_MODEL: str | None = None
_CACHED_GROQ_MODEL: str | None = None

DEFAULT_MODELS: dict[str, str] = {
    "openrouter": "openrouter/free",
    "groq": "llama-3.3-70b-versatile",
    "gemini": "gemini-flash-latest",
    "openai_compatible": "gpt-4o-mini",
}

OPENROUTER_FALLBACK_MODELS: list[str] = [
    "openrouter/free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "google/gemma-3-27b-it:free",
    "qwen/qwen-2.5-72b-instruct:free",
]

GEMINI_PREFERRED_CANDIDATES: list[str] = [
    "gemini-flash-latest",
    "gemini-2.5-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.0-flash",
    "gemini-2.0-flash",
]

GEMINI_EXCLUDED_SUBSTRINGS = (
    "embedding",
    "imagen",
    "veo",
    "tts",
    "audio",
    "robotics",
    "computer-use",
    "vision",
    "aqa",
    "exp-image",
)

GROQ_PREFERRED_CANDIDATES: list[str] = [
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-120b",
    "qwen/qwen3-32b",
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",
]

GROQ_EXCLUDED_SUBSTRINGS = (
    "whisper",
    "guard",
    "tts",
    "playai",
    "orpheus",
    "safeguard",
    "compound",
)


def resolve_llm_config() -> dict[str, str]:
    provider = os.getenv("LLM_PROVIDER", "").strip().lower()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    model = os.getenv("LLM_MODEL", "").strip()
    base_url = os.getenv("LLM_BASE_URL", "").strip()

    if not api_key:
        for env_name, inferred_prov in (
            ("GROQ_API_KEY", "groq"),
            ("OPENROUTER_API_KEY", "openrouter"),
            ("GEMINI_API_KEY", "gemini"),
            ("GOOGLE_API_KEY", "gemini"),
        ):
            val = os.getenv(env_name, "").strip()
            if val:
                api_key = val
                if not provider:
                    provider = inferred_prov
                break

    if not provider and api_key:
        if api_key.startswith("gsk_"):
            provider = "groq"
        elif api_key.startswith("sk-or-"):
            provider = "openrouter"
        elif api_key.startswith("AIza"):
            provider = "gemini"

    if not provider:
        provider = "openrouter"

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
    q_low = query.lower().replace("ё", "е")
    if any(w in q_low for w in ("скольк", "стоит", "стоимост", "цена", "тариф", "руб")):
        q_tokens.update({"тариф", "цен", "стоимост", "рубл", "месяц", "пробн"})

    raw_lines = [line.strip() for line in text.splitlines() if line.strip() and line.strip() != "..."]
    if not raw_lines:
        return ""

    units: list[str] = []
    for line in raw_lines:
        if len(line) > 340:
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if s.strip()]
            units.extend(sents)
        else:
            units.append(line)

    # Filter stubby 1-2 word standalone label lines without digits
    filtered_units = [u for u in units if not (len(u) < 18 and not re.search(r"\d", u))]
    if filtered_units:
        units = filtered_units

    scored: list[tuple[float, int, str]] = []
    for idx, unit in enumerate(units[:30]):
        u_tokens = set(tokenize(unit))
        overlap = len(q_tokens & u_tokens)
        pos_bonus = 0.35 if idx < 2 else 0.0
        digit_bonus = 0.85 if re.search(r"\d+\s*(₽|руб|дн|час|%)", unit) else 0.0
        stub_penalty = -0.8 if (len(unit) < 40 and not digit_bonus) or unit.endswith(":") else 0.0
        score = overlap * 2.2 + pos_bonus + digit_bonus + stub_penalty
        scored.append((score, idx, unit))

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
    parts: list[str] = ["Вот что нашлось по вашему вопросу в базе знаний:"]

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
    snippet = re.sub(r"\s+", " ", body)[:140]
    return f"{provider} HTTP {status_code}: {snippet}"


def _http_timeout() -> float:
    return 10.0 if os.getenv("VERCEL") else 25.0


def _gemini_model_sort_key(model_id: str) -> tuple[int, tuple[int, ...], int, str]:
    low = model_id.lower()
    is_flash = 0 if "flash" in low else 1
    is_lite_or_base = 0 if ("flash-lite" in low or low.endswith("-flash") or "flash-latest" in low) else 1
    ver_match = re.search(r"gemini-(\d+)(?:\.(\d+))?", low)
    if ver_match:
        major = int(ver_match.group(1))
        minor = int(ver_match.group(2) or 0)
    else:
        major, minor = 0, 0
    is_preview = 1 if any(tag in low for tag in ("preview", "exp", "latest")) else 0
    return (is_flash, (-major, -minor), is_lite_or_base + is_preview, low)


async def _discover_gemini_models(api_key: str) -> list[str]:
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(endpoint)
            if resp.status_code >= 400:
                return []
            models = resp.json().get("models") or []
    except Exception:
        return []

    candidates: list[str] = []
    for item in models:
        name = item.get("name") or ""
        methods = item.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        if not name.startswith("models/gemini"):
            continue
        low = name.lower()
        if any(bad in low for bad in GEMINI_EXCLUDED_SUBSTRINGS):
            continue
        candidates.append(name[len("models/"):])

    candidates.sort(key=_gemini_model_sort_key)
    return candidates[:5]


def _groq_model_sort_key(model_id: str) -> tuple[int, int, str]:
    low = model_id.lower()
    if model_id in GROQ_PREFERRED_CANDIDATES:
        return (0, GROQ_PREFERRED_CANDIDATES.index(model_id), low)
    is_family = 0 if any(fam in low for fam in ("llama", "qwen", "gpt-oss")) else 1
    size_match = re.search(r"(\d+)b", low)
    size_b = int(size_match.group(1)) if size_match else 0
    return (1 + is_family, -size_b, low)


async def _discover_groq_models(api_key: str) -> list[str]:
    endpoint = "https://api.groq.com/openai/v1/models"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(endpoint, headers={"Authorization": f"Bearer {api_key}"})
            if resp.status_code >= 400:
                return []
            models = resp.json().get("data") or []
    except Exception:
        return []

    candidates: list[str] = []
    for item in models:
        if item.get("active") is False:
            continue
        mid = (item.get("id") or "").strip()
        if not mid:
            continue
        low = mid.lower()
        if any(bad in low for bad in GROQ_EXCLUDED_SUBSTRINGS):
            continue
        candidates.append(mid)

    candidates.sort(key=_groq_model_sort_key)
    return candidates[:5]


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


async def _invoke_with_discovery(
    provider_label: str,
    initial_queue: list[str],
    discovered_already: bool,
    fallback_candidates: list[str],
    discover_fn: Any,
    call_fn: Any,
    on_success: Any,
    on_reset_cache: Any,
) -> tuple[str, str]:
    queue = list(initial_queue)
    tried: set[str] = set()
    attempts = 0
    last_exc: Exception | None = None

    while queue and attempts < 3:
        candidate = queue.pop(0)
        if candidate in tried:
            continue
        tried.add(candidate)
        attempts += 1

        try:
            text = await call_fn(candidate)
            on_success(candidate)
            return text, candidate
        except httpx.HTTPStatusError as exc:
            last_exc = exc
            code = exc.response.status_code
            if code in (401, 403):
                raise
            if code in (400, 404, 429) and not discovered_already and attempts < 3:
                discovered_already = True
                on_reset_cache()
                discovered = await discover_fn()
                for m in discovered or fallback_candidates:
                    if m not in tried and m not in queue:
                        queue.append(m)
        except Exception as exc:
            last_exc = exc

    if last_exc:
        raise last_exc
    raise RuntimeError(f"No active {provider_label} models available")


async def _invoke_gemini(
    api_key: str,
    env_model: str,
    system_prompt: str,
    history: list[dict[str, str]],
    user_message: str,
) -> tuple[str, str]:
    global _CACHED_GEMINI_MODEL

    discovered_already = False
    queue: list[str] = []

    pinned_env = env_model.strip()
    if pinned_env and pinned_env not in ("gemini-2.5-flash", "gemini-flash-latest"):
        queue.append(pinned_env)
    elif _CACHED_GEMINI_MODEL:
        queue.append(_CACHED_GEMINI_MODEL)
    else:
        discovered_already = True
        discovered = await _discover_gemini_models(api_key)
        queue.extend(discovered or GEMINI_PREFERRED_CANDIDATES)

    def set_cache(m: str) -> None:
        global _CACHED_GEMINI_MODEL
        _CACHED_GEMINI_MODEL = m

    def reset_cache() -> None:
        global _CACHED_GEMINI_MODEL
        _CACHED_GEMINI_MODEL = None

    return await _invoke_with_discovery(
        provider_label="Gemini",
        initial_queue=queue,
        discovered_already=discovered_already,
        fallback_candidates=GEMINI_PREFERRED_CANDIDATES,
        discover_fn=lambda: _discover_gemini_models(api_key),
        call_fn=lambda m: _call_gemini_chat(api_key, m, system_prompt, history, user_message),
        on_success=set_cache,
        on_reset_cache=reset_cache,
    )


async def _invoke_groq(
    api_key: str,
    env_model: str,
    messages: list[dict[str, str]],
) -> tuple[str, str]:
    global _CACHED_GROQ_MODEL

    queue: list[str] = []
    pinned_env = env_model.strip()
    if pinned_env:
        queue.append(pinned_env)
    elif _CACHED_GROQ_MODEL:
        queue.append(_CACHED_GROQ_MODEL)
    else:
        queue.extend(GROQ_PREFERRED_CANDIDATES[:2])

    def set_cache(m: str) -> None:
        global _CACHED_GROQ_MODEL
        _CACHED_GROQ_MODEL = m

    def reset_cache() -> None:
        global _CACHED_GROQ_MODEL
        _CACHED_GROQ_MODEL = None

    return await _invoke_with_discovery(
        provider_label="Groq",
        initial_queue=queue,
        discovered_already=False,
        fallback_candidates=GROQ_PREFERRED_CANDIDATES,
        discover_fn=lambda: _discover_groq_models(api_key),
        call_fn=lambda m: _call_openai_chat("https://api.groq.com/openai/v1/chat/completions", api_key, m, messages),
        on_success=set_cache,
        on_reset_cache=reset_cache,
    )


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

    if provider == "gemini":
        raw_env_model = os.getenv("LLM_MODEL", "").strip()
        return await _invoke_gemini(api_key, raw_env_model, system_prompt, history, user_message)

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
        raw_env_model = os.getenv("LLM_MODEL", "").strip()
        return await _invoke_groq(api_key, raw_env_model, messages)

    if provider == "openai_compatible":
        if not base_url:
            raise ValueError("LLM_BASE_URL is not configured")
        endpoint = base_url.rstrip("/")
        if not endpoint.endswith("/chat/completions"):
            endpoint = f"{endpoint}/chat/completions"
        m = model or DEFAULT_MODELS["openai_compatible"]
        text = await _call_openai_chat(endpoint, api_key, m, messages)
        return text, m

    raise ValueError(f"Unsupported provider: {provider}")


async def generate_support_answer(
    query: str,
    hits: list[SearchHit],
    is_relevant: bool,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    if not is_relevant or not hits:
        return {
            "answer": build_not_found_answer(),
            "mode": "not_found",
            "model_used": None,
        }

    cfg = resolve_llm_config()
    provider = cfg["provider"]
    needs_key = provider in ("openrouter", "groq", "gemini")

    if provider == "none" or (needs_key and not cfg["api_key"]):
        return {
            "answer": build_extractive_answer(query, hits),
            "mode": "kb_only",
            "model_used": None,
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
        }
    except httpx.HTTPStatusError as exc:
        err_msg = _format_http_error(provider, exc.response.status_code, exc.response.text)
    except Exception as exc:
        err_msg = str(exc)

    logger.warning("LLM fallback triggered (%s): %s", provider, err_msg)
    return {
        "answer": build_extractive_answer(query, hits),
        "mode": "kb_only",
        "model_used": None,
    }
