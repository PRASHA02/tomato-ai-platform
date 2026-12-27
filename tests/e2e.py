"""End-to-end checks against a running stack that points at tests/mock_provider.py."""
import json
import os
import sys
import time

import httpx

B = os.getenv("BASE", "http://127.0.0.1:8000")
MOCK = os.getenv("MOCK", "http://127.0.0.1:9001")
A = {"X-Admin-Token": os.getenv("ADMIN_TOKEN", "test-admin")}
c = httpx.Client(timeout=60)
failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name, "" if ok else str(detail)[:400])
    if not ok:
        failures.append(name)


def key(**kw):
    return c.post(f"{B}/api/eval/team", json=kw).json()["api_key"]


def ask(k, text="hi", headers=None, **kw):
    body = {"model": "auto", "messages": [{"role": "user", "content": text}]} | kw
    return c.post(f"{B}/v1/chat/completions", json=body, headers={"Authorization": f"Bearer {k}"} | (headers or {}))


def said(res):
    return res.json()["choices"][0]["message"]["content"]


check("providers", c.get(f"{B}/api/eval/providers").json() == {"providers": ["gemini", "groq"]})
k = key()
check("basic", ask(k).status_code == 200)
for p in ("gemini", "groq"):
    res = ask(k, "chaos test", {"X-Tomato-Chaos": f"fail-provider={p}"})
    check(f"chaos {p}", res.status_code == 200 and not said(res).startswith(p), res.text)
res = ask(k, "stream me", stream=True)
check("stream", "data: [DONE]" in res.text, res.text)
tools = [{"type": "function", "function": {"name": "get_order", "parameters": {"type": "object"}}}]
res = ask(k, tools=tools)
check("tool call", res.json()["choices"][0]["message"].get("tool_calls"), res.text)
res = ask(k, tools=tools, stream=True)
check("streamed tool call", '"index": 0' in res.text and "get_order" in res.text, res.text)

first, again = ask(k, "What is the refund window"), ask(k, "What is the refund window?")
check("cache hit", again.headers["x-tomato-cache"] == "hit", (first.text, again.headers))
check("cache stream replay", "refund window" in ask(k, "What is the refund window", stream=True).text)
check("cache isolation", ask(key(), "What is the refund window").headers["x-tomato-cache"] == "miss")

check("pii", "[PHONE]" in said(ask(k, "my number is 9876543210")))
check("blocked topic", ask(key(blocked_topics=["crypto"]), "buy crypto").status_code == 400)
fmt = {"type": "json_schema", "json_schema": {"name": "r", "schema": {"type": "object", "required": ["ok"]}}}
res = ask(k, "BADJSON please", response_format=fmt)
check("schema repair", res.status_code == 200 and json.loads(said(res)) == {"ok": True}, res.text)
check("usage includes both calls", res.json()["usage"]["total_tokens"] == 30, res.text)

limited = key(rpm=1)
ask(limited)
check("rpm 429", ask(limited).status_code == 429)
broke = key(budget_inr=0.000001)
ask(broke, "spend it")
check("budget 429", ask(broke).status_code == 429)

team = c.post(f"{B}/api/admin/teams", headers=A, json={
    "name": "t", "token_budget": 10, "route_policies": {"quality": "best_quality"}}).json()
res = ask(team["api_key"], "route test", {"X-Tomato-Route": "quality"})
check("per-route policy", res.json()["model"] == "gemini-3.8-flash", res.text)
check("token budget 429", ask(team["api_key"]).status_code == 429)
check("admin needs token", c.get(f"{B}/api/admin/teams").status_code == 401)

time.sleep(6)  # workers seed and drain
spec = {"name": "refund-policy", "variables": {}}
before = said(ask(k, "prompt test", prompt=spec, temperature=1))
check("prompt applied", before.endswith("prompt test"), before)
c.post(f"{B}/api/admin/prompts/refund-policy/promote", headers=A, json={"version": 2})
check("promote without deploy", ask(k, "prompt test", prompt=spec).status_code == 200)

c.post(f"{B}/api/admin/evals", headers=A, json={})
for _ in range(60):
    run = c.get(f"{B}/api/admin/evals", headers=A).json()[0]
    if run["status"] == "done":
        break
    time.sleep(1)
check("eval run", run["status"] == "done" and len(run["results"]) == 4, run)

res = c.post(f"{B}/api/admin/agent", headers=A, json={"message": "refund order TOM-1001"}).json()
check("agent uses tools", res["steps"] and res["answer"], res)

shadowed = c.post(f"{B}/api/admin/teams", headers=A, json={
    "name": "s", "shadow_model": "gemini-3.5-flash-lite", "ab_model": "openai/gpt-oss-120b", "ab_percent": 100}).json()
ask(shadowed["api_key"], "shadow me")

for stream in (False, True):
    for word in ("BADREPLY", "STALL"):
        started = time.time()
        res = ask(k, f"{word} {stream}", temperature=1, stream=stream)
        check(f"fallback on {word} stream={stream}", res.status_code == 200 and "gemini says" in res.text
              and time.time() - started < 12, res.text)
        ask(k, "reset breaker", temperature=1)

# circuit breaker: take groq down, three failures open it, then it recovers
c.post(f"{MOCK}/down/groq")
for i in range(3):
    ask(k, f"down {i}", temperature=1)
res = ask(k, "while open", temperature=1)
check("breaker: still served", res.status_code == 200 and said(res).startswith("gemini"), res.text)
c.post(f"{MOCK}/down/groq", params={"up": True})
check("breaker: stays open", said(ask(k, "x", temperature=1)).startswith("gemini"))
time.sleep(31)
check("breaker: half-open closes it", said(ask(k, "y", temperature=1)).startswith("groq"))

time.sleep(6)
stats = c.get(f"{B}/api/admin/stats", headers=A).json()
check("dashboard", stats["overall"]["requests"] > 20 and stats["overall"]["p95_ms"] is not None, stats["overall"])
check("no raw PII in traces", "9876543210" not in json.dumps(stats))
check("ab metrics", any(x["variant"] == "B" for x in stats["ab"]), stats["ab"])
check("shadow report", c.get(f"{B}/api/admin/shadow", headers=A).json()["summary"])
check("spend by day", c.get(f"{B}/api/admin/spend?days_ago=0", headers=A).json())
sys.exit(1 if failures else 0)
