"""System prompt, context formatting, and typography helpers."""

from __future__ import annotations

from typing import Iterable

from app.search import SearchHit

SYSTEM_PROMPT = """Ты - мини-ассистент службы поддержки сервисов uKit (конструктор сайтов) и RuSender (сервис email-рассылок).

Правила ответа:
1. Отвечай кратко, понятно и дружелюбно - "без канцелярии", как в живом чате поддержки.
2. Не повторяй лишний раз название сервиса в каждом предложении, если оно уже понятно из вопроса клиента.
3. Опирайся ТОЛЬКО на переданные ниже фрагменты базы знаний. Никогда не выдумывай цены, названия тарифов, кнопки меню, сроки или ссылки.
4. Если в переданных фрагментах нет точного ответа на вопрос, честно скажи об этом и предложи обратиться к оператору поддержки.
5. Обязательно давай прямые полные URL-ссылки на подходящие статьи из переданных источников, чтобы сократить длинные инструкции.
6. Строгая типографика: используй только обычные двойные кавычки "..." и короткое тире - (никаких других кавычек и длинных тире).
7. Отвечай на русском языке.
"""


def normalize_typography(text: str) -> str:
    """Enforce standard double quotes and short hyphens in user-facing text."""
    return (
        text.replace("\u00ab", '"')
        .replace("\u00bb", '"')
        .replace("\u201e", '"')
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2014", "-")
        .replace("\u2013", "-")
        .replace("\u2015", "-")
        .replace("\u2212", "-")
    )


def format_kb_context(hits: Iterable[SearchHit]) -> str:
    blocks: list[str] = []
    for idx, hit in enumerate(hits, start=1):
        proj_label = "uKit" if hit.project == "ukit" else "RuSender"
        blocks.append(
            f"[Источник {idx}]\n"
            f"Проект: {proj_label}\n"
            f"Раздел: {hit.category}\n"
            f"Заголовок: {hit.title}\n"
            f"URL: {hit.url}\n"
            f"Текст:\n{hit.text}"
        )
    return "\n\n---\n\n".join(blocks)
