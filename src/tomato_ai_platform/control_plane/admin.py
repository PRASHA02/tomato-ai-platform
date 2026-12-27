"""Control plane API: teams, keys, budgets, policies, prompts, evals, stats."""
import json
import secrets
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from common import store
from common.config import settings
from gateway.limits import issue_key

router = APIRouter()
UI = Path(__file__).resolve().parent.parent / "ui"
Policy = Literal["cheapest", "fastest", "best_quality"]


def admin(x_admin_token: str = Header("")):
    if not settings.admin_token or not secrets.compare_digest(x_admin_token.encode(), settings.admin_token.encode()):
        raise HTTPException(401, "Bad admin token")


api = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])


class Team(BaseModel):
    name: str
    rpm: int = Field(60, ge=0)
    budget_inr: float = Field(1000, ge=0)
    token_budget: int = Field(10_000_000, ge=0)
    policy: Policy = "cheapest"
    route_policies: dict[str, Policy] = {}
    blocked_topics: list[str] = []
    cache_threshold: float = Field(0.95, ge=0, le=1)
    cache_ttl: int = Field(3600, ge=1)
    shadow_model: str | None = None
    ab_model: str | None = None
    ab_percent: int = Field(0, ge=0, le=100)


async def forget_keys(team_id: int):
    for row in await store.db.fetch("SELECT key_hash FROM api_keys WHERE team_id=$1", team_id):
        await store.r.delete(f"key:{row['key_hash']}")


@api.get("/teams")
async def teams():
    out = []
    for row in await store.db.fetch("SELECT * FROM teams ORDER BY id DESC LIMIT 100"):
        spent = await store.r.hgetall(f"spend:{row['id']}")
        out.append(dict(row) | {"spent_inr": float(spent.get("inr", 0)), "spent_tokens": int(spent.get("tokens", 0))})
    return out


@api.post("/teams")
async def create_team(team: Team):
    data = team.model_dump()
    cols = ",".join(data)
    marks = ",".join(f"${i + 1}" for i in range(len(data)))
    team_id = await store.db.fetchval(f"INSERT INTO teams ({cols}) VALUES ({marks}) RETURNING id", *data.values())
    return {"id": team_id, "api_key": await issue_key(team_id)}


@api.put("/teams/{team_id}")
async def update_team(team_id: int, team: Team):
    data = team.model_dump()
    sets = ",".join(f"{c}=${i + 2}" for i, c in enumerate(data))
    if await store.db.execute(f"UPDATE teams SET {sets} WHERE id=$1", team_id, *data.values()) == "UPDATE 0":
        raise HTTPException(404, "No such team")
    await forget_keys(team_id)
    return {"ok": True}


@api.post("/teams/{team_id}/keys")
async def new_key(team_id: int):
    return {"api_key": await issue_key(team_id)}


@api.delete("/teams/{team_id}/keys")
async def revoke_keys(team_id: int):
    await forget_keys(team_id)
    await store.db.execute("DELETE FROM api_keys WHERE team_id=$1", team_id)
    return {"ok": True}


class Prompt(BaseModel):
    name: str
    template: str


class Promote(BaseModel):
    version: int


@api.get("/prompts")
async def list_prompts():
    rows = await store.db.fetch("SELECT name, version, template, is_active FROM prompts ORDER BY name, version")
    return [dict(x) for x in rows]


@api.post("/prompts")
async def add_prompt(p: Prompt):
    version = await store.db.fetchval(
        "INSERT INTO prompts (name, version, template) SELECT $1, coalesce(max(version),0)+1, $2 "
        "FROM prompts WHERE name=$1 RETURNING version", p.name, p.template)
    return {"version": version}


@api.post("/prompts/{name}/promote")
async def promote(name: str, p: Promote):
    if not await store.db.fetchval("SELECT 1 FROM prompts WHERE name=$1 AND version=$2", name, p.version):
        raise HTTPException(404, "No such version")
    await store.db.execute("UPDATE prompts SET is_active = (version=$2) WHERE name=$1", name, p.version)
    await store.r.delete(f"prompt:{name}")
    return {"live": p.version}


class Dataset(BaseModel):
    name: str
    cases: list[dict]  # {"input": "...", "expected": ["substring", ...]}


@api.post("/datasets")
async def add_dataset(d: Dataset):
    await store.db.execute("INSERT INTO datasets VALUES ($1,$2) ON CONFLICT (name) DO UPDATE SET cases=$2",
                           d.name, d.cases)
    return {"ok": True}


@api.get("/datasets")
async def list_datasets():
    return await rows("SELECT name, cases FROM datasets ORDER BY name")


