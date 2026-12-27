import hashlib
import json
import secrets
import time

from fastapi import HTTPException

from common import store
from common.store import r


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def issue_key(team_id: int) -> str:
    key = "tk-" + secrets.token_urlsafe(24)
    await store.db.execute("INSERT INTO api_keys (key_hash, team_id) VALUES ($1,$2)", hash_key(key), team_id)
    return key


async def authenticate(header: str | None) -> dict:
    if not header or not header.startswith("Bearer "):
        raise HTTPException(401, "Missing API key")
    h = hash_key(header[7:])
    if cached := await r.get(f"key:{h}"):
        return json.loads(cached) | {"key_hash": h}
    row = await store.db.fetchrow(
        "SELECT t.* FROM api_keys k JOIN teams t ON t.id=k.team_id WHERE k.key_hash=$1", h)
    if not row:
        raise HTTPException(401, "Invalid API key")
    team = dict(row)
    await r.set(f"key:{h}", json.dumps(team), ex=30)
    return team | {"key_hash": h}


async def enforce(team: dict):
    now = time.time()
    k = f"rpm:{team['key_hash']}:{int(now // 60)}"
    n = await r.incr(k)
    if n == 1:
        await r.expire(k, 60)
    if n > team["rpm"]:
        raise HTTPException(429, "Rate limit exceeded (requests per minute)",
                            headers={"Retry-After": str(60 - int(now % 60))})
    spent = await r.hgetall(f"spend:{team['id']}")
    if float(spent.get("inr", 0)) >= team["budget_inr"]:
        raise HTTPException(429, "Team rupee budget exhausted")
    if int(spent.get("tokens", 0)) >= team["token_budget"]:
        raise HTTPException(429, "Team token budget exhausted")


async def charge(team_id: int, inr: float, tokens: int):
    await r.hincrbyfloat(f"spend:{team_id}", "inr", inr)
    await r.hincrby(f"spend:{team_id}", "tokens", tokens)
