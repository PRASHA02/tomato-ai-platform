# Tomato AI Platform

OpenAI-compatible LLM gateway: routing, fallback, circuit breaker, budgets, semantic cache, guardrails,
prompt registry, evals, async tracing, dashboard, refund agent and MCP server.

## Run

    cp .env.example .env        # add GEMINI_API_KEY, GROQ_API_KEY, ADMIN_TOKEN
    docker compose up --build

Gateway: http://localhost:8000 · Admin UI and dashboard: http://localhost:8001/admin

`.env` is for local use. docker-compose overrides the database, Redis and gateway URLs.

## Deploy (free tiers)

1. Postgres with pgvector on Neon or Supabase; Redis on Upstash (use the `rediss://` URL).
2. On Render: New > Blueprint > this repo (`render.yaml`), then fill in the secrets.
3. One process serves everything (`ALL_IN_ONE=true`). Admin UI is at `/admin`. Tables are created at startup.

## Use

    curl $URL/v1/chat/completions -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
      -d '{"model":"auto","messages":[{"role":"user","content":"hi"}]}'

| Extra | How |
|---|---|
| Per-route policy | header `X-Tomato-Route: <name>` + team `route_policies` |
| Prompt from registry | body `"prompt": {"name": "refund-policy", "variables": {}}` |
| Skip cache | header `X-Tomato-Cache: bypass` |
| Simulate outage | header `X-Tomato-Chaos: fail-provider=groq` |

## Features

- [x] M1 streaming and tool calls, Gemini and Groq, per-team keys
- [x] M2 cheapest / fastest / best_quality per route, retries, fallback, circuit breaker
- [x] M3 rupee and token budgets, per-key RPM
- [x] M4 semantic cache (pgvector), per team, threshold and TTL, hit rate
- [x] M5 PII redaction, blocked topics, JSON schema with one repair
- [x] M6 versioned prompts, datasets, v1 vs v2 on 2 models, promote without deploy
- [x] M7 async traces, p50/p95, errors, spend by team
- [x] M8 refund agent with tools
- [x] G1 admin UI · G2 load test · G3 shadow traffic
- [x] A/B routing · MCP server · Hindi-digit and name-phrase PII (limited)

## Tests

    python -m pytest tests/test_unit.py
    bash tests/run_local.sh     # end to end with a fake provider; use empty test Postgres and Redis

## Load test

500 streamed requests, 50 concurrent, fake provider, single process, development container:

| Metric | p50 | p95 |
|---|---|---|
| Gateway overhead (provider time excluded) | 16 ms | 24 ms |
| Client time to first byte (provider included) | 124 ms | 160 ms |

Re-run against your deployment: `python scripts/loadtest.py <url> 500 50`

## Agent and MCP

Agent: the "Refund agent" box in the admin UI, or `python -m agent.refund_agent "refund TOM-1001"` with `AGENT_API_KEY`.

MCP client config:

    {"mcpServers": {"tomato": {"command": "python", "args": ["-m", "mcp_server.server"], "cwd": "<repo path>",
      "env": {"PLATFORM_URL": "<url>", "ADMIN_TOKEN": "<token>"}}}}

## AI usage log

- Gemini: initial phase plan.
- Claude: gateway, control plane, workers, agent, tests and docs.
- Me: (fill in what you chose, ran, changed and verified)
