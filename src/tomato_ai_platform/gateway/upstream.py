"""Calls providers with retry, backoff, breaker and fallback."""
import asyncio
import copy
import json
import random
import time

import httpx

from common.config import settings
from common.store import r
from gateway import breaker
from gateway.providers import PROVIDERS

client = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=5),
                           limits=httpx.Limits(max_connections=200, max_keepalive_connections=100))
ATTEMPTS = 2
RETRYABLE = {408, 429, 500, 502, 503, 504}


class UpstreamError(Exception):
    def __init__(self, status: int, message: str):
        self.status, self.message = status, message


def adapt(body: dict, m: dict) -> dict:
    out = copy.deepcopy(body) | {"model": m["model"]}
    for msg in out["messages"]:
        for i, call in enumerate(msg.get("tool_calls") or []):
            if m["provider"] != "gemini":
                call.pop("extra_content", None)
            elif i == 0 and "extra_content" not in call:
                # Gemini rejects tool history from another provider without a signature
                call["extra_content"] = {"google": {"thought_signature": "skip_thought_signature_validator"}}
    if out.get("stream"):
        out["stream_options"] = {"include_usage": True}
    return out


class Reply:
    """A provider response that has already proved usable."""

    def __init__(self, resp, data=None, first=None, rest=None):
        self.resp, self.data, self.first, self.rest = resp, data, first or [], rest

    async def lines(self):
        for line in self.first:
            yield line
        async for line in self.rest:
            yield line

    async def close(self):
        await self.resp.aclose()


async def _read(resp, stream: bool) -> Reply:
    """Raises ValueError if a 200 reply is broken, so the caller can fall back."""
    if not stream:
        data = json.loads(await resp.aread())
        try:
            if not isinstance(data["choices"][0]["message"], dict):
                raise ValueError("no message")
        except (KeyError, IndexError, TypeError):
            raise ValueError("no choices")
        return Reply(resp, data=data)
    lines, first = resp.aiter_lines(), []
    async for line in lines:
        first.append(line)
        if line.startswith("data:"):
            chunk = json.loads(line[5:])  # "[DONE]" first is also a ValueError
            if not isinstance(chunk, dict) or chunk.get("error"):
                raise ValueError("error in stream")
            return Reply(resp, first=first, rest=lines)
    raise ValueError("empty stream")


async def call(body: dict, routes: list[dict], failed: str | None) -> tuple[Reply, dict, bool]:
    """Returns (reply, model, fallback_used). Nothing reaches the client until a reply is usable."""
    last, client_error = "no provider available", None
    queue = [(i, m, False) for i, m in enumerate(routes)]
    for index, m, forced in queue:  # the queue grows: open circuits are retried last
        name = m["provider"]
        if name == failed:  # chaos: per request only, never trips the breaker
            last = f"{name}: chaos"
            continue
        if not PROVIDERS[name]["key"]:
            last = f"{name}: API key not set"
            continue
        if not forced and not await breaker.allow(name):
            last = f"{name}: circuit open"
            queue.append((index, m, True))  # last resort, better than failing the request
            continue
        p = PROVIDERS[name]
        for attempt in range(1 if forced else ATTEMPTS):
            resp = None
            try:
                started = time.perf_counter()
                async with asyncio.timeout(settings.upstream_timeout):
                    req = client.build_request("POST", f"{p['base_url']}/chat/completions", json=adapt(body, m),
                                               headers={"Authorization": f"Bearer {p['key']}"})
                    resp = await client.send(req, stream=True)
                    if resp.status_code < 400:
                        reply = await _read(resp, bool(body.get("stream")))
                    else:
                        detail = (await resp.aread()).decode(errors="replace")[:300]
                if resp.status_code < 400:
                    await breaker.success(name)
                    ms = (time.perf_counter() - started) * 1000
                    old = await r.hget("latency", m["model"])
                    await r.hset("latency", m["model"], ms if old is None else 0.8 * float(old) + 0.2 * ms)
                    return reply, m, index > 0
                await resp.aclose()
                last = f"{name}: {resp.status_code} {detail}"
                if resp.status_code in (400, 422):  # bad request, not provider health; try the next one
                    client_error = UpstreamError(resp.status_code, last)
                    break
                await breaker.failure(name)
                if resp.status_code not in RETRYABLE:
                    break
            except (TimeoutError, httpx.TimeoutException):
                if resp is not None:
                    await resp.aclose()
                last = f"{name}: timeout"
                await breaker.failure(name)
                break  # waiting again would only delay the fallback
            except (httpx.HTTPError, ValueError) as e:
                if resp is not None:
                    await resp.aclose()
                last = f"{name}: {type(e).__name__}"
                await breaker.failure(name)
            if attempt + 1 < ATTEMPTS and not forced:
                await asyncio.sleep(0.3 * 2 ** attempt + random.random() * 0.1)
    raise client_error or UpstreamError(502, f"All providers failed. Last error: {last}")
