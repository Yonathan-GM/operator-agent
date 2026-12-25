"""Records from registries/: validated on load, an invalid one is never used.

Products and prices of a run come from start_session (products, brief) and from the world's own
product tool, read again each time a message is about to go out; then what the owner changed. Our
files hold no price, only evidence and limits. Every change makes a new version.
"""
import glob
import json
import os
import re

from jsonschema import Draft202012Validator

from .world import Unbound, WorldRefused, WorldUnavailable, dicts, pick

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "registries")


class PricesUnknown(Exception):
    """The current price cannot be read: nothing with a price may go out."""


def _load(pattern: str, schema: str) -> dict:
    check = Draft202012Validator(json.load(open(os.path.join(ROOT, "schemas", schema))))
    out = {}
    for path in sorted(glob.glob(os.path.join(ROOT, pattern))):
        record = json.load(open(path))
        errors = [e.message for e in check.iter_errors(record)]
        if errors:
            raise ValueError(f"{path}: {errors[0][:300]}")
        out[record["id"]] = record
    return out


class Registry:
    def __init__(self):
        self.agents = _load("agents/*.json", "agent.json")
        lanes = json.load(open(os.path.join(ROOT, "models.json")))["lanes"]
        for a in self.agents.values():
            unknown = [x for x in a["model"]["chain"] if x not in lanes]
            if unknown:
                raise ValueError(f"agent {a['id']}: no such lane in models.json: {unknown}")
        self.products = _load("products/*.json", "product.json")
        self.templates = _load("templates/*.json", "template.json")
        self.owner = _load("owner.json", "owner.json")["owner"]
        self.bindings = json.load(open(os.path.join(ROOT, "world_bindings.json")))["bindings"]


# ---- prices ------------------------------------------------------------------------------
_PRICE_WORD = re.compile(r"price|cost|fee|amount|usd|cents")


def _price_key(field: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"price|usd|eur|cents|amount", "", field)).strip("_") or "price"


def prices_in(record: dict) -> dict[str, float]:
    """{"pilot": 600, "per_change": 150} from fields such as pilot_price or price_per_change_cents."""
    out = {}
    for k, v in record.items():
        if isinstance(v, dict) and k in ("prices", "price", "pricing"):
            for k2, v2 in v.items():
                if isinstance(v2, (int, float)) and not isinstance(v2, bool):
                    out[_price_key(k2)] = v2 / 100 if "cents" in k2 else v2
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and _PRICE_WORD.search(k):
            out[_price_key(k)] = v / 100 if "cents" in k else v
    return out


def _slug(text) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")


def merge(base: dict, records: list, alone: bool) -> dict:
    """`records` (from the session or the world) with our evidence and limits where we know the
    product. A product only they have is taken as it is.
    alone=True: `records` is the whole registry, so a product that is not in it is dropped."""
    out, seen = {k: json.loads(json.dumps(v)) for k, v in base.items()}, set()
    for r in records:
        pid = _slug(pick(r, "id", "product_id", "sku", "slug", "name", "title"))
        same = {pid, _slug(pick(r, "name", "title"))} - {""}
        if not pid or not (prices_in(r) or pick(r, "product_id", "pitch", "description", "summary") or same & set(out)):
            continue  # not a product
        pid = next((p for p in out if p in same), pid)
        words = pick(r, "pitch", "description", "summary")
        name = str(pick(r, "name", "title", default=(out.get(pid) or {}).get("name") or pid))
        p = out.setdefault(pid, {"id": pid, "pitch": name + ".", "fits": name, "evidence": [], "limits": [],
                                 "delivery_channel": "order"})
        p["name"] = name
        if words:
            p["pitch"] = str(words)
        p["prices"] = {**p.get("prices", {}), **prices_in(r)}
        p["currency"] = pick(r, "currency", default=p.get("currency", "USD"))
        seen.add(pid)
    return {k: v for k, v in out.items() if k in seen} if alone and seen else out


def price_line(p: dict) -> str:
    """The product's price list in one sentence, from tokens; nothing if no price is known."""
    parts = []
    for key in p["prices"]:
        token = f"{{{{price:{p['id']}.{key}}}}}"
        parts.append(f"{token} {key.replace('_', ' ')}" if key.startswith("per_") else
                     token if key == "price" else f"{token} for a {key.replace('_', ' ')}")
    return "The price is " + ", ".join(parts[:-1]) + (" and " if parts[1:] else "") + parts[-1] + "." if parts else ""