class Run(BaseModel):
    prompt_name: str = "refund-policy"
    dataset: str = "refunds"
    versions: list[int] = [1, 2]
    models: list[str] = ["openai/gpt-oss-20b", "gemini-3.5-flash-lite"]


@api.post("/evals")
async def start_eval(run: Run):
    run_id = await store.db.fetchval(
        "INSERT INTO eval_runs (prompt_name, dataset, versions, models) VALUES ($1,$2,$3,$4) RETURNING id",
        run.prompt_name, run.dataset, run.versions, run.models)
    await store.r.xadd("evals", {"data": json.dumps({"id": run_id})})
    return {"id": run_id}


@api.get("/evals")
async def evals():
    rows = await store.db.fetch("SELECT * FROM eval_runs ORDER BY id DESC LIMIT 20")
    return [dict(x) | {"created_at": x["created_at"].isoformat()} for x in rows]


async def rows(sql: str, *args) -> list[dict]:
    return [{k: v.isoformat() if hasattr(v, "isoformat") else v for k, v in dict(x).items()}
            for x in await store.db.fetch(sql, *args)]


METRICS = """count(*) AS requests,
 round((percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms))::numeric)::int AS p50_ms,
 round((percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms))::numeric)::int AS p95_ms,
 round(avg((status >= 500)::int)::numeric, 4)::float8 AS error_rate,
 round(avg(CASE cache_status WHEN 'hit' THEN 1 WHEN 'miss' THEN 0 END)::numeric, 4)::float8 AS cache_hit_rate,
 round(avg(fallback_used::int)::numeric, 4)::float8 AS fallback_rate,
 round(sum(cost_inr)::numeric, 6)::float8 AS spend_inr"""


@api.get("/stats")
async def stats(hours: int = 24):
    where = "FROM traces WHERE created_at > now() - make_interval(hours => $1)"
    return {
        "overall": (await rows(f"SELECT {METRICS} {where}", hours))[0],
        "by_team": await rows(f"SELECT team_id, {METRICS} {where} GROUP BY team_id ORDER BY spend_inr DESC", hours),
        "ab": await rows(f"SELECT team_id, variant, model, {METRICS} {where} AND variant IS NOT NULL "
                         "GROUP BY team_id, variant, model ORDER BY 1,2", hours),
        "recent": await rows(f"SELECT created_at, team_id, route, provider, model, prompt_tokens, completion_tokens, "
                             f"cost_inr, latency_ms, cache_status, fallback_used, status, prompt_ref, preview, error "
                             f"{where} ORDER BY created_at DESC LIMIT 30", hours),
    }


@api.get("/spend")
async def spend(days_ago: int = 1):
    """Spend per team for one calendar day in IST."""
    return await rows(
        "SELECT t.team_id, max(m.name) AS team, round(sum(t.cost_inr)::numeric,6)::float8 AS spend_inr, "
        "count(*) AS requests FROM traces t JOIN teams m ON m.id=t.team_id "
        "WHERE (t.created_at AT TIME ZONE 'Asia/Kolkata')::date = (now() AT TIME ZONE 'Asia/Kolkata')::date - $1::int "
        "GROUP BY t.team_id ORDER BY spend_inr DESC", days_ago)


@api.get("/shadow")
async def shadow():
    return {
        "summary": await rows(
            "SELECT primary_model, shadow_model, count(*) AS samples, count(error) AS errors, "
            "avg(primary_latency_ms)::int AS primary_ms, avg(shadow_latency_ms)::int AS shadow_ms, "
            "sum(primary_cost) AS primary_inr, sum(shadow_cost) AS shadow_inr, avg(similarity) AS text_similarity "
            "FROM shadow_results GROUP BY 1,2"),
        "recent": await rows("SELECT * FROM shadow_results ORDER BY created_at DESC LIMIT 10"),
    }


class Ask(BaseModel):
    message: str


@api.post("/agent")
async def run_agent(a: Ask):
    from agent.refund_agent import run
    key = settings.agent_api_key or await store.r.get("agent:key")
    if not key:
        team_id = await store.db.fetchval(
            "INSERT INTO teams (name, rpm) VALUES ('refund-agent', 60) RETURNING id")
        key = await issue_key(team_id)
        await store.r.set("agent:key", key)
    return await run(a.message, settings.gateway_url, key)


router.include_router(api)


@router.get("/admin")
async def admin_page():
    return FileResponse(UI / "index.html")


@router.get("/ui/{name}")
async def ui_file(name: str):
    if name not in ("app.js", "styles.css"):
        raise HTTPException(404, "Not found")
    return FileResponse(UI / name)
