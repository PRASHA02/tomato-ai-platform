"""Consumes the trace, eval and shadow streams. Run: python -m workers.runner"""
import asyncio
import logging
import os
import socket

from redis.exceptions import ResponseError

from common import store
from workers import eval_runner, shadow, trace_consumer

log = logging.getLogger("workers")


async def consume(stream: str, handle, count: int):
    name = f"{socket.gethostname()}-{os.getpid()}"
    cursor = "0"  # first retry anything this consumer left unacked
    ready = False  # create the group once, not on every poll (hosted Redis bills each command)
    while True:
        try:
            if not ready:
                try:
                    await store.r.xgroup_create(stream, "workers", id="0", mkstream=True)
                except ResponseError as e:
                    if "BUSYGROUP" not in str(e):
                        raise
                ready = True
            res = await store.r.xreadgroup("workers", name, {stream: cursor}, count=count, block=60_000)
            entries = res[0][1] if res else []
            if not entries:
                cursor = ">"
                # pick up work abandoned by a crashed consumer
                claimed = await store.r.xautoclaim(stream, "workers", name, min_idle_time=600_000, count=count)
                entries = claimed[1]
                if not entries:
                    continue
            await handle([f["data"] for _, f in entries if f])
            await store.r.xack(stream, "workers", *[i for i, _ in entries])
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("%s consumer error", stream)
            ready = False
            cursor = "0"
            await asyncio.sleep(2)


def all_consumers():
    return [consume("traces", trace_consumer.handle, 100), consume("evals", eval_runner.handle, 1),
            consume("shadow", shadow.handle, 5), seed()]


async def seed():
    """Demo prompt versions and eval dataset, inserted once."""
    import json
    from pathlib import Path
    cases = json.loads((Path(__file__).parent.parent / "evals" / "refunds.json").read_text())
    await store.db.execute("INSERT INTO datasets VALUES ('refunds',$1) ON CONFLICT DO NOTHING", cases)
    v1 = "You are Tomato's support bot. Answer refund questions briefly."
    v2 = ("You are Tomato's refund assistant. Policy: refunds apply to late (over 60 minutes), missing, wrong or "
          "cold items reported within 24 hours of delivery. No refunds for change of mind or reports after 24 hours. "
          "Refunds above 1000 rupees need human approval. Start yes/no answers with YES or NO.")
    for version, template in ((1, v1), (2, v2)):
        await store.db.execute(
            "INSERT INTO prompts (name, version, template, is_active) VALUES ('refund-policy',$1,$2,$3) "
            "ON CONFLICT DO NOTHING", version, template, version == 1)


async def main():
    await store.connect()
    await asyncio.gather(*all_consumers())


if __name__ == "__main__":
    asyncio.run(main())
