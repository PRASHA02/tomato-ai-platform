"""Judge test hooks. Mounted on the gateway only when EVAL_MODE=true."""
from fastapi import APIRouter, HTTPException, Request

from common import store
from gateway.limits import issue_key
from gateway.providers import PROVIDERS

router = APIRouter(prefix="/api/eval")


@router.get("/providers")
async def providers():
    return {"providers": list(PROVIDERS)}


@router.post("/team")
async def create_team(request: Request):
    try:
        body = await request.json() if await request.body() else {}

        def pick(name, default):
            return default if body.get(name) is None else body[name]

        values = (int(pick("rpm", 60)), float(pick("budget_inr", 1000)), [str(t) for t in pick("blocked_topics", [])])
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(400, "Invalid body")
    team_id = await store.db.fetchval(
        "INSERT INTO teams (name, rpm, budget_inr, blocked_topics) VALUES ('eval',$1,$2,$3) RETURNING id", *values)
    return {"api_key": await issue_key(team_id)}
