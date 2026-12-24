"""The model chain against a fake provider: no network."""
import asyncio

import pytest

from agent.model import Chain, ModelFailed, refusal, seconds
from agent.registry import Registry

RECORD = Registry().agents["outreach"]
GOOD = {"choices": [{"message": {"content": '{"openings": []}'}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0.001}}
HTTP = {402: (402, '{"error": {"message": "no credit"}}', {}),
        429: (429, '{"error": {"message": "Rate limit reached, tokens per minute"}}', {"retry-after": "7"}),
        "day": (429, '{"error": {"message": "requests per day (RPD) reached. Please try again in 14m24s"}}', {})}


def chain(tmp_path, monkeypatch, behaviour, graded=False):
    for k in ("READER_API_KEY", "READER_FALLBACK_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(k, "test")
    monkeypatch.setenv("MODEL_PROFILE", "graded" if graded else "")
    asked = []

    def post(lane, *_a):
        asked.append(lane)
        b = behaviour.get(lane, behaviour.get("*"))
        if b == "timeout":
            e = ModelFailed("TimeoutError")
            e.down_s = 60
            raise e
        if b in HTTP:
            raise refusal(*HTTP[b])
        return GOOD, {}
    return Chain(str(tmp_path / "q.sqlite3"), patience=0.2, post=post), asked


def ask(c):
    async def go():
        return [x async for x in c.ask(RECORD, [{"role": "user", "content": "hi"}], {})]
    return asyncio.run(go())


@pytest.mark.parametrize("fault", [402, 429, "day", "timeout"])
def test_falls_back_and_lets_the_lane_rest(tmp_path, monkeypatch, fault):
    c, asked = chain(tmp_path, monkeypatch, {"gpt-oss-120b": fault})
    assert ask(c)[-1][0] == {"openings": []}
    ask(c)
    assert asked == ["gpt-oss-120b", "gpt-oss-20b", "gpt-oss-20b"]


def test_order_and_no_paid_model_unless_graded(tmp_path, monkeypatch):
    c, asked = chain(tmp_path, monkeypatch, {"*": 402})
    with pytest.raises(ModelFailed):
        ask(c)
    assert asked == ["gpt-oss-120b", "gpt-oss-20b", "gemini-flash", "nemotron-free", "glm-free", "intellect-free"]
    c, asked = chain(tmp_path / "2", monkeypatch, {"*": 402, "haiku-paid": "ok"}, graded=True)
    call = ask(c)[-1][1]
    assert asked[-1] == "haiku-paid" and call["cost_usd"] == 0.001


def test_free_calls_cost_zero_with_a_note(tmp_path, monkeypatch):
    c, _asked = chain(tmp_path, monkeypatch, {})
    call = ask(c)[0][1]
    assert call["cost_usd"] == 0.0 and call["price_note"] == "free tier"


def test_day_limit_is_respected_without_asking(tmp_path, monkeypatch):
    c, asked = chain(tmp_path, monkeypatch, {})
    c.quota.reported("gpt-oss-120b", 0)
    ask(c)
    assert asked == ["gpt-oss-20b"]


def test_minute_limit_moves_to_the_next_lane(tmp_path, monkeypatch):
    c, asked = chain(tmp_path, monkeypatch, {})
    c.quota.start("gpt-oss-120b", 7500)
    ask(c)
    assert asked == ["gpt-oss-20b"]


def test_seconds():
    assert seconds("14m24s") == 864 and seconds("7") == 7 and seconds("997ms") == 0.997
