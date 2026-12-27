"""50 concurrent streams. Overhead = gateway time before the response starts, provider time excluded.
usage: python scripts/loadtest.py http://localhost:8000 [total] [concurrency]
Set TEMPERATURE=0 to measure the cache path (default 1 skips the cache).
"""
import asyncio
import os
import sys
import time

import httpx


async def main(base, total=500, concurrency=50):
    async with httpx.AsyncClient(timeout=60, limits=httpx.Limits(max_connections=concurrency)) as c:
        key = (await c.post(f"{base}/api/eval/team", json={"rpm": 100000, "budget_inr": 100000})).json()["api_key"]
        gate, overhead, ttfb, errors = asyncio.Semaphore(concurrency), [], [], 0

        async def one(i):
            nonlocal errors
            async with gate:
                t = time.perf_counter()
                body = {"model": "auto", "stream": True, "temperature": float(os.getenv("TEMPERATURE", "1")),
                        "messages": [{"role": "user", "content": f"load {i}"}]}
                async with c.stream("POST", f"{base}/v1/chat/completions", json=body,
                                    headers={"Authorization": f"Bearer {key}"}) as res:
                    if res.status_code != 200:
                        errors += 1
                        return
                    ttfb.append((time.perf_counter() - t) * 1000)
                    overhead.append(int(res.headers["x-tomato-overhead-ms"]))
                    async for _ in res.aiter_bytes():
                        pass

        await asyncio.gather(*(one(i) for i in range(total)))
    pct = lambda xs, p: sorted(xs)[int(len(xs) * p) - 1] if xs else None
    print(f"requests={total} concurrency={concurrency} errors={errors}")
    print(f"gateway overhead ms: p50={pct(overhead, .5)} p95={pct(overhead, .95)}")
    print(f"client time to first byte ms (includes provider): p50={pct(ttfb, .5):.0f} p95={pct(ttfb, .95):.0f}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], *map(int, sys.argv[2:])))
