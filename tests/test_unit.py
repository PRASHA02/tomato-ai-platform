from gateway import cache, guardrails
from gateway.providers import candidates


def test_redaction():
    out = guardrails.redact("call 9876543210 a@b.com ABCDE1234F 1234 5678 9012")
    assert out == "call [PHONE] [EMAIL] [PAN] [AADHAAR]"


def test_hindi_redaction():
    assert guardrails.redact("मेरा नंबर ९८७६५४३२१० है") == "मेरा नंबर [PHONE] है"
    assert guardrails.redact("मेरा नाम राहुल है") == "मेरा नाम [NAME] है"


def body(text):
    return {"model": "auto", "messages": [{"role": "user", "content": text}]}


def test_cache_keeps_ids_and_negations_apart():
    h = lambda t: cache.context_hash(body(t), "cheapest")
    assert h("refund order 41") != h("refund order 42")
    assert h("refund TOM-1001") != h("refund TOM-1002")
    assert h("I can get a refund") != h("I cannot get a refund")
    assert h("what is the refund policy") == h("what's the refund policy?")


def test_cache_skips_unsafe_requests():
    assert cache.eligible(body("hi"), False)
    assert not cache.eligible(body("hi"), True)
    assert not cache.eligible(body("hi") | {"tools": [{}]}, False)
    assert not cache.eligible(body("hi") | {"temperature": 0.7}, False)


def test_routing():
    assert candidates("auto", "best_quality")[0]["model"] == "gemini-3.8-flash"
    assert candidates("auto", "cheapest")[0]["provider"] == "groq"
    assert {m["provider"] for m in candidates("auto", "fastest")[:2]} == {"groq", "gemini"}


def test_schema():
    schema = {"type": "object", "required": ["ok"]}
    assert guardrails.check_json('```json\n{"ok":1}\n```', schema) == ('{"ok":1}', None)
    assert guardrails.check_json("nope", schema)[1]


def test_phone_formats():
    for number in ("987 654 3210", "98765-43210", "+91 98765 43210", "+91 (98765) 43210", "9876.543.210",
                   "919876543210"[2:], "09876543210"):
        out = guardrails.redact(f"call {number} now")
        assert not any(c.isdigit() for c in out), (number, out)
    assert guardrails.redact("order TOM-1001 costs 450") == "order TOM-1001 costs 450"
