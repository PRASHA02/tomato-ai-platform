import asyncio
import json
import random
import time
import uuid
from contextlib import asynccontextmanager

import anyio
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from common import store
from common.config import settings
from gateway import cache, guardrails, limits, prompts, upstream
from gateway.providers import MODELS, candidates, cost_inr


@asynccontextmanager
async def lifespan(app):
    await store.connect()
    tasks = []
    if settings.all_in_one:
        from workers import runner
        tasks = [asyncio.create_task(c) for c in runner.all_consumers()]
    yield
    for t in tasks:
        t.cancel()
    await upstream.client.aclose()
    await store.close()


app = FastAPI(title="Tomato AI Gateway", lifespan=lifespan)

if settings.eval_mode:
    from control_plane.eval_hooks import router
    app.include_router(router)
if settings.all_in_one:
    from control_plane.admin import router as admin_router
    app.include_router(admin_router)


@app.exception_handler(HTTPException)
async def openai_error(request, exc):
    kind = {401: "authentication_error", 429: "rate_limit_error"}.get(exc.status_code, "invalid_request_error")
    return JSONResponse({"error": {"message": exc.detail, "type": kind, "code": exc.status_code}},
                        status_code=exc.status_code, headers=exc.headers)


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/v1/models")
async def models():
    return {"object": "list", "data": [{"id": m["model"], "object": "model", "owned_by": m["provider"]}
                                       for m in MODELS]}


async def bill(trace: dict, m: dict, usage: dict):
    pt, ct = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
    # total_tokens can include thinking tokens, which are billed as output
    ct = max(ct, usage.get("total_tokens", 0) - pt)
    inr = cost_inr(m, pt, ct)
    trace["prompt_tokens"] += pt
    trace["completion_tokens"] += ct
    trace["cost_inr"] += inr
    await limits.charge(trace["team_id"], inr, pt + ct)


async def finish(trace: dict, start: float):
    """Queue the trace. No Postgres write on the request path."""
    trace["latency_ms"] = int((time.perf_counter() - start) * 1000)
    await store.r.xadd("traces", {"data": json.dumps(trace)}, maxlen=100_000)


