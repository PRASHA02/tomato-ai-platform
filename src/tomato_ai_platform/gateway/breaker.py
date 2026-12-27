"""Redis circuit breaker: 3 failures in 30s opens for 30s, then one half-open probe."""
from common.store import r

THRESHOLD, WINDOW, COOLDOWN = 3, 30, 30


async def allow(p: str) -> bool:
    if await r.exists(f"cb:{p}:open"):
        return False
    if await r.exists(f"cb:{p}:tripped"):  # half-open: only one request gets through
        return bool(await r.set(f"cb:{p}:probe", 1, nx=True, ex=COOLDOWN))
    return True


async def success(p: str):
    await r.delete(f"cb:{p}:fails", f"cb:{p}:tripped", f"cb:{p}:probe", f"cb:{p}:open")


async def failure(p: str):
    fails = await r.incr(f"cb:{p}:fails")
    if fails == 1:
        await r.expire(f"cb:{p}:fails", WINDOW)
    if fails >= THRESHOLD or await r.exists(f"cb:{p}:tripped"):
        await r.set(f"cb:{p}:open", 1, ex=COOLDOWN)
        await r.set(f"cb:{p}:tripped", 1, ex=600)
        await r.delete(f"cb:{p}:probe")
