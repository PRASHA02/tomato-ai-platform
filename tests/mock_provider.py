"""Fake OpenAI-compatible provider for tests and load tests. No API keys needed."""
import asyncio
import hashlib
import json
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
DELAY = float(os.getenv("MOCK_DELAY", "0"))
DOWN: set[str] = set()


@app.post("/down/{p}")
async def down(p: str, up: bool = False):
    DOWN.discard(p) if up else DOWN.add(p)


@app.post("/{p}/embeddings")
async def embeddings(p: str, req: Request):
    text = (await req.json())["input"].lower().rstrip("?.! ")
    seed = hashlib.sha256(text.encode()).digest()
    return {"data": [{"embedding": [seed[i % 32] - 128 for i in range(768)]}]}


@app.post("/{p}/chat/completions")
async def chat(p: str, req: Request):
    b = await req.json()
    if p in DOWN:
        return JSONResponse({"error": "down"}, 503)
    said = str(b["messages"][-1].get("content"))
    if p == "groq" and "BADREPLY" in said:
        return JSONResponse({"oops": 1})  # a 200 that is not a chat completion
    if p == "groq" and "STALL" in said:
        await asyncio.sleep(30)
    await asyncio.sleep(DELAY)
    last = b["messages"][-1]
    text = f"{p} says: {last.get('content')}"
    message = {"role": "assistant", "content": text}
    reason = "stop"
    if "BADJSON" in json.dumps(b["messages"]):
        fixed = "That JSON is invalid" in str(last.get("content"))
        message["content"] = '{"ok": true}' if fixed else "not json"
    if b.get("tools") and last["role"] == "user":
        message = {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call_1", "type": "function",
            "function": {"name": "get_order", "arguments": '{"order_id": "TOM-1001"}'}}]}
        reason = "tool_calls"
    usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    base = {"id": "x", "created": 0, "model": b["model"]}
    if not b.get("stream"):
        return base | {"choices": [{"index": 0, "message": message, "finish_reason": reason}], "usage": usage}

    async def gen():
        delta = {k: v for k, v in message.items() if v is not None}
        yield f"data: {json.dumps(base | {'choices': [{'delta': delta, 'finish_reason': None}]})}\n\n"
        yield f"data: {json.dumps(base | {'choices': [{'delta': {}, 'finish_reason': reason}]})}\n\n"
        yield f"data: {json.dumps(base | {'choices': [], 'usage': usage})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")
