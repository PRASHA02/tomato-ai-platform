# Setup and testing

Commands are for **Git Bash** on Windows, or any terminal on macOS/Linux. Run them in the project root.

## 1. Install
- [uv](https://docs.astral.sh/uv/)
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (open it and wait until it says it is running)

You do **not** install Postgres or Redis yourself. Docker runs both.

- **Postgres** is the database: teams, keys, traces, prompts, cache.
- **Redis** is fast temporary storage: rate limits, spend counters, circuit breaker, queues.

## 2. Configure
Create `.env` in the root:

    GEMINI_API_KEY=your-key
    GROQ_API_KEY=your-key
    DATABASE_URL=postgresql://tomato:tomato@localhost:5432/tomato
    REDIS_URL=redis://localhost:6379/0
    ADMIN_TOKEN=any-long-random-string
    EVAL_MODE=true
    ALL_IN_ONE=true
    GATEWAY_URL=http://127.0.0.1:8000

## 3. Start the databases

    docker compose up -d postgres redis
    docker compose ps                                  # both should be running
    docker compose exec redis redis-cli ping           # expect PONG
    docker compose exec postgres pg_isready -U tomato  # expect "accepting connections"

Ran the first starter zip before? Reset the old tables once (deletes local data):

    docker compose down -v

then start them again. Tables are created automatically when the app starts.

## 4. Start the app

    uv sync

    # Windows PowerShell
    $env:PYTHONPATH="$PWD\src\tomato_ai_platform"
    uv run uvicorn gateway.main:app --reload --port 8000

    # macOS/Linux or Git Bash
    PYTHONPATH="$PWD/src/tomato_ai_platform" uv run uvicorn gateway.main:app --reload --port 8000

With `ALL_IN_ONE=true` this one command runs the gateway, admin UI and workers.

- Health: http://localhost:8000/health
- Admin UI and dashboard: http://localhost:8000/admin (enter your `ADMIN_TOKEN`)

To run everything in containers as separate services instead (admin UI moves to port 8001):

    docker compose up --build

## 5. Test

### 5a. Unit tests (no databases or API keys needed)

    uv run python -m pytest tests/test_unit.py

### 5b. End-to-end with a fake provider (no API keys used)
Stop the app first (Ctrl+C), since this uses port 8000. **The first command deletes local data.**

    docker compose down -v
    docker compose up -d postgres redis
    source .venv/Scripts/activate      # macOS/Linux: source .venv/bin/activate
    bash tests/run_local.sh

Wait about 15 seconds after starting the databases if it cannot connect. It takes about a minute.
Every line should say `PASS`, followed by load-test numbers.

### 5c. Real providers
Start the app (step 4), then in a second terminal create a key:

    curl -X POST http://localhost:8000/api/eval/team
    KEY=paste-the-api_key-here

    ask() { curl -i http://localhost:8000/v1/chat/completions -H "Authorization: Bearer $KEY" "$@"; echo; }

| Check | Command | Expect |
|---|---|---|
| Basic | `ask -d '{"model":"auto","messages":[{"role":"user","content":"Say hi"}]}'` | 200 with a reply |
| Groq down | add `-H "X-Tomato-Chaos: fail-provider=groq"` | 200, Gemini model |
| Gemini down | add `-H "X-Tomato-Chaos: fail-provider=gemini"` | 200, Groq model |
| Streaming | add `"stream":true` to the JSON | `data:` lines ending in `[DONE]` |
| Tools | `ask -d '{"model":"auto","messages":[{"role":"user","content":"Where is order 42?"}],"tools":[{"type":"function","function":{"name":"get_order","parameters":{"type":"object","properties":{"id":{"type":"string"}}}}}]}'` | `tool_calls` in the reply |
| Cache | Send `"What is your refund window?"` twice | second has `x-tomato-cache: hit` |
| PII | Ask it to repeat `my number is 9876543210` | reply shows `[PHONE]`, not the number |

Limits (each needs its own team):

    curl -X POST http://localhost:8000/api/eval/team -H "Content-Type: application/json" -d '{"rpm":2}'
    # third request within a minute returns 429
    curl -X POST http://localhost:8000/api/eval/team -H "Content-Type: application/json" -d '{"budget_inr":0.000001}'
    # second request returns 429

In the admin UI, press **Load** to see traces, then try **Run v1 vs v2** and **Run agent**.

## Common problems
| Problem | Fix |
|---|---|
| Cannot connect to Docker | Open Docker Desktop and wait |
| Port 5432 or 6379 already in use | Stop the other Postgres or Redis on your machine |
| `column ... does not exist` | `docker compose down -v`, then start again |
| 502 `All providers failed` | Read the message: usually a wrong key, model name or rate limit |
| `x-tomato-cache: skip` | Check the Gemini key, or the request had tools, PII or temperature above 0.2 |

To pause the databases and keep your data, use `docker compose stop` (and `docker compose start` to resume).
`docker compose down` removes the containers, so you start with an empty database.