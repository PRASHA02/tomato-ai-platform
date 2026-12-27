"""Per-team semantic cache that prefers a miss over a wrong answer."""
import hashlib
import json
import random
import re

from common import store
from common.config import settings
from gateway.guardrails import text_of
from gateway.upstream import client

NEGATIONS = {"not", "no", "never", "without", "नहीं", "मत"}
# Words that flip the answer while barely moving the embedding. Extend for your domain.
CRITICAL = {"veg", "nonveg", "non-veg", "chicken", "mutton", "fish", "egg", "paneer", "cold", "hot", "late", "early",
            "before", "after", "missing", "wrong", "received", "cancel", "refund", "replace", "replacement",
            "lunch", "dinner", "breakfast", "cash", "card", "upi"}


def words_of(text: str) -> list[str]:
    """Lowercase words with every negative contraction written as "not"."""
    text = text.lower().replace("\u2019", "'")
    text = re.sub(r"\bcan't\b|\bcannot\b", "can not", text)
    text = re.sub(r"n't\b", " not", text)
    return [w.strip(".'") for w in re.findall(r"[^\s,;:!?()\"]+", text)]


def eligible(body: dict, redacted: bool) -> bool:
    msgs = body["messages"]
    return not (redacted or body.get("tools") or body.get("functions") or (body.get("n") or 1) > 1
                or (body.get("temperature") or 0) > 0.2 or not msgs or msgs[-1].get("role") != "user"
                or not isinstance(msgs[-1].get("content"), str)
                or any(m.get("role") == "tool" or m.get("tool_calls") for m in msgs))


def context_hash(body: dict, policy: str) -> str:
    """Everything except the wording of the last question must match exactly."""
    words = words_of(text_of(body["messages"][-1]))
    keys = ("model", "response_format", "max_tokens", "max_completion_tokens", "temperature", "top_p", "stop", "seed")
    exact = [body["messages"][:-1], {k: body.get(k) for k in keys}, policy,
             sorted(w for w in words if any(c.isdigit() for c in w)),  # order ids, amounts
             sorted(w for w in words if w in NEGATIONS),
             sorted({w for w in words if w in CRITICAL})]
    return hashlib.sha256(json.dumps(exact, sort_keys=True, default=str).encode()).hexdigest()


async def embed(text: str) -> str | None:
    """pgvector literal, or None if embeddings are unavailable (the cache is then skipped)."""
    if not settings.gemini_api_key:
        return None
    try:
        res = await client.post(f"{settings.gemini_base_url}/embeddings", timeout=3,
                                headers={"Authorization": f"Bearer {settings.gemini_api_key}"},
                                json={"model": settings.embed_model, "input": text, "dimensions": 768})
        res.raise_for_status()
        return json.dumps(res.json()["data"][0]["embedding"])
    except Exception:
        return None


def marker(team: dict, ctx: str) -> str:
    return f"sc:{team['id']}:{ctx}"


async def has_entries(team: dict, ctx: str) -> bool:
    return bool(await store.r.exists(marker(team, ctx)))


async def lookup(team: dict, ctx: str, vector: str) -> dict | None:
    row = await store.db.fetchrow(
        "SELECT response, 1 - (embedding <=> $3::vector) AS sim FROM semantic_cache "
        "WHERE team_id=$1 AND context_hash=$2 AND expires_at > now() ORDER BY embedding <=> $3::vector LIMIT 1",
        team["id"], ctx, vector)
    return row["response"] if row and row["sim"] >= team["cache_threshold"] else None


async def save(team: dict, ctx: str, vector: str, response: dict):
    if random.random() < 0.01:
        await store.db.execute("DELETE FROM semantic_cache WHERE expires_at < now()")
    await store.db.execute(
        "INSERT INTO semantic_cache (team_id, context_hash, embedding, response, expires_at) "
        "VALUES ($1,$2,$3::vector,$4, now() + make_interval(secs => $5))",
        team["id"], ctx, vector, response, float(team["cache_ttl"]))
    await store.r.set(marker(team, ctx), 1, ex=int(team["cache_ttl"]))
