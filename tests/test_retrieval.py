"""Automated retrieval, FastAPI endpoint, and typography checks."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.llm import resolve_llm_config  # noqa: E402
from app.main import app  # noqa: E402
from app.search import KnowledgeBaseIndex  # noqa: E402

FORBIDDEN_CHARS = ("\u00ab", "\u00bb", "\u2014", "\u2013", "\u2015", "\u2212")


def assert_clean_typography(text: str, label: str) -> None:
    for ch in FORBIDDEN_CHARS:
        assert ch not in text, f"Forbidden character {repr(ch)} found in {label}"


def test_kb_integrity() -> None:
    kb_path = ROOT_DIR / "data" / "kb_articles.json"
    assert kb_path.exists(), "data/kb_articles.json does not exist"
    data = json.loads(kb_path.read_text(encoding="utf-8"))
    stats = data["stats"]
    assert stats["ukit"] >= 140, f"Expected >= 140 uKit articles, got {stats['ukit']}"
    assert stats["rusender"] >= 130, f"Expected >= 130 RuSender articles, got {stats['rusender']}"

    bad_3900 = [a["id"] for a in data["articles"] if a["project"] == "ukit" and "3900" in a["text"]]
    assert not bad_3900, f"Commented-out Divly 3900 text leaked into uKit articles: {bad_3900}"


def test_retrieval_cases() -> None:
    idx = KnowledgeBaseIndex(ROOT_DIR / "data" / "kb_articles.json")

    def top3_ids(q: str, proj: str = "all") -> list[str]:
        res = idx.search(q, project_filter=proj, top_k=5)
        assert res["is_relevant"], f"Expected relevant results for: {q}"
        return [h.article_id for h in res["hits"][:3]]

    # 1. Store pricing
    ids_1 = top3_ids("Сколько стоит создать интернет-магазин на uKit?")
    assert any(x in ids_1 for x in ("ukit:tarify-ukit", "ukit:pricing", "ukit:internet-magazin")), ids_1

    # 2. Domain + SSL
    ids_2 = top3_ids("Можно ли прикрепить домен к сайту и купить SSL?")
    assert "ukit:kak-prikrepit-domen" in ids_2, ids_2
    assert any(x in ids_2 for x in ("ukit:kak-podklyuchit-ssl", "ukit:ssl")), ids_2

    # 3. 404 + favicon
    ids_3 = top3_ids("Как сменить страницу 404 и favicon на свои собственные?")
    assert "ukit:404" in ids_3 and "ukit:kak-izmenit-favicon" in ids_3, ids_3

    # 4. Add site to Google
    ids_4 = top3_ids("Как добавить сайт в Google?")
    assert "ukit:dobavit-sajt-v-paneli-google-yandex" in ids_4, ids_4

    # 5. First email campaign on new domain
    ids_5 = top3_ids("Что нужно учесть при запуске первой рассылки с нового домена?")
    assert any(
        x in ids_5
        for x in (
            "rusender:kak-delat-rassylki-s-novogo-domena-chtoby-vse-bylo-horosho",
            "rusender:chek-list-pered-zapuskom-rassylki",
            "rusender:shag-1-dobavte-i-podtverdite-domen",
        )
    ), ids_5

    # 6. Validate and clean contact list
    ids_6 = top3_ids("Можно ли проверить базу контактов перед отправкой и почистить базу?")
    assert any(
        x in ids_6
        for x in (
            "rusender:proverka-bazy-kontaktov-v-rusender",
            "rusender:kak-ochistit-spisok-kontaktov-ot-plohih-adresov",
        )
    ), ids_6

    # 7. Out-of-scope query
    oos = idx.search("Как приготовить борщ с чесноком?", project_filter="all", top_k=5)
    assert not oos["is_relevant"], f"Out-of-scope query falsely marked relevant: {oos}"


def test_api_endpoints() -> None:
    with TestClient(app) as client:
        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "Помощник uKit и RuSender" in r_home.text
        assert "Настройки API" not in r_home.text

        r_status = client.get("/api/status")
        assert r_status.status_code == 200
        st = r_status.json()
        assert st["ukit_count"] >= 140
        assert st["rusender_count"] >= 130
        assert st["total_chunks"] >= 500
        assert "ai_configured" in st

        r_ex = client.get("/api/examples")
        assert r_ex.status_code == 200
        ex = r_ex.json()["examples"]
        assert len(ex) == 6

        r_search = client.post("/api/search", json={"query": "Как добавить сайт в Google?", "project": "all"})
        assert r_search.status_code == 200
        assert r_search.json()["is_relevant"] is True

        # Valid support query
        r_chat = client.post(
            "/api/chat",
            json={
                "message": "Сколько стоит создать интернет-магазин на uKit?",
                "project": "all",
            },
        )
        assert r_chat.status_code == 200
        chat_data = r_chat.json()
        assert chat_data["mode"] in ("kb_only", "llm")
        assert len(chat_data["sources"]) >= 1
        assert chat_data["detected_project"] == "ukit"
        assert "notice" not in chat_data
        assert_clean_typography(chat_data["answer"], "chat answer")
        assert_clean_typography(chat_data["plain_answer"], "chat plain_answer")

        # Out-of-scope chat query
        r_oos = client.post(
            "/api/chat",
            json={
                "message": "Как приготовить борщ с чесноком?",
                "project": "all",
            },
        )
        assert r_oos.status_code == 200
        oos_data = r_oos.json()
        assert oos_data["mode"] == "not_found"
        assert oos_data["sources"] == []
        assert_clean_typography(oos_data["answer"], "oos answer")


def test_env_resolution() -> None:
    keys = ("LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL", "GROQ_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        for k in keys:
            os.environ.pop(k, None)

        os.environ["LLM_API_KEY"] = "gsk_test123"
        cfg1 = resolve_llm_config()
        assert cfg1["provider"] == "groq", cfg1
        assert cfg1["api_key"] == "gsk_test123", cfg1

        os.environ.pop("LLM_API_KEY", None)
        os.environ["GROQ_API_KEY"] = "gsk_from_groq_env"
        cfg2 = resolve_llm_config()
        assert cfg2["provider"] == "groq", cfg2
        assert cfg2["api_key"] == "gsk_from_groq_env", cfg2
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_project_typography() -> None:
    files = [
        ROOT_DIR / "app" / "prompts.py",
        ROOT_DIR / "app" / "templates" / "index.html",
        ROOT_DIR / "static" / "app.js",
        ROOT_DIR / "README.md",
    ]
    for path in files:
        content = path.read_text(encoding="utf-8")
        assert_clean_typography(content, str(path.relative_to(ROOT_DIR)))


if __name__ == "__main__":
    test_kb_integrity()
    print("[PASS] test_kb_integrity")
    test_retrieval_cases()
    print("[PASS] test_retrieval_cases")
    test_api_endpoints()
    print("[PASS] test_api_endpoints")
    test_env_resolution()
    print("[PASS] test_env_resolution")
    test_project_typography()
    print("[PASS] test_project_typography")
    print("ALL TESTS PASSED!")
