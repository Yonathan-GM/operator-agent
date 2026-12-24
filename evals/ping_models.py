"""python -m evals.ping_models: one small call to every lane of registries/models.json, all at once."""
import json
import time
from concurrent.futures import ThreadPoolExecutor

from agent.model import Chain, ModelFailed, strict
from agent.registry import Registry
from frontdoor.__main__ import _load_dotenv


def main():
    _load_dotenv()
    chain, record = Chain(), Registry().agents["outreach"]
    people = [{"person_id": "amara", "company": "Ledgerline", "about": "8 engineers, Python. About 60 small tickets waiting.",
               "message_number": 1}]
    messages = [{"role": "system", "content": record["instructions"] + "\nAnswer with one JSON object in the given schema."},
                {"role": "user", "content": "<people>" + json.dumps(people) + "</people>"}]

    def one(lane):
        if not chain.lanes[lane]["free"]:
            return lane, "not called: paid", 0, "-"
        row, t = chain.quota.start(lane, 0), time.monotonic()
        try:
            reply, headers = chain._http(lane, messages, 1200, strict(record["output"]))
            used = reply["usage"]
            chain.quota.finish(row, used.get("total_tokens") or 0)
            text = json.loads(reply["choices"][0]["message"]["content"])["openings"][0]["opening"]
            left = headers.get("x-ratelimit-remaining-requests", "not reported")
            return lane, "ok", round(time.monotonic() - t, 1), f"{used.get('prompt_tokens')}+{used.get('completion_tokens')} tokens, requests left {left}: {text[:110]}"
        except (ModelFailed, KeyError, ValueError, TypeError, IndexError) as e:
            return lane, f"FAILED {type(e).__name__}: {str(e)[:220]}", round(time.monotonic() - t, 1), ""
    with ThreadPoolExecutor() as ex:
        for r in ex.map(one, chain.lanes):
            print(*r, sep=" | ")


if __name__ == "__main__":
    main()