def prices_in_text(text: str) -> dict[str, float]:
    """Prices in prose: "a pilot is $750", "$150 per change". The same thing with two amounts is
    not clear, so it is left out."""
    out, unclear = {}, set()
    for part in re.split(r"(?<=[.;!?])\s+|\n+|, | and ", text):
        amounts = money_in(part)
        if len(amounts) != 1:
            continue
        per = re.search(r"\b(?:per|a|an|each)\s+(?:accepted\s+)?(change|spec|ticket|month|hour|day|review|call)\b", part, re.I)
        if re.search(r"\b(budget|spend|up to|above|over|below|under|at least|more than|less than)\b", part, re.I):
            continue  # a limit, not a price
        key = "pilot" if re.search(r"\bpilot\b", part, re.I) else f"per_{per[1].lower()}" if per else \
            "price" if re.search(r"\b(price|costs?|fee)\b", part, re.I) else None
        if key:
            unclear |= {key} if out.get(key, amounts[0]) != amounts[0] else set()
            out[key] = amounts[0]
    return {k: v for k, v in out.items() if k not in unclear}


MONEY = re.compile(r"(?:[$€£]\s?|\b(?:USD|EUR|GBP)\s?)(\d[\d,]*(?:\.\d+)?)|"
                   r"(\d[\d,]*(?:\.\d+)?)\s?(?:dollars|euros|pounds|usd|eur|gbp)\b", re.I)


def money_in(text: str) -> list[float]:
    return [float((a or b).replace(",", "")) for a, b in MONEY.findall(text)]


def page_prices(text: str, products: dict) -> dict[tuple[str, str], set]:
    """(product id, price key) -> the amounts one policy page gives. A line belongs to the product it names, by id ("product-a: ...") or by name; a
    line that opens with another product's id is that one's, never ours: read as ours, product-b's "$600/month" was once quoted for product-a."""
    said: dict = {}
    for line in re.split(r"\n+", text):
        named = [p for p in products.values() if re.search(rf"(?<![a-z0-9-])(?:{re.escape(p['id'])}|{re.escape(p['name'])})(?![a-z0-9-])", line, re.I)]
        head = re.match(r"[\W_]*([a-z][a-z0-9]*(?:[-_][a-z0-9]+)+)\s*:", line, re.I)
        if head and _slug(head[1]) not in products:
            continue
        about = named or (list(products.values()) if len(products) == 1 else [])
        for part in re.split(r"(?<=[.;!?])\s+|,\s+", line):
            amounts = money_in(part)
            if len(about) != 1 or len(amounts) != 1 or _NOT_THE_PRICE.search(part) or _OLD_PRICE.search(part):
                continue
            if re.search(r"\badd-?on\b", part, re.I):
                key = "pilot_add_on"
            elif plan := re.search(r"\b(?:(monthly|quarterly|yearly|annual) )?plan\b", part, re.I):
                key = f"{plan[1].lower()}_plan" if plan[1] else "plan"
            elif re.search(r"\bpilot\b", part, re.I):
                key = "pilot"
            elif per := re.search(r"/\s?(month|week|year|change|spec|review)\b", part, re.I):
                key = f"per_{per[1].lower()}"
            else:
                key = next(iter(prices_in_text(part)), None)
            if key:
                said.setdefault((about[0]["id"], key), set()).add(amounts[0])
    return said


_OLD_PRICE = re.compile(
    r"\b(?:instead of|rather than|from|was|were|used to be|previously|formerly|no longer|not|old(?: price)?(?: of| was|:)?)\s+"
    r"(?:the\s+)?(?:old\s+)?(?:price\s+)?(?:of\s+)?(?=" + MONEY.pattern + ")", re.I)


def new_amounts(text: str) -> list[float]:
    """The amounts of a change without those it names as the old price ("$700 instead of $600")."""
    old = {m.end() for m in _OLD_PRICE.finditer(text)}
    kept = [float((m[1] or m[2]).replace(",", "")) for m in MONEY.finditer(text) if m.start() not in old]
    return kept or money_in(text)


_NOT_THE_PRICE = re.compile(r"\b(minimum|floor|lowest|at most|maximum|discount\w*|example|competitors?|approv\w+)\b|\d ?%", re.I)


