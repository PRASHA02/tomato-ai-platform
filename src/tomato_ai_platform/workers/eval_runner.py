"""Compares prompt versions across models on accuracy, latency and cost."""
import asyncio
import json
import time

from common import store
from common.config import settings
from gateway import upstream
from gateway.guardrails import redact
from gateway.prompts import render
from gateway.providers import MODELS, cost_inr


async def score(template: str, model: str, cases: list) -> dict:
    m = next((x for x in MODELS if x["model"] == model), None)
    if not m:
        return {"error": f"unknown model {model}"}
    correct, latencies, cost, errors = 0, [], 0.0, []
    for case in cases:
        messages = [{"role": "system", "content": render(template, case.get("variables") or {})},
                    {"role": "user", "content": redact(case["input"])}]
        start = time.perf_counter()
        try:
            # one route only: a fallback would credit another model's answer to this one
            reply, _, _ = await upstream.call({"messages": messages, "temperature": 0}, [m], None)
            data = reply.data
            await reply.close()
            latencies.append((time.perf_counter() - start) * 1000)
            usage = data.get("usage") or {}
            pt = usage.get("prompt_tokens", 0)
            cost += cost_inr(m, pt, max(usage.get("completion_tokens", 0), usage.get("total_tokens", 0) - pt))
            answer = (data["choices"][0]["message"].get("content") or "").lower().strip(" *\n")
            expected = [e.lower() for e in case["expected"]]
            # yes/no questions must lead with the verdict
            if expected[0] in ("yes", "no"):
                correct += answer.startswith(expected[0])
            else:
                correct += any(e in answer for e in expected)
        except Exception as e:
            errors.append(str(getattr(e, "message", e))[:150])
        await asyncio.sleep(settings.eval_delay)  # free tiers have low request limits
    return {"accuracy": round(correct / len(cases), 3) if cases else 0,
            "avg_latency_ms": int(sum(latencies) / len(latencies)) if latencies else None,
            "cost_inr": round(cost, 6), "errors": len(errors), "first_error": errors[0] if errors else None}


async def run(run_id: int):
    job = await store.db.fetchrow("SELECT * FROM eval_runs WHERE id=$1", run_id)
    if not job:
        return
    await store.db.execute("UPDATE eval_runs SET status='running' WHERE id=$1", run_id)
    cases = await store.db.fetchval("SELECT cases FROM datasets WHERE name=$1", job["dataset"])
    results = []
    try:
        for version in job["versions"]:
            template = await store.db.fetchval(
                "SELECT template FROM prompts WHERE name=$1 AND version=$2", job["prompt_name"], version)
            for model in job["models"]:
                if template is None or not cases:
                    results.append({"version": version, "model": model, "error": "prompt or dataset not found"})
                else:
                    results.append({"version": version, "model": model} | await score(template, model, cases))
                await store.db.execute("UPDATE eval_runs SET results=$2 WHERE id=$1", run_id, results)
        await store.db.execute("UPDATE eval_runs SET status='done' WHERE id=$1", run_id)
    except Exception as e:
        await store.db.execute("UPDATE eval_runs SET status=$2 WHERE id=$1", run_id, f"failed: {e}"[:200])


async def handle(entries: list[str]):
    for e in entries:
        await run(json.loads(e)["id"])
