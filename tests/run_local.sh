#!/usr/bin/env bash
# Full stack against the fake provider. Needs DATABASE_URL and REDIS_URL pointing at empty test stores.
cd "$(dirname "$0")/.."
export GEMINI_API_KEY=x GROQ_API_KEY=x GEMINI_BASE_URL=http://127.0.0.1:9001/gemini GROQ_BASE_URL=http://127.0.0.1:9001/groq \
  EVAL_MODE=true ALL_IN_ONE=true ADMIN_TOKEN=test-admin EVAL_DELAY=0 UPSTREAM_TIMEOUT=8 GATEWAY_URL=http://127.0.0.1:8000 AGENT_API_KEY=
uvicorn tests.mock_provider:app --port 9001 --log-level warning & M=$!
uvicorn gateway.main:app --port 8000 --log-level warning & G=$!
trap 'kill $M $G' EXIT
sleep 5
python -m tests.e2e; E=$?
python src/tomato_ai_platform/scripts/loadtest.py http://127.0.0.1:8000 500 50
exit $E
