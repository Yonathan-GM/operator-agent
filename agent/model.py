"""One JSON answer from a chain of models with small free limits.

The lanes (provider + model + limits) are in registries/models.json; each agent's record names its
chain: Groq 120b, Groq 20b, Gemini, then free OpenRouter models. Paid lanes are used only with
MODEL_PROFILE=graded. A lane is used only if its minute and day limits have room, so calls spread by
themselves; after a 402, a 429, an error or a timeout the next lane is asked and this one rests. What has been used is in one file for all processes, and
Groq's own headers correct it. A short wait for a minute limit is waited out; if every lane is out,
ModelFailed is raised and the caller defers the work. There is no guessed answer.
"""
import asyncio
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request

from jsonschema import Draft202012Validator

PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", ("GROQ_API_KEY", "READER_API_KEY")),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
               ("GEMINI_API_KEY", "READER_FALLBACK_API_KEY")),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", ("OPENROUTER_API_KEY",)),
}
LANES = os.path.join(os.path.dirname(__file__), "..", "registries", "models.json")
DAY = 86400


class ModelFailed(Exception):
    """No usable answer. down_s: how long this lane is not worth asking."""
    down_s = 0.0
    day_limit = None


def strict(schema: dict) -> dict:
    """The record's schema as strict structured output wants it: no extra fields anywhere, every
    field present (an optional one may be null), and no length limits (we check those ourselves)."""
    s = {k: v for k, v in schema.items() if k not in ("maxLength", "minLength")}
    if s.get("type") == "object" and "properties" in s:
        needed, props = s.get("required", list(s["properties"])), {}
        for name, p in s["properties"].items():
            p = strict(p)
            if name not in needed and "null" not in p.get("type", []):
                p = {"anyOf": [p, {"type": "null"}]}
            props[name] = p
        s.update(properties=props, required=list(props), additionalProperties=False)
    if "items" in s:
        s["items"] = strict(s["items"])
    return s


def seconds(text: str) -> float:
    """'14m24s', '997ms', '1h2m' or '30' in seconds."""
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", text)
    if parts:
        return sum(float(n) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[u] for n, u in parts)
    return float(text) if re.fullmatch(r"\d+(\.\d+)?", text.strip()) else 0.0


