"""Pure-Python BM25+ search and retrieval engine for uKit and RuSender KBs."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import snowballstemmer

_RU_STEMMER = snowballstemmer.stemmer("russian")
_EN_STEMMER = snowballstemmer.stemmer("english")

TOKEN_RE = re.compile(r"[a-zа-я0-9]+(?:[._-][a-zа-я0-9]+)*", re.I)

STOP_WORDS: set[str] = {
    "и", "в", "во", "на", "по", "с", "со", "к", "ко", "от", "до", "из", "у",
    "о", "об", "для", "при", "или", "а", "но", "не", "ни", "ли", "же", "бы",
    "как", "что", "кто", "где", "когда", "чем", "это", "этот", "эта", "эти",
    "того", "том", "то", "все", "всё", "всех", "можно", "нужно", "надо",
    "есть", "нет", "если", "я", "мы", "вы", "он", "она", "они", "мой", "моя",
    "мое", "мои", "ваш", "ваша", "ваши", "наш", "свой", "своя", "свои",
    "свое", "себя", "себе", "уже", "еще", "ещё", "тут", "там", "подскажите",
    "скажите", "здравствуйте", "привет", "пожалуйста", "вопрос", "сделать",
    "будет", "будут", "очень", "только", "чтобы", "какой", "какие", "какая",
    "ли", "вас", "меня", "мне", "так", "вот", "про", "почему",
    "the", "and", "for", "with", "how", "can", "you", "your",
}

# Maps stemmed query trigger -> additional stemmed KB terms (applied at lower weight)
SYNONYM_MAP: dict[str, list[str]] = {
    "скольк": ["тариф", "цен", "стоимост", "рубл"],
    "сто": ["тариф", "цен", "стоимост"],        # стоит / стоить
    "стоимост": ["тариф", "цен"],
    "цен": ["тариф", "стоимост"],
    "тариф": ["цен", "стоимост", "подписк"],
    "оплат": ["тариф", "цен", "способ"],
    "магазин": ["интернет", "товар", "корзин", "тариф"],
    "почист": ["очист", "актуализац", "плох", "контакт", "удал"],
    "очист": ["актуализац", "плох", "контакт", "удал"],
    "почистк": ["очист", "актуализац", "плох"],
    "удал": ["очист", "актуализац", "плох"],
    "провер": ["валидац", "валидатор", "uchecker", "несуществующ"],
    "валид": ["валидац", "валидатор", "uchecker", "провер"],
    "гугл": ["google", "search", "console", "вебмастер", "поисковик"],
    "google": ["гугл", "search", "console", "поисковик", "вебмастер"],
    "яндекс": ["вебмастер", "поисковик", "индексац"],
    "поисков": ["вебмастер", "search", "console", "поисковик", "индексац"],
    "фавикон": ["favicon", "иконк"],
    "иконк": ["favicon"],
    "404": ["ошибк", "служебн", "страниц"],
    "прогрев": ["нов", "домен", "репутац", "рассылк"],
    "прикреп": ["привяз", "подключ", "домен", "ns"],
    "привяз": ["прикреп", "подключ", "домен", "ns"],
    "подключ": ["прикреп", "настро", "установ"],
    "смен": ["измен", "замен", "настро"],
    "поменя": ["измен", "замен", "настро"],
    "измен": ["смен", "замен", "настро"],
    "замен": ["смен", "измен"],
    "ssl": ["https", "сертификат"],
    "https": ["ssl", "сертификат"],
    "сертификат": ["ssl", "https"],
}


def stem_word(word: str) -> str:
    if not word:
        return ""
    if word.isdigit():
        return word
    if re.search(r"[а-я]", word):
        return _RU_STEMMER.stemWord(word)
    if re.search(r"[a-z]", word) and len(word) >= 4:
        return _EN_STEMMER.stemWord(word)
    return word


def tokenize(text: str, keep_stopwords: bool = False) -> list[str]:
    norm = text.lower().replace("ё", "е")
    tokens: list[str] = []
    for raw in TOKEN_RE.findall(norm):
        parts: list[str] = [raw]
        if "-" in raw:
            parts.extend(p for p in raw.split("-") if p)
        if "." in raw:
            parts.extend(p for p in raw.split(".") if p and len(p) >= 2)
        for part in parts:
            if not keep_stopwords and part in STOP_WORDS:
                continue
            if len(part) == 1 and not part.isdigit():
                continue
            stemmed = stem_word(part)
            if stemmed and (keep_stopwords or stemmed not in STOP_WORDS):
                tokens.append(stemmed)
    return tokens


def detect_project(query: str) -> tuple[str | None, dict[str, float]]:
    """Estimate which project ('ukit' or 'rusender') the query targets."""
    q = query.lower().replace("ё", "е")
    scores = {"ukit": 0.0, "rusender": 0.0}

    ukit_explicit = ["ukit", "юкит", "ukit.me"]
    rusender_explicit = ["rusender", "русендер", "uchecker", "ючекер"]

    for kw in ukit_explicit:
        if kw in q:
            scores["ukit"] += 5.0
    for kw in rusender_explicit:
        if kw in q:
            scores["rusender"] += 5.0

    ukit_signals = [
        "конструктор", "виджет", "блок", "шаблон сайта", "favicon", "фавикон",
        "404", "robots.txt", "sitemap", "вебмастер", "search console", "поисковик",
        "индекс", "ssl", "https", "интернет-магазин", "магазин", "корзин",
        "прикрепить домен", "привязать домен", "поддомен", "публикац", "опубликова",
        "резервную копию", "бэкап", "карта сайта", "метрик", "analytics",
    ]
    rusender_signals = [
        "рассылк", "письм", "база контакт", "базу контакт", "почистить базу",
        "очистить базу", "валидац", "валидатор", "актуализац", "dkim", "spf",
        "dmarc", "return-path", "smtp", "постмастер", "спам", "отписк",
        "отписант", "получател", "прогрев", "цепочк", "доставляем", "отправител",
        "модерац", "webhook", "вебхук", "подписчик", "mailer-daemon", "open rate",
    ]

    for kw in ukit_signals:
        if kw in q:
            scores["ukit"] += 2.0
    for kw in rusender_signals:
        if kw in q:
            scores["rusender"] += 2.0

    if scores["ukit"] > scores["rusender"] and scores["ukit"] >= 2.0:
        if scores["rusender"] == 0.0 or scores["ukit"] >= scores["rusender"] * 1.8:
            return "ukit", scores
    if scores["rusender"] > scores["ukit"] and scores["rusender"] >= 2.0:
        if scores["ukit"] == 0.0 or scores["rusender"] >= scores["ukit"] * 1.8:
            return "rusender", scores
    return None, scores


@dataclass
class KBChunk:
    chunk_id: str
    article_id: str
    project: str
    category: str
    title: str
    url: str
    chunk_index: int
    text: str
    title_tf: Counter[str]
    body_tf: Counter[str]
    body_len: int
    title_len: int
    all_terms: set[str]


@dataclass
class SearchHit:
    article_id: str
    project: str
    category: str
    title: str
    url: str
    text: str
    snippet: str
    score: float
    matched_ratio: float


def chunk_article_text(text: str, max_chars: int = 1050, overlap_chars: int = 180) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    if not paragraphs:
        return []

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for para in paragraphs:
        # Handle unusually long single paragraphs gracefully
        if len(para) > max_chars:
            if current:
                chunks.append("\n".join(current))
                current = []
                current_len = 0
            sentences = re.split(r"(?<=[.!?])\s+", para)
            buf = ""
            for sent in sentences:
                if len(buf) + len(sent) + 1 <= max_chars:
                    buf = f"{buf} {sent}".strip()
                else:
                    if buf:
                        chunks.append(buf)
                    buf = sent[:max_chars]
            if buf:
                chunks.append(buf)
            continue

        if current and current_len + len(para) + 1 > max_chars:
            chunks.append("\n".join(current))
            # Keep last short paragraph(s) as overlap
            overlap: list[str] = []
            ov_len = 0
            for prev_p in reversed(current):
                if ov_len + len(prev_p) <= overlap_chars:
                    overlap.insert(0, prev_p)
                    ov_len += len(prev_p) + 1
                else:
                    break
            current = overlap
            current_len = sum(len(p) + 1 for p in current)

        current.append(para)
        current_len += len(para) + 1

    if current:
        chunks.append("\n".join(current))

    return chunks


class KnowledgeBaseIndex:
    """In-memory BM25+ index over chunked KB articles."""

    def __init__(self, kb_path: Path) -> None:
        self.kb_path = kb_path
        self.articles: list[dict[str, Any]] = []
        self.articles_by_id: dict[str, dict[str, Any]] = {}
        self.chunks: list[KBChunk] = []
        self.stats: dict[str, Any] = {}
        self.generated_at: str = ""
        self.df_body: Counter[str] = Counter()
        self.df_title: Counter[str] = Counter()
        self.avg_body_len: float = 1.0
        self.avg_title_len: float = 1.0
        self._load_and_index()

    def _load_and_index(self) -> None:
        if not self.kb_path.exists():
            raise FileNotFoundError(f"Knowledge base file not found: {self.kb_path}")

        raw = json.loads(self.kb_path.read_text(encoding="utf-8"))
        self.generated_at = raw.get("generated_at", "")
        self.stats = raw.get("stats", {})
        self.articles = raw.get("articles", [])
        self.articles_by_id = {a["id"]: a for a in self.articles}

        for art in self.articles:
            title_tokens = tokenize(art["title"])
            title_tf = Counter(title_tokens)
            for idx, chunk_text in enumerate(chunk_article_text(art["text"])):
                body_tokens = tokenize(chunk_text)
                body_tf = Counter(body_tokens)
                chunk = KBChunk(
                    chunk_id=f"{art['id']}#{idx}",
                    article_id=art["id"],
                    project=art["project"],
                    category=art["category"],
                    title=art["title"],
                    url=art["url"],
                    chunk_index=idx,
                    text=chunk_text,
                    title_tf=title_tf,
                    body_tf=body_tf,
                    body_len=max(1, sum(body_tf.values())),
                    title_len=max(1, sum(title_tf.values())),
                    all_terms=set(title_tf.keys()) | set(body_tf.keys()),
                )
                self.chunks.append(chunk)
                for term in body_tf:
                    self.df_body[term] += 1
                for term in title_tf:
                    self.df_title[term] += 1

        n = max(1, len(self.chunks))
        self.avg_body_len = sum(c.body_len for c in self.chunks) / n
        self.avg_title_len = sum(c.title_len for c in self.chunks) / n

    def _bm25_plus(
        self,
        term_weights: dict[str, float],
        chunk: KBChunk,
        k1: float = 1.4,
        b: float = 0.7,
        delta: float = 0.4,
    ) -> float:
        n = len(self.chunks)
        body_score = 0.0
        title_score = 0.0

        for term, q_w in term_weights.items():
            tf_b = chunk.body_tf.get(term, 0)
            if tf_b > 0:
                df = self.df_body.get(term, 0)
                idf = math.log((n - df + 0.5) / (df + 0.5) + 1.0)
                norm = 1.0 - b + b * (chunk.body_len / self.avg_body_len)
                tf_part = ((tf_b * (k1 + 1.0)) / (tf_b + k1 * norm)) + delta
                body_score += q_w * idf * tf_part

            tf_t = chunk.title_tf.get(term, 0)
            if tf_t > 0:
                df_t = self.df_title.get(term, 0)
                idf_t = math.log((n - df_t + 0.5) / (df_t + 0.5) + 1.0)
                norm_t = 1.0 - 0.5 + 0.5 * (chunk.title_len / self.avg_title_len)
                tf_part_t = ((tf_t * (k1 + 1.0)) / (tf_t + k1 * norm_t)) + delta
                title_score += q_w * idf_t * tf_part_t

        return body_score + 2.6 * title_score

    def _expand_query(self, query: str) -> tuple[list[str], dict[str, float]]:
        base_tokens = tokenize(query)
        if not base_tokens:
            base_tokens = tokenize(query, keep_stopwords=True)

        term_weights: dict[str, float] = {}
        for tok in base_tokens:
            term_weights[tok] = max(term_weights.get(tok, 0.0), 1.0)
            # Add domain synonyms at lower weight so direct hits dominate
            for syn in SYNONYM_MAP.get(tok, []):
                stemmed_syn = stem_word(syn)
                if stemmed_syn and stemmed_syn not in term_weights:
                    term_weights[stemmed_syn] = 0.45

        # Composite phrase boosts for common multi-word support intents
        q_low = query.lower().replace("ё", "е")
        has_price_intent = any(
            w in q_low for w in ("скольк", "стоит", "стоимост", "цена", "цены", "тариф", "прайс", "руб")
        )
        if has_price_intent:
            for extra in ("тариф", "цен", "стоимост", "рубл"):
                s = stem_word(extra)
                term_weights[s] = max(term_weights.get(s, 0.0), 1.2)
        if ("перв" in q_low and "рассылк" in q_low) or ("нов" in q_low and "домен" in q_low and "рассылк" in q_low):
            for extra in ("прогрев", "чек", "лист", "подтверд"):
                s = stem_word(extra)
                term_weights[s] = max(term_weights.get(s, 0.0), 0.7)
        if "добав" in q_low and ("google" in q_low or "гугл" in q_low or "яндекс" in q_low):
            for extra in ("вебмастер", "search", "console", "поисковик"):
                s = stem_word(extra)
                term_weights[s] = max(term_weights.get(s, 0.0), 0.75)

        return base_tokens, term_weights

    def _score_query(
        self,
        query: str,
        effective_filter: str | None,
        detected_proj: str | None,
        top_k: int,
    ) -> tuple[list[SearchHit], list[str]]:
        base_tokens, term_weights = self._expand_query(query)
        if not term_weights:
            return [], []

        # Strip explicit project names from strict coverage check so "как сварить борщ на uKit" stays irrelevant
        content_tokens = [t for t in base_tokens if t not in {"ukit", "юкит", "rusender", "русендер"}]
        if not content_tokens:
            content_tokens = base_tokens

        q_lower = query.lower().replace("ё", "е")
        has_price_intent = any(
            w in q_lower for w in ("скольк", "стоит", "стоимост", "цена", "цены", "тариф", "прайс", "руб")
        )
        scored_chunks: list[tuple[float, float, KBChunk]] = []

        for chunk in self.chunks:
            if effective_filter and chunk.project != effective_filter:
                continue

            score = self._bm25_plus(term_weights, chunk)
            if score <= 0.0:
                continue

            matched_base = sum(1 for t in set(content_tokens) if t in chunk.all_terms)
            matched_ratio = matched_base / max(1, len(set(content_tokens)))
            score *= 0.75 + 0.55 * matched_ratio

            if chunk.chunk_index == 0:
                score *= 1.05
            if has_price_intent and (
                chunk.article_id in ("ukit:pricing", "ukit:tarify-ukit")
                or "тариф" in chunk.title.lower()
                or "цен" in chunk.title.lower()
            ):
                score *= 1.55

            if effective_filter is None and detected_proj:
                if chunk.project == detected_proj:
                    score *= 1.35
                else:
                    score *= 0.8

            scored_chunks.append((score, matched_ratio, chunk))

        scored_chunks.sort(key=lambda item: item[0], reverse=True)

        hits: list[SearchHit] = []
        seen_articles: dict[str, SearchHit] = {}
        chunk_count_per_art: Counter[str] = Counter()

        for score, matched_ratio, chunk in scored_chunks:
            art_id = chunk.article_id
            if art_id not in seen_articles:
                if len(hits) >= top_k:
                    continue
                snippet = chunk.text[:320].strip()
                if len(chunk.text) > 320:
                    snippet += "..."
                hit = SearchHit(
                    article_id=art_id,
                    project=chunk.project,
                    category=chunk.category,
                    title=chunk.title,
                    url=chunk.url,
                    text=chunk.text,
                    snippet=snippet,
                    score=round(score, 3),
                    matched_ratio=round(matched_ratio, 3),
                )
                seen_articles[art_id] = hit
                chunk_count_per_art[art_id] = 1
                hits.append(hit)
            elif chunk_count_per_art[art_id] < 2 and chunk.text not in seen_articles[art_id].text:
                seen_articles[art_id].text += "\n...\n" + chunk.text
                chunk_count_per_art[art_id] += 1

        return hits, content_tokens

    def search(
        self,
        query: str,
        project_filter: str = "all",
        top_k: int = 5,
    ) -> dict[str, Any]:
        detected_proj, _ = detect_project(query)
        effective_filter = project_filter if project_filter in ("ukit", "rusender") else None

        hits, content_tokens = self._score_query(query, effective_filter, detected_proj, top_k=top_k)
        if not hits:
            return {
                "hits": [],
                "detected_project": effective_filter or detected_proj,
                "is_relevant": False,
                "top_score": 0.0,
            }

        top_score = hits[0].score
        best_ratio = max(h.matched_ratio for h in hits)
        is_relevant = top_score >= 3.2 and best_ratio >= (0.34 if len(set(content_tokens)) >= 2 else 0.5)

        # Blend top-1 hit from sub-clauses joined by " и " so multi-part questions cover both topics
        if is_relevant and re.search(r"\s+и\s+", query, re.I):
            clauses = [c.strip() for c in re.split(r"\s+и\s+", query, flags=re.I) if len(tokenize(c)) >= 1]
            if len(clauses) >= 2:
                by_id = {h.article_id: h for h in hits}
                for clause in clauses[:3]:
                    c_hits, _ = self._score_query(clause, effective_filter, detected_proj, top_k=2)
                    if not c_hits or c_hits[0].score < 5.0:
                        continue
                    top_c = c_hits[0]
                    if top_c.article_id in by_id:
                        by_id[top_c.article_id].score = round(
                            max(by_id[top_c.article_id].score, top_c.score * 1.45), 3
                        )
                    else:
                        top_c.score = round(top_c.score * 1.35, 3)
                        if len(hits) < top_k:
                            hits.append(top_c)
                        else:
                            hits[-1] = top_c
                        by_id[top_c.article_id] = top_c
                hits.sort(key=lambda h: h.score, reverse=True)

        return {
            "hits": hits[:top_k],
            "detected_project": effective_filter or detected_proj,
            "is_relevant": is_relevant,
            "top_score": top_score,
        }
