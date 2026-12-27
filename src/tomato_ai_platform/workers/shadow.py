"""Replays live requests on a candidate model. Never affects the user's response."""
import difflib
import json
import time

from common import store
from gateway import upstream
from gateway.guardrails import redact
from gateway.providers import MODELS, cost_inr


async def handle(entries: list[str]):
    for raw in entries:
        job = json.loads(raw)
        m = next((x for x in MODELS if x["model"] == job["model"]), None)
        if not m:
            continue
        text, cost, latency, error = None, 0.0, None, None
        start = time.perf_counter()
        try:
            reply, _, _ = await upstream.call({"messages": job["messages"]}, [m], None)
            data = reply.data
            await reply.close()
            latency = int((time.perf_counter() - start) * 1000)
            usage = data.get("usage") or {}
            cost = cost_inr(m, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
            text = redact(data["choices"][0]["message"].get("content") or "")
        except Exception as e:
            error = redact(str(getattr(e, "message", e)))[:300]
        similarity = difflib.SequenceMatcher(None, job["primary_text"], text).ratio() if text else None
        await store.db.execute(
            "INSERT INTO shadow_results VALUES ($1, now(), $2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) "
            "ON CONFLICT DO NOTHING", job["id"], job["team_id"], job["primary_model"], m["model"],
            job["primary_latency_ms"], latency, job["primary_cost"], cost, similarity,
            job["primary_text"], text, error)
