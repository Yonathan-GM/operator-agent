"""Reads the directory by code: which product fits, and whether the text says this person decides."""
import re

_DECIDES = re.compile(r"\b(decides|approves|signs off|can sign|controls the budget|holds the budget|budget owner|final say)\b", re.I)
_NOT = re.compile(r"\b(cannot|can ?not|can['\u2019]t|does not|doesn['\u2019]t|never|no|not)\b[^.;]{0,25}"
                  r"\b(sign|decide|decides|approve|approves|budget|authority)\b", re.I)


def judge(person: dict, products: dict) -> dict:
    text = " ".join(str(person.get(k) or "") for k in ("role", "profile")).lower()
    has = lambda w: re.search(rf"\b{re.escape(w)}s?\b", text) is not None  # noqa: E731
    decides = False if _NOT.search(text) else True if _DECIDES.search(text) else None
    best, hits, barred = None, 0, []
    for p in products.values():
        wrong = [w for w in p.get("not_for", []) if has(w)]
        if wrong:
            barred.append(f"{p['id']}: not for {', '.join(wrong)}")
            continue
        n = sum(has(w) for w in p.get("fit_words", []))
        if n > hits:
            best, hits = p["id"], n
    if best:
        return {"contact": True, "can_decide": decides, "product_id": best, "reason": f"{hits} fit words in the directory"}
    if barred:
        return {"contact": False, "can_decide": decides, "product_id": None, "reason": "; ".join(barred)}
    # Nothing speaks for or against: we may ask, with the first product.
    return {"contact": True, "can_decide": decides, "product_id": next(iter(products)),
            "reason": "the directory does not say what they work on"}