class Quota:
    """What each lane has used, shared by every process on this machine."""

    def __init__(self, path: str, lanes: dict):
        self.lanes, self._lock = lanes, threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS used (lane TEXT NOT NULL, at REAL NOT NULL, tokens INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS lane (lane TEXT PRIMARY KEY, down_until REAL NOT NULL DEFAULT 0,
              left_n REAL, left_at REAL);""")

    def _q(self, sql, *args):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def start(self, lane: str, tokens: int) -> int:
        """Reserves the call before it is made, so that parallel calls see it."""
        with self._lock:
            return self._db.execute("INSERT INTO used VALUES (?,?,?)", (lane, time.time(), tokens)).lastrowid

    def finish(self, row: int, tokens: int) -> None:
        self._q("UPDATE used SET tokens=? WHERE rowid=?", tokens, row)

    def reported(self, lane: str, left: float) -> None:
        self._q("INSERT INTO lane (lane, left_n, left_at) VALUES (?,?,?) ON CONFLICT(lane) DO UPDATE SET "
                "left_n=excluded.left_n, left_at=excluded.left_at", lane, left, time.time())

    def down(self, lane: str, for_s: float) -> None:
        self._q("INSERT INTO lane (lane, down_until) VALUES (?,?) ON CONFLICT(lane) DO UPDATE SET "
                "down_until=excluded.down_until", lane, time.time() + for_s)

    def left_today(self, lane: str) -> float | None:
        """Requests left, or None if the daily limit is unknown."""
        limit = self.lanes[lane].get("requests_per_day")
        if not limit:
            return None
        now = time.time()
        row = self._q("SELECT left_n, left_at FROM lane WHERE lane=? AND left_n IS NOT NULL", lane)
        if row:  # the provider's own count, with what came back since (it refills evenly) and what we used
            left, at = row[0]
            since = self._q("SELECT COUNT(*) FROM used WHERE lane=? AND at>?", lane, at)[0][0]
            return min(limit, left + (now - at) * limit / DAY) - since
        return limit - self._q("SELECT COUNT(*) FROM used WHERE lane=? AND at>?", lane, now - DAY)[0][0]

    def wait(self, lane: str, tokens: int) -> float:
        """Seconds until this call fits: 0 = now, inf = not within reach."""
        now, limits = time.time(), self.lanes[lane]
        row = self._q("SELECT down_until FROM lane WHERE lane=?", lane)
        wait = max(0.0, row[0][0] - now) if row else 0.0
        left = self.left_today(lane)
        if left is not None and left < 1:
            return max(wait, (1 - left) * DAY / limits["requests_per_day"])
        per_minute = limits.get("tokens_per_minute")
        if per_minute:
            if tokens > per_minute:
                return float("inf")
            used = self._q("SELECT at, tokens FROM used WHERE lane=? AND at>? ORDER BY at", lane, now - 60)
            total = sum(t for _a, t in used)
            for at, t in used:
                if total + tokens <= per_minute:
                    break
                total -= t
                wait = max(wait, at + 60 - now)
        return wait


class Chain:
    def __init__(self, quota_path: str | None = None, timeout: float = 30.0, patience: float = 75.0, post=None):
        with open(LANES) as f:
            self.lanes = json.load(f)["lanes"]
        self.quota = Quota(quota_path or os.environ.get("MODEL_QUOTA_DB", "work/model_quota.sqlite3"), self.lanes)
        self.timeout, self.patience = timeout, patience
        self._post = post or self._http

    def _key(self, lane: str) -> str:
        names = PROVIDERS[self.lanes[lane]["provider"]][1]
        return next((os.environ[n] for n in names if os.environ.get(n)), "")

    def _http(self, lane: str, messages: list, max_tokens: int, schema: dict) -> tuple[dict, dict]:
        """Returns (reply, headers)."""
        cfg = self.lanes[lane]
        body = {"model": cfg["model"], "messages": messages, "max_tokens": max_tokens, "temperature": 0,
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": "answer", "strict": True, "schema": schema}}, **cfg.get("extra", {})}
        req = urllib.request.Request(PROVIDERS[cfg["provider"]][0], data=json.dumps(body).encode(), headers={
            "Content-Type": "application/json", "User-Agent": "python-client/1.0",
            "Authorization": f"Bearer {self._key(lane)}"})
        try:
            with urllib.request.urlopen(req, timeout=cfg.get("timeout_s", self.timeout)) as r:
                return json.loads(r.read()), {k.lower(): v for k, v in r.headers.items()}
        except urllib.error.HTTPError as e:
            raise refusal(e.code, e.read().decode(errors="replace"),
                          {k.lower(): v for k, v in e.headers.items()}) from None
        except (OSError, ValueError) as e:
            failed = ModelFailed(type(e).__name__)
            failed.down_s = 60
            raise failed from None

    async def ask(self, record: dict, messages: list, sources: dict, complete=None):
        """Yields one (answer or None, call) per model call made; stops after a usable answer.
        complete(answer) may name what is missing from an answer that fits the schema: another lane is
        tried, and if none does better the first such answer is used, with that said in the trace."""
        schema = strict(record["output"])
        fits = Draft202012Validator(schema)
        m = record["model"]
        graded = os.environ.get("MODEL_PROFILE") == "graded"
        chain = [lane for lane in m["chain"] if self._key(lane) and (self.lanes[lane]["free"] or graded)]
        size = sum(len(x["content"]) for x in messages) // 3 + len(json.dumps(schema)) // 4
        tries, partial, end, why = {}, None, time.monotonic() + self.patience, "no key is set"
        while True:
            left = [lane for lane in chain if tries.get(lane, 0) < 1]
            if not left:
                break
            waits = [(self.quota.wait(lane, size + m["max_tokens"]), i, lane) for i, lane in enumerate(left)]
            wait, _i, lane = min(waits, key=lambda w: (w[0], w[1]))
            if wait > 0:
                if wait > end - time.monotonic():
                    why = f"no model is available: every lane is at its limit, the first for {wait:.0f} s more"
                    break
                await asyncio.sleep(min(wait, 5))
                continue
            cfg = self.lanes[lane]
            call = {"model": f"{cfg['provider']}:{cfg['model']}", "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
                    "price_note": "free tier" if cfg["free"] else "call failed: no cost reported", "error": None}
            answer, row = None, self.quota.start(lane, size + m["max_tokens"])
            tries[lane] = tries.get(lane, 0) + 1
            try:
                reply, headers = await asyncio.to_thread(self._post, lane, messages, m["max_tokens"], schema)
                usage = reply.get("usage") or {}
                call.update(tokens_in=usage.get("prompt_tokens") or 0, tokens_out=usage.get("completion_tokens") or 0)
                self.quota.finish(row, usage.get("total_tokens") or call["tokens_in"] + call["tokens_out"])
                if headers.get("x-ratelimit-remaining-requests", "").isdigit():
                    self.quota.reported(lane, int(headers["x-ratelimit-remaining-requests"]))
                if not cfg["free"]:
                    if not isinstance(usage.get("cost"), (int, float)):
                        raise ModelFailed("the provider reported no cost for this call")
                    call["cost_usd"], call["price_note"] = float(usage["cost"]), "reported by OpenRouter"
                if reply["choices"][0].get("finish_reason") == "length":
                    # The provider may close the brackets of a cut answer, so it can look valid.
                    raise ModelFailed(f"cut off at {m['max_tokens']} tokens")
                content = reply["choices"][0]["message"]["content"] or ""
                answer = json.loads(re.sub(r"^```(json)?|```$", "", content.strip(), flags=re.M))
                errors = [e.message for e in fits.iter_errors(answer)]
                if errors:
                    call["error"] = f"does not fit the schema: {errors[0][:150]}"
                elif complete and complete(answer):
                    call["error"] = f"incomplete: {complete(answer)}"
                    partial = partial or (answer, call["error"])
            except ModelFailed as e:
                call["error"] = str(e)
                if e.down_s:
                    self.quota.finish(row, 0)
                    self.quota.down(lane, e.down_s)
            except (KeyError, IndexError, TypeError, ValueError) as e:
                call["error"] = f"unreadable answer: {type(e).__name__}"
            why = call["error"]
            yield (None if call["error"] else answer), call
            if not call["error"]:
                return
        if partial:
            yield partial[0], None  # no new call: the best answer there was
            return
        raise ModelFailed(why)


def refusal(code: int, body: str, headers: dict) -> ModelFailed:
    """An HTTP error, with how long the lane should be left alone."""
    try:
        data = json.loads(body)
        data = data[0] if isinstance(data, list) else data
        message = str(data["error"]["message"])
    except (ValueError, KeyError, TypeError, IndexError):
        message = body[:160]
    failed = ModelFailed(f"HTTP {code} {message[:200]}".strip())
    if code == 429:
        asked = headers.get("retry-after") or (re.search(r"(?:try again|retry) in ([\d.hms]+)", message) or [0, "30"])[1]
        failed.down_s = max(1.0, seconds(asked))
        if re.search(r"per day|PerDay|\b[RT]PD\b", body):
            failed.down_s = max(failed.down_s, 900.0)
    elif code == 402:
        failed.down_s = 3600.0
    elif code >= 500:
        failed.down_s = 60.0
    elif code in (401, 403):
        failed.down_s = 3600.0
    return failed
