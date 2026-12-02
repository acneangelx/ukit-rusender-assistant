"""Build local knowledge base JSON from uKit and RuSender help centers."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup, Tag

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_FILE = BASE_DIR / "data" / "kb_articles.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

UKIT_CATEGORIES: dict[str, str] = {
    "start": "Начало работы",
    "interface": "Интерфейс",
    "widgets": "Виджеты",
    "block": "Блоки",
    "eshop": "Магазин",
    "tariffs": "Тарифы",
    "domains": "Домены",
    "publication": "Публикация",
    "seo": "Продвижение",
    "common": "Общее",
}

TRAILING_MARKERS = (
    "Попробуйте прямо сейчас!",
    "Помогла ли вам статья?",
    "Читайте также",
    "Поделиться статьёй",
    "Поделиться статьей",
)

COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


def strip_html_comments(raw_html: str) -> str:
    return COMMENT_RE.sub("", raw_html)


def normalize_whitespace(text: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    cleaned: list[str] = []
    for line in lines:
        if not line:
            if cleaned and cleaned[-1] != "":
                cleaned.append("")
        else:
            cleaned.append(line)
    return "\n".join(cleaned).strip()


def extract_readable_text(container: Tag) -> str:
    for bad in container.select(
        "script, style, noscript, svg, button, .try-now, .helpful, "
        ".read-also, .rate, .share, .articles-bottom, .post-author, "
        ".post-share, .social-likes, .related-posts"
    ):
        bad.decompose()

    blocks: list[str] = []
    seen_texts: set[str] = set()

    for elem in container.find_all(["h1", "h2", "h3", "h4", "p", "li", "pre", "blockquote"], recursive=True):
        # Skip nested paragraphs inside list items to prevent duplicate extraction
        if elem.name == "p" and elem.find_parent("li") is not None:
            continue
        if elem.name == "li" and elem.find_parent("li") is not None:
            continue

        txt = re.sub(r"\s+", " ", elem.get_text(" ", strip=True)).strip()
        if not txt:
            continue

        if any(txt.startswith(marker) for marker in TRAILING_MARKERS):
            break

        if elem.name == "li":
            line = f"- {txt}"
        else:
            line = txt

        if line not in seen_texts or len(line) > 30:
            blocks.append(line)
            seen_texts.add(line)

    if not blocks:
        raw_txt = container.get_text("\n", strip=True)
        for marker in TRAILING_MARKERS:
            if marker in raw_txt:
                raw_txt = raw_txt.split(marker, 1)[0]
        return normalize_whitespace(raw_txt)

    text = "\n".join(blocks)
    for marker in TRAILING_MARKERS:
        if marker in text:
            text = text.split(marker, 1)[0]
    return normalize_whitespace(text)


def fetch_text(client: httpx.Client, url: str) -> str:
    last_err: Exception | None = None
    for _ in range(3):
        try:
            resp = client.get(url, follow_redirects=True)
            resp.raise_for_status()
            return resp.text
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def discover_ukit_articles(client: httpx.Client) -> list[tuple[str, str, str]]:
    """Return list of (url, category_name, fallback_title) for uKit KB."""
    cat_paths = {f"/ru/help/{slug}" for slug in UKIT_CATEGORIES}
    found: dict[str, tuple[str, str]] = {}

    for slug, cat_name in UKIT_CATEGORIES.items():
        cat_url = f"https://ukit.com/ru/help/{slug}"
        raw = strip_html_comments(fetch_text(client, cat_url))
        soup = BeautifulSoup(raw, "html.parser")
        for a in soup.select('a[href^="/ru/help/"]'):
            href = a.get("href", "").split("#")[0].split("?")[0].rstrip("/")
            if not href or href == "/ru/help" or href in cat_paths:
                continue
            full_url = f"https://ukit.com{href}"
            if full_url not in found:
                found[full_url] = (cat_name, re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip())

    return [(url, cat, title) for url, (cat, title) in found.items()]


def parse_ukit_article(client: httpx.Client, url: str, category: str, fallback_title: str) -> dict[str, Any] | None:
    raw = strip_html_comments(fetch_text(client, url))
    soup = BeautifulSoup(raw, "html.parser")

    h1 = soup.select_one("h1.entry-title") or soup.find("h1")
    title = re.sub(r"\s+", " ", h1.get_text(" ", strip=True)).strip() if h1 else fallback_title
    if not title and soup.title:
        title = re.sub(r"\s*[-|].*$", "", soup.title.get_text(" ", strip=True)).strip()

    article_tag = soup.find("article")
    body = None
    if article_tag:
        body = article_tag.select_one("div.page") or article_tag
    if body is None:
        return None

    # Remove duplicated h1 from body if present
    if h1 and h1 in body.descendants:
        h1_title = re.sub(r"\s+", " ", h1.get_text(" ", strip=True)).strip()
    else:
        h1_title = title

    text = extract_readable_text(body)
    if text.startswith(h1_title):
        text = text[len(h1_title):].strip()

    if len(text) < 40:
        return None

    slug = urlparse(url).path.rstrip("/").split("/")[-1]
    return {
        "id": f"ukit:{slug}",
        "project": "ukit",
        "category": category,
        "title": title,
        "url": url,
        "text": text,
    }


def parse_ukit_pricing(client: httpx.Client) -> dict[str, Any] | None:
    url = "https://ukit.com/ru/pricing"
    raw = strip_html_comments(fetch_text(client, url))
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup.select("script, style, noscript, header, footer, nav"):
        tag.decompose()

    text = normalize_whitespace(soup.get_text("\n", strip=True))
    # Keep informative pricing section up to footer links
    if "Тарифные планы" in text:
        text = text[text.index("Тарифные планы"):]
    if "У меня еще есть вопросы" in text:
        text = text[:text.index("У меня еще есть вопросы")].strip()

    if len(text) < 100:
        return None

    return {
        "id": "ukit:pricing",
        "project": "ukit",
        "category": "Тарифы",
        "title": "Тарифы и цены uKit (актуальная сетка тарифов и скидок)",
        "url": url,
        "text": text,
    }


def discover_rusender_urls(client: httpx.Client) -> list[str]:
    # Collect category index URLs to avoid indexing landing pages as articles
    kb_home = strip_html_comments(fetch_text(client, "https://rusender.ru/knowledge-base/"))
    soup_home = BeautifulSoup(kb_home, "html.parser")
    category_urls: set[str] = {"https://rusender.ru/knowledge-base/"}
    for a in soup_home.select('a[href*="/knowledge-base/"]'):
        href = a.get("href", "").split("#")[0].split("?")[0]
        if href.startswith("/"):
            href = f"https://rusender.ru{href}"
        if href.count("/") <= 5 and ("email-service" in href or "/knowledge-base/" in href):
            # Keep track of top-level category pages with <= 2 path segments under /knowledge-base/
            parts = [p for p in urlparse(href).path.split("/") if p]
            if len(parts) <= 3:
                category_urls.add(href.rstrip("/") + "/")

    sm_xml = fetch_text(client, "https://rusender.ru/post-sitemap.xml")
    locs = re.findall(r"<loc>(.*?)</loc>", sm_xml)
    urls: list[str] = []
    seen: set[str] = set()
    for loc in locs:
        if "/knowledge-base/" not in loc:
            continue
        norm = loc.rstrip("/") + "/"
        parts = [p for p in urlparse(norm).path.split("/") if p]
        # Actual KB articles reside at /knowledge-base/<section>/<category>/<slug>/ (4+ parts)
        if len(parts) < 4 or norm in category_urls:
            continue
        if norm not in seen:
            seen.add(norm)
            urls.append(norm)
    return urls


def parse_rusender_article(client: httpx.Client, url: str) -> dict[str, Any] | None:
    raw = strip_html_comments(fetch_text(client, url))
    soup = BeautifulSoup(raw, "html.parser")

    post_content = soup.select_one("div.post-content")
    if not post_content:
        return None

    h1 = soup.find("h1")
    title = re.sub(r"\s+", " ", h1.get_text(" ", strip=True)).strip() if h1 else ""
    if not title and soup.title:
        title = re.sub(r"\s*[—–-]\s*RuSender.*$", "", soup.title.get_text(" ", strip=True)).strip()

    category = "Общее"
    crumbs = [
        re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
        for a in soup.select(".breadcrumb a, nav[aria-label*='bread'] a")
    ]
    filtered_crumbs = [c for c in crumbs if c and c not in ("Главная", "База знаний", "Email рассылки")]
    if filtered_crumbs:
        category = filtered_crumbs[-1]

    text = extract_readable_text(post_content)
    if len(text) < 80 or not title:
        return None

    slug = urlparse(url).path.rstrip("/").split("/")[-1]
    return {
        "id": f"rusender:{slug}",
        "project": "rusender",
        "category": category,
        "title": title,
        "url": url,
        "text": text,
    }


def main() -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    articles: list[dict[str, Any]] = []
    errors: list[str] = []

    limits = httpx.Limits(max_connections=16, max_keepalive_connections=8)
    with httpx.Client(headers=HEADERS, timeout=20.0, limits=limits) as client:
        print("Discovering uKit articles...")
        ukit_targets = discover_ukit_articles(client)
        print(f"Found {len(ukit_targets)} uKit article links.")

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {
                pool.submit(parse_ukit_article, client, url, cat, title): url
                for url, cat, title in ukit_targets
            }
            for fut in as_completed(futures):
                url = futures[fut]
                try:
                    item = fut.result()
                    if item:
                        articles.append(item)
                except Exception as exc:
                    errors.append(f"uKit {url}: {exc}")

        try:
            pricing = parse_ukit_pricing(client)
            if pricing:
                articles.append(pricing)
        except Exception as exc:
            errors.append(f"uKit pricing: {exc}")

        print("Discovering RuSender articles...")
        rusender_urls = discover_rusender_urls(client)
        print(f"Found {len(rusender_urls)} RuSender article links.")

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(parse_rusender_article, client, url): url for url in rusender_urls}
            for fut in as_completed(futures):
                url = futures[fut]
                try:
                    item = fut.result()
                    if item:
                        articles.append(item)
                except Exception as exc:
                    errors.append(f"RuSender {url}: {exc}")

    articles.sort(key=lambda x: (x["project"], x["category"], x["title"]))
    ukit_count = sum(1 for a in articles if a["project"] == "ukit")
    rusender_count = sum(1 for a in articles if a["project"] == "rusender")

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "stats": {
            "ukit": ukit_count,
            "rusender": rusender_count,
            "total": len(articles),
        },
        "articles": articles,
    }
    DATA_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Saved {len(articles)} articles to {DATA_FILE} (uKit={ukit_count}, RuSender={rusender_count})")
    if errors:
        print(f"Warnings ({len(errors)}):", errors[:5])


if __name__ == "__main__":
    main()
