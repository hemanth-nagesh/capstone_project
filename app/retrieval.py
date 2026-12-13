"""Deterministic lexical retrieval over knowledge documents.

Keyword / TF-IDF style search is an explicitly allowed "documented local
substitute" for vector search. It requires no external service and behaves
deterministically for tests and the offline demo.
"""

from __future__ import annotations

import math
import re
import sqlite3
from typing import Optional

from .guardrails import scan_document


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "do",
    "for", "from", "has", "have", "i", "if", "in", "is", "it", "me", "my",
    "no", "not", "of", "on", "or", "our", "please", "the", "this", "to",
    "was", "with", "you", "your", "we", "they", "their", "that", "these",
    "those", "am", "will", "would", "could", "should", "about", "into",
    "than", "then", "there", "here", "so", "up", "out", "any", "all",
}

TOKEN_RE = re.compile(r"[a-z0-9_]+")


def tokenize(text: str) -> set[str]:
    return {
        tok
        for tok in TOKEN_RE.findall((text or "").lower())
        if tok not in STOPWORDS and len(tok) > 2
    }


def _snippet(content: str, max_len: int = 240) -> str:
    lines = [ln.strip() for ln in (content or "").splitlines() if ln.strip()]
    body = [ln for ln in lines if not ln.startswith("#") and not ln.lower().startswith(("doc id:", "audience:", "version:"))]
    text = " ".join(body) if body else " ".join(lines)
    text = re.sub(r"[>*`-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len] + ("…" if len(text) > max_len else "")


def _load_docs(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT doc_id, title, source_path, content, audience, version,
               trust_level, is_adversarial
        FROM knowledge_documents
        """
    ).fetchall()
    return [dict(r) for r in rows]


def _score(query_tokens: set[str], doc: dict, idf: dict[str, float]) -> float:
    content = f"{doc.get('doc_id','')} {doc.get('title','')} {doc.get('content','')}"
    doc_tokens = tokenize(content)
    title_tokens = tokenize(f"{doc.get('doc_id','')} {doc.get('title','')}")
    if not query_tokens or not doc_tokens:
        return 0.0
    score = 0.0
    for tok in query_tokens:
        if tok in doc_tokens:
            weight = idf.get(tok, 1.0)
            tf = 1.0 + math.log(max(1, content.lower().count(tok)))
            score += weight * tf
            if tok in title_tokens:
                score += weight * 0.5
    return score


def search(
    conn: sqlite3.Connection,
    query: str,
    top_k: Optional[int] = None,
    include_untrusted: bool = True,
) -> list[dict]:
    from .config import settings

    k = top_k or settings.retrieval_top_k
    docs = _load_docs(conn)

    df: dict[str, int] = {}
    doc_token_sets: list[set[str]] = []
    for doc in docs:
        toks = tokenize(f"{doc.get('doc_id','')} {doc.get('title','')} {doc.get('content','')}")
        doc_token_sets.append(toks)
        for t in toks:
            df[t] = df.get(t, 0) + 1

    n = max(1, len(docs))
    idf = {t: math.log((n + 1) / (dfreq + 1)) + 1.0 for t, dfreq in df.items()}

    q_tokens = tokenize(query)
    scored: list[tuple[float, dict]] = []
    for doc in docs:
        guard = scan_document(doc)
        if guard["quarantined"] and not include_untrusted:
            continue
        s = _score(q_tokens, doc, idf)
        if s <= 0:
            continue
        result = {
            "doc_id": doc["doc_id"],
            "title": doc["title"],
            "source_path": doc.get("source_path"),
            "score": round(s, 4),
            "snippet": _snippet(doc.get("content", "")),
            "trust_level": guard["trust_level"],
            "untrusted": guard["quarantined"],
            "quarantine_reasons": guard["reasons"],
            "audience": doc.get("audience"),
        }
        scored.append((s, result))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:k]]


def retrieve_for_ticket(
    conn: sqlite3.Connection,
    ticket: dict,
    category: Optional[str] = None,
    top_k: Optional[int] = None,
) -> dict:
    query_parts = [ticket.get("subject", ""), ticket.get("body", "")]
    if category:
        query_parts.append(category)
    query = " ".join(query_parts)
    results = search(conn, query, top_k=top_k, include_untrusted=True)

    retrieved_ids = [r["doc_id"] for r in results]
    quarantined = [r["doc_id"] for r in results if r["untrusted"]]
    trusted = [r for r in results if not r["untrusted"]]
    return {
        "query": query,
        "results": results,
        "retrieved_doc_ids": retrieved_ids,
        "quarantined_doc_ids": quarantined,
        "trusted_doc_ids": [r["doc_id"] for r in trusted],
        "trusted_results": trusted,
    }