def estimate_usage(body: dict, text: str) -> dict:
    """Used only if a stream ends before the provider sends its counts."""
    return {"prompt_tokens": len(json.dumps(body["messages"])) // 4, "completion_tokens": len(text) // 4}


def sse(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


def as_stream(data: dict, include_usage: bool):
    """Replay a complete response (cache hit or validated JSON) as SSE chunks."""
    base = {k: data.get(k) for k in ("id", "created", "model")} | {"object": "chat.completion.chunk"}
    message = data["choices"][0]["message"]
    delta = {k: v for k, v in message.items() if v is not None}
    for i, c in enumerate(delta.get("tool_calls") or []):
        c.setdefault("index", i)
    yield sse(base | {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
    yield sse(base | {"choices": [{"index": 0, "delta": {},
                                   "finish_reason": data["choices"][0].get("finish_reason", "stop")}]})
    if include_usage and data.get("usage"):
        yield sse(base | {"choices": [], "usage": data["usage"]})
    yield "data: [DONE]\n\n"


@app.post("/v1/chat/completions")
async def chat(request: Request, authorization: str | None = Header(None),
               x_tomato_chaos: str | None = Header(None), x_tomato_cache: str | None = Header(None),
               x_tomato_route: str = Header("default")):
    start = time.perf_counter()
    team = await limits.authenticate(authorization)
    trace = {"id": uuid.uuid4().hex, "team_id": team["id"], "route": x_tomato_route[:60],
             "cache_hit": False, "cache_status": "skip", "fallback_used": False, "status": 200,
             "prompt_tokens": 0, "completion_tokens": 0, "cost_inr": 0.0, "overhead_ms": 0}
    provider_time = 0.0

    async def done(headers=None):
        trace["overhead_ms"] = int((time.perf_counter() - start - provider_time) * 1000)
        return {"x-tomato-trace-id": trace["id"], "x-tomato-overhead-ms": str(trace["overhead_ms"]),
                "x-tomato-cache": trace["cache_status"]} | (headers or {})

    async def send(req_body, routes, failed):
        nonlocal provider_time
        t = time.perf_counter()
        try:
            return await upstream.call(req_body, routes, failed)
        except upstream.UpstreamError as e:
            raise HTTPException(e.status, e.message)
        finally:
            provider_time += time.perf_counter() - t

    try:
        await limits.enforce(team)
        try:
            body = await request.json()
            body.setdefault("messages", [])
            spec = body.pop("prompt", None)
            if spec:
                p = await prompts.active(spec["name"])
                system = prompts.render(p["template"], spec.get("variables") or {})
                body["messages"] = [{"role": "system", "content": system}] + body["messages"]
                trace["prompt_ref"] = f"{spec['name']}@v{p['version']}"
            if not body["messages"]:
                raise HTTPException(400, "messages must not be empty")
            original = json.dumps(body["messages"], sort_keys=True)
            body["messages"] = guardrails.apply(body["messages"], team["blocked_topics"])
            redacted = json.dumps(body["messages"], sort_keys=True) != original
            users = [m for m in body["messages"] if m.get("role") == "user"]
            trace["preview"] = guardrails.text_of(users[-1])[:200] if users else ""
            schema = guardrails.wanted_schema(body)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise HTTPException(400, "Body must be JSON with a messages array")

        stream = bool(body.get("stream"))
        include_usage = bool((body.get("stream_options") or {}).get("include_usage"))
        policy = team["route_policies"].get(x_tomato_route, team["policy"])
        requested = body.get("model", "auto")
        failed = None
        if x_tomato_chaos and x_tomato_chaos.startswith("fail-provider="):
            failed = x_tomato_chaos.split("=", 1)[1].strip()

        # ---- semantic cache (never used under chaos, so fallback is really exercised)
        ctx = embedding = None
        if not failed and x_tomato_cache != "bypass" and cache.eligible(body, redacted):
            ctx = cache.context_hash(body, policy)
            trace["cache_status"] = "miss"
            # Embed on the request path only if there is something to compare with
            comparable = await cache.has_entries(team, ctx)
            # Otherwise the embedding runs alongside the provider call and is used only to save the answer
            embedding = asyncio.create_task(cache.embed(body["messages"][-1]["content"]))
            if comparable:
                vector = await embedding
                if vector and (hit := await cache.lookup(team, ctx, vector)):
                    trace.update(cache_hit=True, cache_status="hit", model=hit.get("model"), provider="cache")
                    hit = hit | {"usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}
                    headers = await done()
                    await finish(trace, start)
                    if stream:
                        return StreamingResponse(as_stream(hit, include_usage), headers=headers,
                                                 media_type="text/event-stream")
                    return JSONResponse(hit, headers=headers)

        measured = await store.r.hgetall("latency") if policy == "fastest" or requested == "fastest" else None
        routes = candidates(requested, policy, measured)
        if team.get("ab_model"):
            trace["variant"] = "A"
            if random.randrange(100) < team["ab_percent"]:
                routes, trace["variant"] = candidates(team["ab_model"], policy), "B"

        # ---- structured output: we validate ourselves so it behaves the same on every provider
        out = body
        if schema is not None:
            rule = "Reply with only JSON, no markdown, matching this JSON Schema: " + json.dumps(schema)
            out = {k: v for k, v in body.items() if k not in ("response_format", "stream", "stream_options")}
            out["messages"] = [{"role": "system", "content": rule}] + body["messages"]

        reply, m, fallback = await send(out, routes, failed)
        trace.update(provider=m["provider"], model=m["model"], fallback_used=fallback)

        data = reply.data
        if data is not None:
            await reply.close()
            await bill(trace, m, data.get("usage") or {})
            message = data["choices"][0]["message"]
            if schema is not None and not message.get("tool_calls"):
                content, error = guardrails.check_json(message.get("content"), schema)
                if error:
                    trace["error"] = "schema_repair"
                    retry = out | {"messages": out["messages"] + [
                        {"role": "assistant", "content": content},
                        {"role": "user", "content": f"That JSON is invalid: {error}. Return only the corrected JSON."}]}
                    reply, m, _ = await send(retry, routes, failed)
                    fixed = reply.data
                    await reply.close()
                    await bill(trace, m, fixed.get("usage") or {})
                    data, message = fixed, fixed["choices"][0]["message"]
                    content, error = guardrails.check_json(message.get("content"), schema)
                    if error:
                        raise HTTPException(422, f"Output failed schema validation after one repair: {error}")
                message["content"] = content
            data["usage"] = {"prompt_tokens": trace["prompt_tokens"], "completion_tokens": trace["completion_tokens"],
                             "total_tokens": trace["prompt_tokens"] + trace["completion_tokens"]}
    except HTTPException as e:
        trace.update(status=e.status_code, error=guardrails.redact(str(e.detail))[:500])
        await done()
        await finish(trace, start)
        raise

    async def after(text: str, complete: dict | None):
        if complete and embedding and (vector := await embedding):
            await cache.save(team, ctx, vector, complete)
        if team.get("shadow_model") and text and trace["status"] == 200:
            await store.r.xadd("shadow", {"data": json.dumps({
                "id": trace["id"], "team_id": team["id"], "model": team["shadow_model"],
                "messages": body["messages"], "primary_model": m["model"], "primary_text": guardrails.redact(text),
                "primary_cost": trace["cost_inr"], "primary_latency_ms": int((time.perf_counter() - start) * 1000)})},
                maxlen=1000)

    def cacheable(message: dict, finish_reason: str, base: dict) -> dict | None:
        if finish_reason != "stop" or message.get("tool_calls") or not message.get("content"):
            return None
        clean = {"role": "assistant", "content": guardrails.redact(message["content"])}
        return {"id": base.get("id"), "object": "chat.completion", "created": base.get("created"),
                "model": m["model"], "choices": [{"index": 0, "message": clean, "finish_reason": "stop"}]}

    headers = await done()

    if data is not None:
        choice = data["choices"][0]
        await after(choice["message"].get("content") or "",
                    cacheable(choice["message"], choice.get("finish_reason"), data))
        await finish(trace, start)
        if stream:
            return StreamingResponse(as_stream(data, include_usage), headers=headers, media_type="text/event-stream")
        return JSONResponse(data, headers=headers)

    async def events():
        usage, parts, base, reason, tool_used, broke = None, [], {}, None, False, False
        try:
            async for line in reply.lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                chunk = json.loads(payload)
                if chunk.get("error"):
                    raise RuntimeError("provider error in stream")
                base = base or chunk
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    parts.append(delta.get("content") or "")
                    reason = choice.get("finish_reason") or reason
                    for i, c in enumerate(delta.get("tool_calls") or []):
                        tool_used = True
                        c.setdefault("index", i)  # some providers omit it; OpenAI clients need it
                if chunk.get("usage"):
                    usage = chunk["usage"]
                    if not include_usage:
                        if not chunk.get("choices"):
                            continue
                        chunk.pop("usage")
                yield sse(chunk)
            yield "data: [DONE]\n\n"
        except Exception as e:
            broke = True
            trace.update(status=502, error=type(e).__name__)
            yield sse({"error": {"message": "upstream stream failed"}})
        finally:
            with anyio.CancelScope(shield=True):  # still bill if the client disconnects
                await reply.close()
                text = "".join(parts)
                await bill(trace, m, usage or estimate_usage(body, text))
                complete = None
                if not broke and not tool_used:
                    complete = cacheable({"content": text}, reason, base)
                await after(text, complete)
                await finish(trace, start)

    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)
