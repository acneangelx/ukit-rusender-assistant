"""FastAPI application for the uKit & RuSender support mini-assistant."""

from __future__ import annotations

import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.llm import generate_support_answer, resolve_llm_config, test_llm_connection
from app.prompts import normalize_typography
from app.search import KnowledgeBaseIndex

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_FILE = BASE_DIR / "data" / "kb_articles.json"
STATIC_DIR = BASE_DIR / "static"
INDEX_HTML = BASE_DIR / "app" / "templates" / "index.html"

load_dotenv(BASE_DIR / ".env")

kb_index: KnowledgeBaseIndex | None = None


def get_kb() -> KnowledgeBaseIndex:
    global kb_index
    if kb_index is None:
        kb_index = KnowledgeBaseIndex(DATA_FILE)
    return kb_index


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_kb()
    yield


app = FastAPI(
    title="uKit & RuSender Support Mini-Assistant",
    version="1.0.0",
    lifespan=lifespan,
    redirect_slashes=False,
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

EXAMPLE_QUESTIONS: list[dict[str, str]] = [
    {
        "project": "ukit",
        "label": "uKit: стоимость магазина",
        "question": "Сколько стоит создать интернет-магазин на uKit?",
    },
    {
        "project": "ukit",
        "label": "uKit: домен и SSL",
        "question": "Можно ли прикрепить свой домен к сайту и нужно ли покупать SSL?",
    },
    {
        "project": "ukit",
        "label": "uKit: 404 и favicon",
        "question": "Как сменить страницу 404 и favicon на свои собственные?",
    },
    {
        "project": "rusender",
        "label": "RuSender: первая рассылка",
        "question": "Что нужно учесть при запуске первой рассылки с нового домена?",
    },
    {
        "project": "rusender",
        "label": "RuSender: проверка и чистка базы",
        "question": "Можно ли у вас проверить базу контактов перед отправкой и почистить список?",
    },
    {
        "project": "rusender",
        "label": "RuSender: DNS-запись > 225 символов",
        "question": "Что делать, если регистратор домена не пропускает DKIM-запись длиннее 225 символов?",
    },
]


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class LLMOverride(BaseModel):
    provider: str | None = None
    api_key: str | None = None
    model: str | None = None
    base_url: str | None = None


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    project: Literal["all", "ukit", "rusender"] = "all"
    history: list[HistoryMessage] = Field(default_factory=list)
    llm_override: LLMOverride | None = None


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    project: Literal["all", "ukit", "rusender"] = "all"
    top_k: int = Field(default=5, ge=1, le=10)


class TestLLMRequest(BaseModel):
    llm_override: LLMOverride | None = None


def to_plain_support_text(text: str) -> str:
    cleaned = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", text)
    cleaned = re.sub(r"\*\*(.*?)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    return normalize_typography(cleaned).strip()


@app.get("/")
async def serve_index() -> FileResponse:
    index_path = INDEX_HTML if INDEX_HTML.exists() else STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="UI index.html not found")
    return FileResponse(index_path)


@app.get("/api/status")
async def api_status() -> dict[str, Any]:
    kb = get_kb()
    cfg = resolve_llm_config()
    provider = cfg["provider"]
    server_llm_configured = provider != "none" and (
        bool(cfg["api_key"]) or provider == "openai_compatible"
    )
    return {
        "ukit_count": kb.stats.get("ukit", 0),
        "rusender_count": kb.stats.get("rusender", 0),
        "total_articles": kb.stats.get("total", len(kb.articles)),
        "total_chunks": len(kb.chunks),
        "updated_at": kb.generated_at,
        "server_llm_configured": server_llm_configured,
        "provider": provider,
        "model": cfg["model"] if server_llm_configured else "",
    }


@app.get("/api/examples")
async def api_examples() -> dict[str, Any]:
    return {"examples": EXAMPLE_QUESTIONS}


@app.post("/api/search")
async def api_search(req: SearchRequest) -> dict[str, Any]:
    kb = get_kb()
    result = kb.search(req.query.strip(), project_filter=req.project, top_k=req.top_k)
    return {
        "detected_project": result["detected_project"],
        "is_relevant": result["is_relevant"],
        "top_score": result["top_score"],
        "hits": [
            {
                "article_id": h.article_id,
                "project": h.project,
                "category": h.category,
                "title": normalize_typography(h.title),
                "url": h.url,
                "snippet": normalize_typography(h.snippet),
                "score": h.score,
            }
            for h in result["hits"]
        ],
    }


@app.post("/api/chat")
async def api_chat(req: ChatRequest) -> dict[str, Any]:
    kb = get_kb()
    query = req.message.strip()
    retrieval = kb.search(query, project_filter=req.project, top_k=5)
    hits = retrieval["hits"] if retrieval["is_relevant"] else []

    override_dict = req.llm_override.model_dump() if req.llm_override else None
    history_list = [h.model_dump() for h in req.history]

    gen = await generate_support_answer(
        query=query,
        hits=hits,
        is_relevant=retrieval["is_relevant"],
        history=history_list,
        llm_override=override_dict,
    )

    sources = [
        {
            "title": normalize_typography(h.title),
            "url": h.url,
            "project": h.project,
            "category": normalize_typography(h.category),
            "snippet": normalize_typography(h.snippet),
            "score": h.score,
        }
        for h in hits[:4]
    ]

    answer = normalize_typography(gen["answer"])
    return {
        "answer": answer,
        "plain_answer": to_plain_support_text(answer),
        "sources": sources,
        "detected_project": retrieval["detected_project"],
        "mode": gen["mode"],
        "model_used": gen["model_used"],
        "notice": gen["notice"],
    }


@app.post("/api/test-llm")
async def api_test_llm(req: TestLLMRequest) -> dict[str, Any]:
    override_dict = req.llm_override.model_dump() if req.llm_override else None
    return await test_llm_connection(override_dict)


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, reload=False)
