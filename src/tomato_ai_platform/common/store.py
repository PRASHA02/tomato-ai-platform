import json
import re
from pathlib import Path

import asyncpg
import redis.asyncio as redis

from common.config import settings

db: asyncpg.Pool = None
r = redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=75)
SCHEMA = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


async def _init(con):
    await con.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def connect():
    """Open the pool and create any missing tables."""
    global db
    if db:
        return
    # Neon adds channel_binding, which asyncpg does not understand
    url = re.sub(r"[?&]channel_binding=\w+", "", settings.database_url)
    # statement_cache_size=0 keeps hosted poolers (Supabase, Neon) happy
    db = await asyncpg.create_pool(url, min_size=1, max_size=20, statement_cache_size=0, init=_init)
    async with db.acquire() as con, con.transaction():
        await con.execute("SELECT pg_advisory_xact_lock(727274)")
        await con.execute(SCHEMA.read_text())


async def close():
    global db
    if db:
        await db.close()
        db = None
    await r.aclose()
