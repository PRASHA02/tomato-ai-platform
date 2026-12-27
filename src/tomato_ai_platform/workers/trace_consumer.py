"""Redis Stream -> Postgres. Run all workers with: python -m workers.runner"""
from common import store

COLS = ["id", "team_id", "route", "provider", "model", "prompt_tokens", "completion_tokens", "cost_inr",
        "latency_ms", "overhead_ms", "cache_status", "cache_hit", "fallback_used", "variant", "prompt_ref",
        "status", "error", "preview"]
SQL = (f"INSERT INTO traces ({','.join(COLS)}) "
       f"SELECT {','.join(COLS)} FROM json_populate_record(NULL::traces, $1::text::json) ON CONFLICT DO NOTHING")


async def handle(entries: list[str]):
    await store.db.executemany(SQL, [(e,) for e in entries])
