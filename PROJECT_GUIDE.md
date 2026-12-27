# What this project does (in simple words)

Tomato has many teams using AI. Instead of each team calling Groq or Gemini directly, they all call
**one API: yours**. Yours controls cost, safety and reliability.

## What happens to one question
1. A team sends a question with its API key.
2. The key is checked, then the team's requests-per-minute and budget.
3. Phone, email, Aadhaar and PAN are hidden. Blocked topics are refused.
4. If a nearly identical question was answered recently, the saved answer is returned (cache).
5. Otherwise a model is picked by the team's rule: cheapest, fastest or best quality.
6. If that model fails or is too slow, another one is tried (fallback).
7. The answer goes back. The cost is added to the team's spend.
8. A log (trace) is put in a queue. A background worker saves it to the database.

## The parts
| Folder (in src/tomato_ai_platform) | Job |
|---|---|
| gateway/ | Steps 1 to 7 |
| control_plane/ | Admin API: teams, keys, prompts, evals, judge test hooks |
| workers/ | Saves traces, runs evals and shadow tests |
| agent/ | Refund bot with 3 tools on a mock orders table |
| mcp_server/ | Lets an AI assistant ask "which team spent the most?" |
| ui/ | The admin web page (React) |
| db/ | Database tables |

Postgres (Neon) keeps permanent data. Redis (Upstash) keeps counters, limits and queues.

## Words you may be asked about
- **Token:** a small piece of text. Providers charge per token.
- **Streaming:** the answer arrives piece by piece.
- **Tool call:** the model asks your code to run a function, such as get_order.
- **Circuit breaker:** stop calling a provider that keeps failing, and try it again later.
- **Semantic cache:** reuse an answer when a new question means the same thing.
- **Prompt registry:** saved versions of instructions; one is "live".
- **Eval:** a test that scores prompt versions and models.
- **p95 latency:** 95 of 100 requests were faster than this.

## The four walkthrough questions
**1. Where does the hot path end?**
"At the Redis queue. The gateway adds the trace to a Redis Stream and replies. A worker writes it to
Postgres later, so trace writes don't slow the request."

**2. How does the circuit breaker open and close?**
"Three failures in 30 seconds open it, and that provider is skipped for 30 seconds. Then one test
request is let through. Success closes it; failure opens it again."

**3. How do you stop the cache serving a wrong answer?**
"Each team has its own cache. History, settings, numbers, order IDs and words like 'not' must match
exactly. The last question must be at least 0.95 similar. Entries expire. Tool requests, masked
personal data and high temperature are never cached. A one-word change could still slip through."

**4. What breaks first at 10x traffic?**
"Provider rate limits, then the embedding call used by the cache, then the single process on free
hosting, then Postgres. I would add gateway copies, run workers separately and move traces elsewhere."

## Demo in 5 minutes
1. Agent tab: refund TOM-1001 and point out the tool steps.
2. Dashboard: show the trace, cost and latency.
3. Terminal: send a request with `X-Tomato-Chaos: fail-provider=groq`; Gemini answers.
4. Prompts: promote a version. No deployment needed.
5. Evals: compare v1 and v2 on accuracy, speed and cost.

## Be honest about
Blocked topics match exact words. Hindi detection is basic. Eval accuracy is keyword matching.
On free hosting everything runs in one process.