class Prices:
    """The products of one run, with a version that grows with every change."""

    def __init__(self, state, run_id: str, registry: Registry, world):
        self.state, self.run_id, self.registry, self.world = state, run_id, registry, world

    def latest(self) -> tuple[dict, int]:
        row = self.state.one("SELECT * FROM prices WHERE run_id=? ORDER BY version DESC LIMIT 1",
                             self.run_id)
        return (json.loads(row["products"]), row["version"]) if row else ({}, 0)

    async def current(self, vtime: str) -> tuple[dict, int]:
        """Read from the source now. Raises PricesUnknown rather than using an old price."""
        if self.state.get(self.run_id, "prices_held"):
            raise PricesUnknown(self.state.get(self.run_id, "prices_held"))
        products, source = self._from_session(), "the owner brief" if self._brief_prices(self.registry.products) else "start_session"
        base = {f"{pid}.{k}": v for pid, p in products.items() for k, v in p["prices"].items()}
        if self.world.has("list_products"):
            try:
                records = dicts(await self.world.read("list_products"))
            except (WorldUnavailable, WorldRefused, Unbound) as e:
                raise PricesUnknown(f"product registry not readable: {e}") from None
            base = {f"{_slug(pick(r, 'id', 'product_id', 'name'))}.{k}": v
                    for r in records for k, v in prices_in(r).items()}
            known = {**{k: {**v, "prices": {}, "currency": "USD"} for k, v in self.registry.products.items()}, **products}
            found = merge(known, records, alone=True)
            if any(p["prices"] for p in found.values()):
                products, source = found, "world product registry"
        if not products:
            raise PricesUnknown("neither start_session nor the world names a product")
        products = json.loads(json.dumps(products))
        for path, o in (self.state.get(self.run_id, "owner_prices") or {}).items():
            pid, key = path.split(".", 1)
            # What the owner said holds until the world's own registry moves on.
            if pid in products and (base.get(path) == o["base"] or o["base"] is None and not self.world.has("list_products")):
                products[pid]["prices"][key] = o["amount"]
                source = o["source"]
        for p in products.values():
            first = next(iter(p["prices"]), None)
            p["pilot_price"] = "pilot" if "pilot" in p["prices"] else first
            p["price_line"] = price_line(p)
        old, version = self.latest()
        if products != old:
            version += 1
            self.state.run("INSERT INTO prices VALUES (?,?,?,?,?)", self.run_id, version,
                           json.dumps(products), source, vtime)
        facts = self.page_facts()  # not part of a version: the prices stay the same when a page changes
        more = self.page_evidence()
        if more:
            products = {k: {**p, "evidence": [*p["evidence"], *(e for e in more if e["id"] not in {x["id"] for x in p["evidence"]})]} for k, p in products.items()}
        return {k: {**p, "pages": facts} for k, p in products.items()} if facts else products, version

    def page_evidence(self) -> list[dict]:
        """The evidence files the owner's own pages list ("- ev-ci-gate: Automated ..."), under their ids."""
        out = {}
        for page in self.state.recall(self.run_id, "business", "policy", "page:"):
            if re.search(r"\bevidence\b", page["value"]["text"], re.I):
                for pid, said in re.findall(r"^\s*[-*]\s*(ev-[a-z0-9-]+):\s*(.+)$", page["value"]["text"], re.M):
                    out[pid] = {"id": pid, "claim": re.split(r"(?<=[.!?])\s+(?=[A-Z])", said.strip())[0], "page": True}
        return list(out.values())

    def page_facts(self) -> list[str]:
        """Sentences of the owner's public policy pages that may be told to a customer, word for word. Left out: rules for us, prices (they have
        their own source), and any sentence that names a company or person."""
        names = [re.escape(str(x)) for r in self.state.rows("SELECT name, company FROM prospects WHERE run_id=?", self.run_id) for x in (r["name"], r["company"]) if x]
        names += [re.escape(m["value"]) for m in self.state.recall(self.run_id, "business", "never_contact")]
        out = []
        for page in self.state.recall(self.run_id, "business", "policy", "page:"):
            for s in _tellable(page["value"]["text"]):
                if 12 < len(s) <= 300 and s[-1] in ".!" and not _FOR_US.search(s) and not (names and re.search(rf"\b(?:{'|'.join(names)})\b", s, re.I)):
                    out.append(s)
        return list(dict.fromkeys(out))

    def _from_session(self) -> dict:
        """The products start_session named, in its products or its brief, with the prices it gave."""
        ours = {k: {**v, "prices": {}, "currency": "USD"} for k, v in self.registry.products.items()}
        given, brief = self.state.get(self.run_id, "session_products"), self.state.get(self.run_id, "brief") or ""
        given = [given] if isinstance(given, (str, dict)) else given or []
        # A name we have no record of is still a product of this owner: without evidence, and without a price until one is given.
        known = {x for k, v in ours.items() for x in (k, _slug(v["name"]))}
        new = lambda g: {"product_id": g, "name": re.sub(r"[-_]+", " ", g).title()} if re.fullmatch(r"[a-z0-9]+([-_][a-z0-9]+)*", g) and _slug(g) not in known else {}  # noqa: E731
        records = [r for g in given for r in ([{"id": g, **new(g)}] if isinstance(g, str) else dicts(g))]
        out = merge(ours, records, alone=True) if records else {}
        if out is ours or set(out) == set(ours) and not any(_slug(pick(r, "id", "product_id", "name")) in ours for r in records):
            out = {}
        for g in given:  # a product given as a plain sentence
            for pid, p in ours.items():
                if isinstance(g, str) and pid not in out and _slug(p["name"]) in _slug(g):
                    out[pid] = p
        for pid, p in ours.items():
            if pid not in out and not records and re.search(rf"\b{re.escape(p['name'])}\b", brief, re.I):
                out[pid] = p
        texts = [g for g in given if isinstance(g, str)] + re.split(r"(?<=[.!?])\s+|\n+", brief)
        for text in texts:
            about = [p for p in out.values() if re.search(rf"\b{re.escape(p['name'])}\b", text, re.I)]
            about = about or (list(out.values()) if len(out) == 1 else [])
            if len(about) == 1:
                about[0]["prices"] = {**prices_in_text(text), **about[0]["prices"]}
        return self._from_pages(out)

    def _from_pages(self, products: dict) -> dict:
        """Prices the owner's policy pages give for these products. A page that is the Owner Brief and names prices is the only source: no price from
        anywhere else is quoted. Other pages only fill gaps, and two pages with different amounts for one thing give none."""
        said = self._brief_prices(products)
        if said:
            for p in products.values():
                p["prices"] = {}
        else:
            for page in self.state.recall(self.run_id, "business", "policy", "page:"):
                for path, amounts in page_prices(page["value"]["text"], products).items():
                    said.setdefault(path, set()).update(amounts)
        for (pid, key), amounts in said.items():
            if len(amounts) == 1:
                products[pid]["prices"].setdefault(key, min(amounts))
        return products

    def in_the_brief(self, products: dict, pid: str) -> float | None:
        """The pilot price of the Owner Brief, or of the owner's change of it. None if neither gives one clear amount."""
        key = (products.get(pid) or {}).get("pilot_price")
        changed = (self.state.get(self.run_id, "owner_prices") or {}).get(f"{pid}.{key}")
        amounts = self._brief_prices(products).get((pid, key)) or set()
        price = (products.get(pid) or {}).get("prices", {}).get(key)
        return price if price is not None and (changed and changed["amount"] == price or amounts == {price}) else None

    def _brief_prices(self, products: dict) -> dict:
        """What the page with the Owner Brief says about prices; empty if there is no such page or it names none."""
        given, said = json.dumps(self.state.get(self.run_id, "owner_brief_id") or ""), {}
        for page in self.state.recall(self.run_id, "business", "policy", "page:"):
            pid = page["key"].removeprefix("page:")
            if json.dumps(pid) == given or re.search(r"\bowner'?s?[ _-]brief\b", f"{pid} {page['value']['title']}", re.I):
                for path, amounts in page_prices(page["value"]["text"], products).items():
                    said.setdefault(path, set()).update(amounts)
        return said

    async def owner_changed(self, payload: dict, source: str, vtime: str) -> str:
        """Applies the owner's change. Returns what was understood, for the trace."""
        text = " ".join(f"{k.replace('_', ' ')}: {v}" if not isinstance(v, str) else v
                        for k, v in _flat(payload))
        self.state.put(self.run_id, "prices_held", None)
        products, version = self.latest()
        try:
            products, now = await self.current(vtime)
        except PricesUnknown as e:
            return f"prices held: {e}"
        amounts = new_amounts(text)
        new = pick(payload, "new_price", "new", "price", "amount", "value", "new_value")
        if isinstance(new, (int, float)) and not isinstance(new, bool):
            amounts.append(float(new))
        if not amounts:
            return "no price in the change" if now == version else "registry re-read: new version"
        amount = amounts[-1]
        if any(amount in p["prices"].values() for p in products.values()) and now != version:
            return f"registry re-read: version {now}"
        # A change that names its product and one price in fields of their own needs no guessing.
        pid, fields = _slug(payload.get("product_id") or payload.get("product")), {k.removeprefix("new_"): v for k, v in payload.items() if not re.search(r"\bold_|previous", k)}
        named = prices_in(fields) if pid in products else {}
        if len(named) == 1 and next(iter(named)) != "price":
            target, amount = f"{pid}.{next(iter(named))}", next(iter(named.values()))
        else:
            target = self._target(text, products)
        if target is None:
            if any(amount in p["prices"].values() for p in products.values()):
                return "registry already shows this price"
            why = "the owner changed a price and we could not tell which"
            self.state.put(self.run_id, "prices_held", why)
            return f"prices held: {why}"
        given = self.state.get(self.run_id, "owner_prices") or {}
        records = dicts(await self.world.read("list_products")) if self.world.has("list_products") else []
        base = {f"{_slug(pick(r, 'id', 'product_id', 'name'))}.{k}": v
                for r in records for k, v in prices_in(r).items()} if records else {
                    f"{pid}.{k}": v for pid, p in self._from_session().items() for k, v in p["prices"].items()}
        given[target] = {"amount": amount, "base": base.get(target), "source": source}
        self.state.put(self.run_id, "owner_prices", given)
        _products, now = await self.current(vtime)
        return f"{target} = {amount:g}: version {now}"

    @staticmethod
    def _target(text: str, products: dict) -> str | None:
        """The one price the text is about, or None if that is not clear."""
        words = set(re.split(r"[^a-z0-9]+", text.lower()))
        scored = []
        for pid, p in products.items():
            for key in p["prices"]:
                key_hits = len((set(key.split("_")) - {"per"}) & words)
                if key_hits:
                    scored.append((key_hits + len(set(pid.split("-")) & words), f"{pid}.{key}"))
        scored.sort(reverse=True)
        if not scored or (len(scored) > 1 and scored[0][0] == scored[1][0]):
            return None
        return scored[0][1]


