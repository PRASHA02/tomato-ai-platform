# Architecture

```mermaid
flowchart LR
  C[Teams / refund agent] --> G[Gateway]
  G <--> R[(Redis: keys, limits, breaker)]
  G <--> V[(pgvector cache)]
  G --> P[Gemini / Groq]
  G -- XADD --> S[[Redis Streams: traces, evals, shadow]]
  S --> W[Workers]
  W --> DB[(Postgres)]
  A[Control plane + UI] --> DB
  A --> S
```

Code is in `src/tomato_ai_platform/`.

## Fallback
Retries with backoff, then the next model. A broken reply, an error status or no answer within 15 s
(`UPSTREAM_TIMEOUT`) moves on. A stream can switch only before its first chunk reaches the user.

## Data model
teams, api_keys (SHA-256 only), traces, prompts (name, version, is_active), semantic_cache,
datasets, eval_runs, shadow_results. See `db/schema.sql`.

## Where the hot path ends
auth > limits > guardrails > cache > route > provider > charge (Redis) > XADD. No trace is written to
Postgres on the request path. A cache miss does add an embedding call, a vector lookup and, after a
non-streamed response, a cache insert.

## Circuit breaker (per provider, in Redis)
Closed: 3 failures within 30 s open it. Open: skipped for 30 s. Half-open: one probe request.
Success closes it, failure reopens it. 400/422 and chaos requests do not count. If every other route fails, an open provider gets one last-resort attempt.

## Not serving wrong cache answers
Filtered by team. History, system prompt, model, settings, numbers, IDs, negations and a list of answer-changing words (veg, chicken, cold) must match
exactly; only the last question's wording is compared by embedding (threshold 0.95). TTL.
Skipped for tools, temperature > 0.2, redacted input, and chaos. A missing temperature is treated as cacheable.
Residual risk: questions that differ only by a word ("veg" / "chicken") could still score above the
threshold. Raise the threshold or bypass for such routes.

## What breaks first at 10x
1. Provider rate limits, especially free tiers.
2. Embedding latency and quota on every cacheable miss.
3. Single process in the free deployment: split gateway and workers, add replicas.
4. Postgres: trace inserts and dashboard percentile queries; move traces to ClickHouse or partition.
5. Streams are capped at 100k entries, so a long consumer outage drops old traces.

## Trade-offs
- Budgets are checked before and charged after, so concurrent requests can overshoot.
- Spend counters live in Redis; losing Redis resets them (traces keep the history).
- Fixed-minute RPM window allows a burst at the boundary.
- A stream that fails after it has started cannot switch models.
- Schema requests are validated in the gateway and replayed as one SSE chunk when streaming.
- Embedding cost is not charged to teams.
- Team and prompt changes reach the gateway within 30 s at worst (normally at once).
- Eval accuracy is keyword matching; shadow similarity is text overlap, not meaning.
- Hindi PII covers Devanagari digits and the "मेरा नाम" phrase only.
- The mock orders database is in memory and resets on restart.
