"""Prompt registry lookup. Promotion deletes the Redis copy, so it applies without a deploy."""
import json
import re

from fastapi import HTTPException

from common import store
from common.store import r


def render(template: str, variables: dict) -> str:
    missing = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", template)) - set(variables)
    if missing:
        raise HTTPException(400, f"Missing prompt variables: {', '.join(sorted(missing))}")
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(variables[m.group(1)]), template)


async def active(name: str) -> dict:
    if cached := await r.get(f"prompt:{name}"):
        return json.loads(cached)
    row = await store.db.fetchrow("SELECT version, template FROM prompts WHERE name=$1 AND is_active", name)
    if not row:
        raise HTTPException(404, f"No live prompt named {name}")
    await r.set(f"prompt:{name}", json.dumps(dict(row)), ex=30)
    return dict(row)
