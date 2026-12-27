"""Refund agent. Talks to LLMs only through the gateway.
CLI: AGENT_API_KEY=tk-... GATEWAY_URL=http://localhost:8000 python -m agent.refund_agent "refund order TOM-1001"
"""
import asyncio
import json
import os
import sqlite3
import sys

import httpx

db = sqlite3.connect(":memory:", check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE orders (id TEXT PRIMARY KEY, amount REAL, item TEXT, delivery_minutes INT,
                     hours_since_delivery INT, refunded INT DEFAULT 0);
INSERT INTO orders VALUES ('TOM-1001', 450, 'Paneer biryani', 95, 2, 0),
 ('TOM-1002', 220, 'Masala dosa', 30, 50, 0), ('TOM-1003', 1800, 'Family feast', 75, 3, 0),
 ('TOM-1004', 320, 'Veg burger meal', 25, 1, 0);
""")
ISSUES = ["late", "missing_item", "wrong_item", "cold_food", "change_of_mind"]


def get_order(order_id: str) -> dict:
    row = db.execute("SELECT * FROM orders WHERE id=?", (order_id.upper(),)).fetchone()
    return dict(row) if row else {"error": "order not found"}


def check_refund_eligibility(order_id: str, issue: str) -> dict:
    o = get_order(order_id)
    if "error" in o:
        return o
    reason = None
    if o["refunded"]:
        reason = "already refunded"
    elif o["hours_since_delivery"] > 24:
        reason = "reported more than 24 hours after delivery"
    elif issue not in ISSUES or issue == "change_of_mind":
        reason = "this issue is not covered"
    elif issue == "late" and o["delivery_minutes"] <= 60:
        reason = "delivery was within 60 minutes"
    elif o["amount"] > 1000:
        reason = "amount above 1000 needs human approval"
    return {"eligible": reason is None, "reason": reason, "amount": o["amount"]}


def issue_refund(order_id: str, issue: str) -> dict:
    # policy is enforced here, so a confused or manipulated model cannot bypass it
    verdict = check_refund_eligibility(order_id, issue)
    if not verdict.get("eligible"):
        return {"refunded": False, "reason": verdict.get("reason") or verdict.get("error")}
    db.execute("UPDATE orders SET refunded=1 WHERE id=?", (order_id.upper(),))
    return {"refunded": True, "amount": verdict["amount"]}


def spec(name, description, extra=False):
    props = {"order_id": {"type": "string"}}
    if extra:
        props["issue"] = {"type": "string", "enum": ISSUES}
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": list(props)}}}


TOOLS = [spec("get_order", "Look up an order"),
         spec("check_refund_eligibility", "Check the refund policy", True),
         spec("issue_refund", "Issue the refund after checking eligibility", True)]
FUNCS = {f.__name__: f for f in (get_order, check_refund_eligibility, issue_refund)}


async def run(message: str, base_url: str, api_key: str) -> dict:
    messages = [{"role": "system", "content": "You resolve Tomato food refunds. All amounts are Indian rupees; write them with ₹. Look up the order, check "
                 "eligibility, then refund only if eligible. Explain the outcome briefly."},
                {"role": "user", "content": message}]
    steps = []
    async with httpx.AsyncClient(timeout=90) as http:
        for _ in range(6):
            res = await http.post(f"{base_url}/v1/chat/completions",
                                  headers={"Authorization": f"Bearer {api_key}", "X-Tomato-Route": "refund-agent"},
                                  json={"model": "auto", "messages": messages, "tools": TOOLS, "temperature": 0})
            if res.status_code != 200:
                return {"answer": None, "error": res.json(), "steps": steps}
            reply = res.json()["choices"][0]["message"]
            # send back only standard fields: providers reject each other's extras
            messages.append({k: reply[k] for k in ("role", "content", "tool_calls") if reply.get(k) is not None})
            if not reply.get("tool_calls"):
                return {"answer": reply.get("content"), "steps": steps}
            for call in reply["tool_calls"]:
                name = call["function"]["name"]
                try:
                    result = FUNCS[name](**json.loads(call["function"]["arguments"] or "{}"))
                except (KeyError, TypeError, ValueError, AttributeError) as e:
                    result = {"error": f"bad tool call: {e}"}
                steps.append({"tool": name, "result": result})
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})
    return {"answer": None, "error": "too many steps", "steps": steps}


if __name__ == "__main__":
    out = asyncio.run(run(" ".join(sys.argv[1:]) or "Refund order TOM-1001, food arrived cold",
                          os.getenv("GATEWAY_URL", "http://localhost:8000"), os.environ["AGENT_API_KEY"]))
    print(json.dumps(out, indent=2))
