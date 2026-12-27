from datetime import date

from common.config import settings

PROVIDERS = {
    "gemini": {"base_url": settings.gemini_base_url, "key": settings.gemini_api_key},
    "groq": {"base_url": settings.groq_base_url, "key": settings.groq_api_key},
}

# usd_in / usd_out are per 1M tokens. Groq checked Dec 2026; re-check Gemini before submitting.
# latency and quality are relative ranks used only for routing; tune after your evals.
MODELS = [
    {"provider": "groq", "model": "openai/gpt-oss-20b", "usd_in": 0.17, "usd_out": 0.36, "latency": 1, "quality": 1},
    {"provider": "groq", "model": "openai/gpt-oss-120b", "usd_in": 0.33, "usd_out": 0.71, "latency": 2, "quality": 3},
    {"provider": "gemini", "model": "gemini-3.5-flash-lite", "usd_in": 0.30, "usd_out": 2.50, "latency": 3, "quality": 2},
    {"provider": "gemini", "model": "gemini-3.8-flash", "usd_in": 0.75, "usd_out": 3.75, "from_2027": (1.50, 7.50), "latency": 4, "quality": 4},
]

SORT = {
    "cheapest": lambda m: m["usd_in"] + m["usd_out"],
    "fastest": lambda m: m["latency"],
    "best_quality": lambda m: -m["quality"],
}


def candidates(model: str, policy: str, measured: dict | None = None) -> list[dict]:
    """Requested model first, then one per provider in policy order, then the rest as spares."""
    measured = measured or {}
    if model in SORT:
        policy = model
    if policy == "fastest" and all(m["model"] in measured for m in MODELS):
        ranked = sorted(MODELS, key=lambda m: float(measured[m["model"]]))
    else:
        ranked = sorted(MODELS, key=SORT.get(policy, SORT["cheapest"]))
    chosen = [m for m in MODELS if m["model"] == model]
    seen = {m["provider"] for m in chosen}
    for m in ranked:
        if m["provider"] not in seen:
            chosen.append(m)
            seen.add(m["provider"])
    return chosen + [m for m in ranked if m not in chosen]


def cost_inr(m: dict, prompt_tokens: int, completion_tokens: int) -> float:
    usd_in, usd_out = m["usd_in"], m["usd_out"]
    if "from_2027" in m and date.today() >= date(2027, 1, 1):
        usd_in, usd_out = m["from_2027"]
    return (prompt_tokens * usd_in + completion_tokens * usd_out) / 1e6 * settings.usd_inr