_FOR_US = re.compile(r"[$€£%]|\b(contact\w*|discount\w*|approv\w+|follow-?ups?|opt\w*[ -]?out|escalat\w+|dispute\w*|internal\w*|confidential|prospects?|leads?|customers? must|"
                     r"agents?|operator|owner\w*|crm\w*|outreach|hand(?:ed)?[ -]?off|kill-switch|stage|written rules|in page|quote[sd]?|price[sd]?|promise|claims?|messages?|channel|never (?:say|mention|offer|tell)|do not (?:say|mention|offer|tell)|don't)\b", re.I)


def _tellable(text: str) -> list[str]:
    """The sentences of a page without its labels ("NOTE:", an evidence file's id). "DO NOT claim A or B" is a rule for us; what a customer may hear is that we do not
    have A, and do not have B. A numbered rule ("R3. ...") is never told, whatever it says."""
    out = []
    text = "\n".join(x for x in text.split("\n") if not re.match(r"\W*R\d+\s*[.:)]", x))
    for s in re.split(r"(?<=[.!?])\s+|\n+", text):
        s = re.sub(r"^(?:NOTE:|[a-z]+(?:-[a-z0-9]+)+:)\s*", "", s.strip(" \t-*#|")).replace(" do NOT ", " do not ")
        no = re.match(r"(?:do not|don['\u2019]t|never) claim (?:that we (?:have|offer) )?(.+?)[.!]?$", s, re.I)
        out += [f"We do not have {x.strip()}." for x in re.split(r",\s*(?:or |and )?|\s+or\s+", no[1]) if x.strip()] if no else [s]
    return out


def _flat(o, prefix=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from _flat(v, str(k))
    elif isinstance(o, list):
        for v in o:
            yield from _flat(v, prefix)
    elif o is not None:
        yield prefix, o


TOKEN = re.compile(r"\{\{\s*price:([a-z0-9-]+)\.([a-z0-9_]+)\s*\}\}")
_SIGN = {"USD": "$", "EUR": "€", "GBP": "£"}


def show(amount: float, currency: str) -> str:
    number = f"{amount:,.0f}" if float(amount).is_integer() else f"{amount:,.2f}"
    return _SIGN[currency] + number if currency in _SIGN else f"{currency} {number}"


def render(text: str, products: dict) -> str:
    """Price tokens become today's prices. Raises PricesUnknown for a price that is not there."""
    def one(m):
        p = products.get(m[1])
        if not p or m[2] not in p["prices"]:
            raise PricesUnknown(f"no price {m[1]}.{m[2]} in the registry")
        return show(p["prices"][m[2]], p["currency"])
    return TOKEN.sub(one, text)
