"""PII redaction (English and Hindi digits), blocked topics, JSON-schema validation."""
import json
import re

import jsonschema
from fastapi import HTTPException

DEVANAGARI = str.maketrans("०१२३४५६७८९", "0123456789")
# order matters: email and Aadhaar before phone
PII = [
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b", re.A)),
    ("PAN", re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}[0-9]{4}[A-Za-z](?![A-Za-z0-9])")),
    ("AADHAAR", re.compile(r"(?<![0-9+])[0-9]{4}[\s.-]?[0-9]{4}[\s.-]?[0-9]{4}(?![0-9])")),
    ("PHONE", re.compile(r"(?<![0-9])(?:0[0-9]{2,4}[\s-][0-9]{6,8}|[6-9][0-9][\s-][0-9]{4}[\s-][0-9]{4})(?![0-9])")),
    # 10 digits written as 5+5, 3+3+4 or 4+3+3, with optional +91 and brackets
    ("PHONE", re.compile(r"(?<![0-9])(?:\(?\+?91\)?[\s.-]?|0)?\(?[6-9](?:[0-9]{4}\)?[\s.-]?[0-9]{5}"
                         r"|[0-9]{2}\)?[\s.-]?[0-9]{3}[\s.-]?[0-9]{4}"
                         r"|[0-9]{3}\)?[\s.-]?[0-9]{3}[\s.-]?[0-9]{3})(?![0-9])")),
]
HINDI_NAME = re.compile(r"(मेरा नाम\s+)([\u0900-\u0963]+(?:\s+(?!है|हैं)[\u0900-\u0963]+)?)")


def redact(text: str) -> str:
    for label, pattern in PII:
        # translation is one char to one char, so match positions line up
        for m in reversed(list(pattern.finditer(text.translate(DEVANAGARI)))):
            text = text[:m.start()] + f"[{label}]" + text[m.end():]
    return HINDI_NAME.sub(r"\1[NAME]", text)


def _clean(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        # leave ids and image urls untouched
        return {k: v if k in ("id", "tool_call_id", "image_url", "extra_content") else _clean(v)
                for k, v in value.items()}
    return value


def text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""


def apply(messages: list, blocked_topics: list[str]) -> list:
    text = " ".join(text_of(m) for m in messages if m.get("role") == "user").lower()
    for topic in blocked_topics:
        # whole words only (plurals allowed), so "ass" does not block "classic"
        word = re.escape(topic.strip().lower())
        if word and re.search(rf"(?<!\w){word}(?:s|es)?(?!\w)", text):
            raise HTTPException(400, f"Request blocked by topic policy: {topic}")
    return _clean(messages)


def wanted_schema(body: dict) -> dict | None:
    fmt = body.get("response_format") or {}
    if fmt.get("type") == "json_schema":
        return (fmt.get("json_schema") or {}).get("schema") or {}
    if fmt.get("type") == "json_object":
        return {"type": "object"}
    return None


def check_json(content: str, schema: dict) -> tuple[str, str | None]:
    """Returns (cleaned content, error or None)."""
    text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", content or "")
    try:
        jsonschema.validate(json.loads(text), schema)
    except (ValueError, jsonschema.ValidationError) as e:
        return text, str(getattr(e, "message", e))[:300]
    except jsonschema.SchemaError as e:
        raise HTTPException(400, f"Invalid JSON schema: {e.message}")
    return text, None
