"""Daily consistency audit of agedsocials.com. Deterministic (stdlib only, no AI). Reports ONLY problems, one line each:
URL: what is wrong - both values.

Checks: 1 prices agree across pricing page / product pages / llms*.txt / JSON-LD; 2 facts agree (reviews, deals, since year,
48h replacement, contact handles); 3 conversion basics (Telegram link, known handles, no empty hrefs); 4 index safety
(noindex, canonical, JSON-LD, title/description); 5 llms.txt / llms-full.txt URLs; 6 answer-readiness (warnings only).
The product-to-page map is read from the live site (pricing table rows and llms.txt), never hardcoded.
health.py already covers status codes and share images of the sitemap, so those are not repeated here.
"""
import concurrent.futures as cf
import datetime
import html
import json
import re
import time
import urllib.error
import urllib.request

from common import SITE, UA, fetch, notify, sitemap_entries

# Public contact identity (already printed all over the public site). Used to catch typos and drift.
KNOWN_TG = {"socialstore_pro", "socialstore_support", "socialstoretrust"}
KNOWN_WA = {"447352488046"}
SALES_TG = {"socialstore_pro", "socialstore_support"}
TG_ALLOWED_OTHER = {"share", "addstickers", "joinchat", "iv", "setlanguage", "spambot", "botfather", "fragment", "yourchannel"}  # t.me utility paths, official bots & example placeholders, not contacts

errors, warnings = [], []


def err(url, msg):
    errors.append(f"{url}: {msg}")


def warn(url, msg):
    warnings.append(f"{url}: {msg}")


# ---------------------------------------------------------------- helpers
_cache = {}


def get(path_or_url):
    url = path_or_url if path_or_url.startswith("http") else SITE + path_or_url
    if url not in _cache:
        st, body = 0, ""
        for attempt in range(3):
            st, body = fetch(url, timeout=15)
            if st != 0:
                break
            if attempt < 2:
                time.sleep(0.3)
        _cache[url] = (st, body)
    return _cache[url]


def prefetch(urls):
    with cf.ThreadPoolExecutor(max_workers=20) as pool:
        list(pool.map(get, urls))


def page(path):
    st, body = get(path)
    return body if st == 200 else None


def text_of(s):
    s = re.sub(r"<(script|style|template)[^>]*>.*?</\1>", " ", s, flags=re.S)
    s = re.sub(r"</(?:dd|dt|tr|li|p|div|h[1-6])>", " ; ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def attr(tag, name):
    m = re.search(r'\b' + name + r'\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', tag)
    return html.unescape(m.group(1) if m.group(1) is not None else m.group(2)) if m else None


def title_of(s):
    m = re.search(r"<title>(.*?)</title>", s, re.S)
    return html.unescape(m.group(1)).strip() if m else ""


def meta(s, name):
    for tag in re.findall(r"<meta\b[^>]*>", s):
        if (attr(tag, "name") or "").lower() == name:
            return (attr(tag, "content") or "").strip()
    return None


def canonical_of(s):
    for tag in re.findall(r"<link\b[^>]*>", s):
        if (attr(tag, "rel") or "").lower() == "canonical":
            return attr(tag, "href")
    return None


def jsonld(s):
    """(blocks, bad_count): every JSON-LD block parsed; graph members flattened."""
    out, bad = [], 0
    for m in re.finditer(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', s, re.S):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            bad += 1
            continue
        out += d.get("@graph", [d]) if isinstance(d, dict) else d
    return out, bad


def walk(o):
    """Yield every dict inside a JSON structure."""
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def num(s):
    m = re.search(r"\$\s?(\d[\d,]*(?:\.\d+)?)", s or "")
    return float(m.group(1).replace(",", "")) if m else None


def fmt(v):
    return "$" + (f"{v:.2f}".rstrip("0").rstrip(".") if v is not None else "?")


def same(a, b):
    return abs(a - b) < 0.005


def agree(url, what, ref_name, ref, others):
    """Report every (name, value) in others that differs from ref."""
    for name, v in others:
        if v is not None and ref is not None and not same(ref, v):
            err(url, f"{what}: {ref_name}={fmt(ref)} but {name}={fmt(v)}")


# ---------------------------------------------------------------- load site
entries = sitemap_entries()
sitemap = {u for u, _ in entries}
home_st, home = get("/")
pricing = page("/pricing/")
trust = page("/trust/")
llms_st, llms = get("/llms.txt")
full_st, llms_full = get("/llms-full.txt")
if not (pricing and trust and home_st == 200):
    err(SITE, f"core pages unreachable: home={home_st} pricing={'ok' if pricing else 'fail'} trust={'ok' if trust else 'fail'}")
    notify("⚠️ agedsocials.com consistency audit could not run", "\n".join(errors))
    raise SystemExit(0)
llms = llms if llms_st == 200 else ""
llms_full = llms_full if full_st == 200 else ""

# ---------------------------------------------------------------- pricing table -> product map (live)
rows = []  # dicts: label, price, page (path), direct
sec_start = pricing.find('id="telegram-services"')
if sec_start >= 0:
    for m in re.finditer(r"<tr[^>]*>(.*?)</tr>", pricing[sec_start:], re.S):
        td = re.findall(r"<td[^>]*>(.*?)</td>", m.group(1), re.S)
        if len(td) < 2:
            continue
        label = text_of(td[0])
        link = re.search(r'href="([^"]+)"', td[0])
        rows.append({"label": re.sub(r"\s*\(\d+ countries\)$", "", label), "price": num(text_of(td[1])),
                     "page": link.group(1) if link else None, "direct": bool(link)})

# pages known to the live site as "main product pages": pricing table links + llms.txt product sections
product_paths = []


def add_product(p):
    p = re.sub(r"^https?://[^/]+", "", p)
    if p.startswith("/") and p not in product_paths and not p.startswith("/assets/") and p not in ("/pricing/", "/trust/", "/"):
        product_paths.append(p)


for r in rows:
    if r["page"]:
        add_product(r["page"])
for sec in re.split(r"\n## ", llms):
    if sec.startswith(("Core Telegram Asset Pages", "Telegram assets", "Telegram growth services")):
        for line in sec.splitlines():
            m = re.match(r"- \[[^\]]+\]\((https?://[^)]+)\)", line)
            if m and "/academy/" not in m.group(1) and "for-sale-" not in m.group(1):
                add_product(m.group(1))
prefetch([p for p in product_paths])

# ---------------------------------------------------------------- 1. prices
KINDS = {"account": ("aged-telegram-accounts", "accounts"), "channel": ("old-telegram-channels", "channels"), "group": ("old-telegram-groups", "groups")}
year_re = r'<th[^>]*>\s*(?:<a[^>]*>)?\s*(20\d\d)\s*(?:</a>)?\s*</th>\s*<td[^>]*>\s*<strong>\s*\$\s?([\d.,]+)'

pm = re.search(r'data-prices="([^"]+)"', pricing)
calc = {}
if pm:
    try:
        calc = json.loads(html.unescape(pm.group(1)))
    except ValueError:
        err(SITE + "/pricing/", "calculator data-prices is not valid JSON")
else:
    err(SITE + "/pricing/", "calculator data-prices attribute not found (check layout changed?)")

for kind, (slug, word) in KINDS.items():
    url = f"{SITE}/{slug}/"
    prices = {}  # source -> {year: price}
    if kind in calc:
        prices["pricing calculator"] = {y: float(v) for y, v in calc[kind].items()}
    sec = re.search(rf'id="{kind}-prices".*?(?=<h2 |\Z)', pricing, re.S)
    if sec:
        prices["pricing table"] = {y: float(v.replace(",", "")) for y, v in re.findall(year_re, sec.group(0))}
    body = page(f"/{slug}/")
    if body:
        prices["product page table"] = {y: float(v.replace(",", "")) for y, v in re.findall(year_re, body)}
        blocks, _ = jsonld(body)
        offers = {}
        for d in walk(blocks):
            if d.get("@type") == "Offer" and re.match(r"20\d\d ", str(d.get("name", ""))) and d.get("price"):
                offers[d["name"][:4]] = float(d["price"])
        if offers:
            prices["product JSON-LD offers"] = offers
        lows = [("JSON-LD lowPrice", float(d["lowPrice"])) for d in walk(blocks) if d.get("lowPrice")]
        highs = [("JSON-LD highPrice", float(d["highPrice"])) for d in walk(blocks) if d.get("highPrice")]
    else:
        err(url, "product page unreachable"); lows, highs = [], []
    if llms_full:
        sec = re.search(rf"### [^\n]*{word}[^\n]*\n(.*?)(?=\n###|\n## |\Z)", llms_full, re.S | re.I)
        if sec:
            rows_llms = re.findall(r"(?:-\s*(20\d\d):\s*\$([\d.,]+)|\|\s*(20\d\d)\s*\|\s*\$([\d.,]+)\s*\|)", sec.group(1))
            prices["llms-full.txt"] = {(y1 or y2): float((v1 or v2).replace(",", "")) for y1, v1, y2, v2 in rows_llms}
    ref_name = "pricing table" if "pricing table" in prices else next(iter(prices), None)
    if not ref_name or not prices[ref_name]:
        err(url, "no per-year price table found on /pricing/")
        continue
    ref = prices[ref_name]
    for src, vals in prices.items():
        if src == ref_name:
            continue
        diffs = [f"{y} {fmt(ref[y])} vs {fmt(vals[y])}" for y in sorted(ref) if y in vals and not same(ref[y], vals[y])]
        missing = sorted(set(ref) - set(vals)) if src != "product JSON-LD offers" else []
        extra = sorted(set(vals) - set(ref))
        if diffs:
            err(url, f"{kind} price by year differs, {ref_name} vs {src}: " + "; ".join(diffs))
        if missing or extra:
            err(url, f"{kind} years differ, {ref_name} has {sorted(ref)[0]}-{sorted(ref)[-1]} but {src} lacks {missing} / adds {extra}")
    low, high = min(ref.values()), max(ref.values())
    lo_year, hi_year = min(ref, key=ref.get), max(ref, key=ref.get)
    got = []
    m = re.search(rf"\[[^\]]*\]\({re.escape(url)}\)[^\n]*?from \$(\d[\d.,]*)", llms, re.I)
    got.append(("llms.txt link line", float(m.group(1)) if m else None, None))
    m = re.search(rf"{word} \((\d{{4}})[-–](\d{{4}}),\s*\$(\d+)[-–]\$(\d+)\)", llms, re.I)
    if m:
        got.append(("llms.txt key facts", float(m.group(3)), float(m.group(4))))
    else:
        m = re.search(rf"{word} \$(\d+)[-–]\$(\d+) \((\d{{4}})[-–](\d{{4}})\)", llms, re.I)
        if m:
            got.append(("llms.txt key facts", float(m.group(1)), float(m.group(2))))
    m = re.search(rf"{kind} cost\?[^\n]*?[Ff]rom \$(\d+) \((\d{{4}})\) to \$(\d+) \((\d{{4}})\)", llms_full)
    if m:
        got.append(("llms-full.txt FAQ", float(m.group(1)), float(m.group(3))))
        if m.group(2) != lo_year or m.group(4) != hi_year:
            err(url, f"llms-full.txt FAQ years ({m.group(2)}/{m.group(4)}) differ from table cheapest/dearest year ({lo_year}/{hi_year})")
    if body:
        for name, s in (("page title", title_of(body)), ("page meta description", meta(body, "description") or "")):
            nums = [float(x.replace(",", "")) for x in re.findall(r"\$(\d[\d.,]*)", s)]
            if nums:
                got.append((name, nums[0], nums[1] if len(nums) > 1 else None))
        got += [(n, v, None) for n, v in lows] + [(n, None, v) for n, v in highs]
    for name, lo, hi in got:
        if lo is not None and not same(lo, low):
            err(url, f"{kind} 'from' price: pricing table min={fmt(low)} but {name}={fmt(lo)}")
        if hi is not None and not same(hi, high):
            err(url, f"{kind} top price: pricing table max={fmt(high)} but {name}={fmt(hi)}")

# Rows of the other-services tables: pricing row vs page card, page JSON-LD, llms-full, llms.txt, page title
for r in rows:
    if r["price"] is None or not r["page"]:
        continue
    purl = SITE + r["page"]
    body = page(r["page"])
    others = []
    if body:
        blocks, _ = jsonld(body)
        card = re.search(r'<h3>\s*' + re.escape(html.escape(r["label"], quote=False)) + r'\s*</h3>.*?class="svc-price">([^<]*)<', body, re.S)
        if card:
            others.append(("page card", num(html.unescape(card.group(1)))))
        for d in walk(blocks):
            item = d.get("itemOffered")
            if isinstance(item, dict) and item.get("name") == r["label"]:
                ps = d.get("priceSpecification", {})
                v = ps.get("minPrice") or ps.get("price") or d.get("price")
                if v is not None:
                    others.append(("page JSON-LD offer", float(v)))
        if r["direct"]:  # the row links straight to the product page: page-level sources describe this price
            for d in walk(blocks):
                ps = d.get("priceSpecification", {}) if isinstance(d, dict) else {}
                for k in ("lowPrice", "price"):
                    v = d.get(k) if d.get("@type") == "AggregateOffer" else None
                    if v:
                        others.append(("page JSON-LD " + k, float(v)))
                if d.get("@type") == "Offer" and ps.get("price"):
                    others.append(("page JSON-LD price", float(ps["price"])))
            t = num(title_of(body))
            if t is not None:
                others.append(("page title", t))
    for line in llms_full.splitlines():
        if re.match(rf"\s*- {re.escape(r['label'])}:", line):
            others.append(("llms-full.txt", num(line.split(":", 1)[1])))
        elif r["direct"] and purl in line and "](" not in line:
            others.append(("llms-full.txt", num(line)))
    if r["direct"]:
        m = re.search(rf"\]\({re.escape(purl)}\)[^\n]*", llms)
        if m:
            others.append(("llms.txt", num(re.sub(r"^\][^)]*\)", "", m.group(0)))))
    agree(purl, f"'{r['label']}' price", "/pricing/ table", r["price"], others)

# Telegram reactions "$N per 20" must agree everywhere it is stated
react = {}
for name, s in (("llms.txt", llms), ("llms-full.txt", llms_full), ("/pricing/", pricing and text_of(pricing)), ("/buy-telegram-views/", text_of(page("/buy-telegram-views/") or ""))):
    for v in re.findall(r"\$(\d+(?:\.\d+)?) per 20\b", s or ""):
        react.setdefault(float(v), set()).add(name)
if len(react) > 1:
    err(SITE + "/buy-telegram-views/", "reaction price 'per 20' differs: " + " vs ".join(f"{fmt(v)} in {', '.join(sorted(n))}" for v, n in react.items()))

# ---------------------------------------------------------------- 2. facts
fact_sources = {
    "home": text_of(home),
    "/trust/": text_of(trust),
    "/pricing/": text_of(pricing),
    "llms.txt": llms,
    "llms-full.txt": llms_full,
}
for name, body in (("home", home), ("/trust/", trust), ("/pricing/", pricing)):  # FAQ JSON-LD answers are facts too
    blocks, _ = jsonld(body)
    faq = " ".join(q.get("name", "") + " " + q.get("acceptedAnswer", {}).get("text", "") for d in blocks if d.get("@type") == "FAQPage" for q in d.get("mainEntity", []))
    fact_sources[name + " FAQ JSON-LD"] = faq
FACTS = {
    "positive reviews": r"\b(\d[\d,]*) positive\b|\bpositive reviews\s*;\s*(\d[\d,]*)\b",
    "negative reviews": r"\b(\d[\d,]*) negative\b|\bnegative(?:\s*/\s*neutral)?\s*;\s*(\d[\d,]*)\b",
    "completed deals": r"\b(\d[\d,]*) (?:completed )?(?:TradeMySocials )?deals\b",
    "trading since year": r"\btrad(?:ing|ed|e) since (20\d\d)\b|\bgroups since (20\d\d)\b",
    "rating": r"\b([1-5]\.\d{1,2}) ?(?:/ ?5\b|out of 5\b|stars?\b)",
}
for fact, pat in FACTS.items():
    seen = {}
    for src, t in fact_sources.items():
        for m in re.finditer(pat, t, re.I):
            v = next(g for g in m.groups() if g).replace(",", "")
            seen.setdefault(v, set()).add(src)
    if len(seen) > 1:
        err(SITE, f"fact '{fact}' differs: " + " vs ".join(f"{v} in {', '.join(sorted(s))}" for v, s in seen.items()))
# replacement window: sentences that mention a hour window next to "replace"; promo-code sentences are excluded
repl = {}
for src, t in fact_sources.items():
    for sent in re.split(r"(?<=[.!?])\s+|\n", t):
        if re.search(r"replac", sent, re.I) and not re.search(r"WEB5|instead of|promo|code ", sent, re.I):
            for v in re.findall(r"\b(\d+)[- ]?(?:hour|hr|h)\b", sent, re.I):
                repl.setdefault(v, set()).add(src)
if len(repl) > 1:
    err(SITE, "replacement window differs: " + " vs ".join(f"{v}h in {', '.join(sorted(s))}" for v, s in repl.items()))
for src in ("home", "/trust/", "llms.txt"):
    if not re.search(r"48[- ]?(?:hour|h)\b", fact_sources[src], re.I):
        err(SITE, f"48-hour replacement wording missing in {src}")
# contact handles: every t.me link and @handle on these pages must be a known one; WhatsApp must be the known number
wa_seen, tg_seen = {}, {}
for name, body in (("home", home), ("/trust/", trust), ("/pricing/", pricing), ("llms.txt", llms), ("llms-full.txt", llms_full)):
    for v in re.findall(r"wa\.me/(\d+)", body):
        wa_seen.setdefault(v, set()).add(name)
    for v in re.findall(r"WhatsApp:? \+(\d[\d ]+\d)", fact_sources[name]):  # "WhatsApp +44 7352 488046"
        wa_seen.setdefault(v.replace(" ", ""), set()).add(name + " (text)")
    for h in re.findall(r"t\.me/([A-Za-z0-9_]+)", body):
        tg_seen.setdefault(h.lower(), set()).add(name)
    if name in ("/trust/", "llms.txt", "llms-full.txt"):
        for h in re.findall(r"(?<![\w/.@])@([A-Za-z][A-Za-z0-9_]{4,})", fact_sources[name]):
            tg_seen.setdefault(h.lower(), set()).add(name + " (text)")
for v, s_ in wa_seen.items():
    if v not in KNOWN_WA:
        err(SITE, f"WhatsApp number {v} in {', '.join(sorted(s_))} differs from known {sorted(KNOWN_WA)}")
for h, s_ in tg_seen.items():
    if h not in KNOWN_TG and h not in TG_ALLOWED_OTHER:
        err(SITE, f"Telegram handle '{h}' in {', '.join(sorted(s_))} is not a known contact; known {sorted(KNOWN_TG)}")

# ---------------------------------------------------------------- 3. conversion basics
conv_pages = ["/", "/pricing/"] + product_paths


def anchors(body):
    body = re.sub(r"<template[^>]*>.*?</template>", " ", body, flags=re.S)
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", body, re.S):
        yield m.group(1), m.group(2)


for p in conv_pages:
    body = home if p == "/" else page(p)
    url = SITE + p
    if not body:
        err(url, "page unreachable for conversion check")
        continue
    handles = [h.lower() for h in re.findall(r"https?://t\.me/([A-Za-z0-9_]+)", body)]
    if not any(h in SALES_TG for h in handles):
        err(url, f"no Telegram contact link to {sorted(SALES_TG)}; t.me handles found: {sorted(set(handles)) or 'none'}")
    for h in sorted(set(handles)):
        if h not in KNOWN_TG and h not in TG_ALLOWED_OTHER:
            err(url, f"t.me link to unknown handle '{h}'; known {sorted(KNOWN_TG)}")
    for a, inner in anchors(body):
        href = attr(a, "href")
        js_filled = href is None and re.search(r"(?:^|\s)data-[\w-]+", a)  # href set by script from a data-* hook
        if not js_filled and (href is None or href.strip() in ("", "#") or href.strip().lower().startswith("javascript:")):
            hidden = re.search(r"\bhidden\b|aria-hidden=\"true\"|sr-only|display:\s*none", a)
            if not hidden and not attr(a, "role") and text_of(inner):
                err(url, f"link '{text_of(inner)[:40]}' has empty href ({href!r})")

# ---------------------------------------------------------------- 4. index safety
core = {"/": home, "/pricing/": pricing, "/trust/": trust}
for p in product_paths:
    core[p] = page(p)
titles, descs = {}, {}
for p, body in core.items():
    url = SITE + p
    if not body:
        err(url, "core page unreachable")
        continue
    for tag in re.findall(r"<meta\b[^>]*>", body):
        if (attr(tag, "name") or "").lower() in ("robots", "googlebot") and "noindex" in (attr(tag, "content") or "").lower():
            err(url, f"noindex on a core page: {attr(tag, 'content')}")
    c = canonical_of(body)
    if c != url:
        err(url, f"canonical is {c!r}, expected {url!r}")
    if jsonld(body)[1]:
        err(url, f"{jsonld(body)[1]} JSON-LD block(s) are not valid JSON")
    t, d = title_of(body), meta(body, "description")
    if not t:
        err(url, "title missing")
    if not d:
        err(url, "meta description missing")
    titles.setdefault(t, []).append(p)
    descs.setdefault(d, []).append(p)
for label, d in (("title", titles), ("meta description", descs)):
    for v, ps in d.items():
        if v and len(ps) > 1:
            err(SITE + ps[0], f"duplicate {label} on {', '.join(ps)}: {v[:80]!r}")

# ---------------------------------------------------------------- 5. llms.txt / llms-full.txt
for name, body, st in (("/llms.txt", llms, llms_st), ("/llms-full.txt", llms_full, full_st)):
    if st != 200 or len(body.strip()) < 500:
        err(SITE + name, f"unreachable or empty (status {st}, {len(body)} chars)")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _probe_once(url, method):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": UA})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=15) as r:
            return r.status, ""
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location", "")
    except Exception as e:  # noqa: BLE001
        return 0, str(e)[:60]


def probe(url):
    if url in _cache and _cache[url][0] == 200:
        return url, 200, ""
    # Prefer HEAD for speed; fall back to GET on 405/501 (and /mcp, which only handles GET/POST).
    methods = ("GET",) if url.split("?", 1)[0].rstrip("/") == SITE + "/mcp" else ("HEAD", "GET")
    st, loc = 0, ""
    for method in methods:
        for attempt in range(3):
            st, loc = _probe_once(url, method)
            if st != 0:
                break
            if attempt < 2:
                time.sleep(0.3)
        if method == "HEAD" and st in (405, 501):
            continue
        break
    return url, st, loc


def norm(u):
    return u.rstrip("/") + "/" if not re.search(r"\.\w{2,4}$", u) else u


listed = {}
for name, body in (("llms.txt", llms), ("llms-full.txt", llms_full)):
    for u in re.findall(re.escape(SITE) + r"[^\s)\]>\"',]*", body):
        u = u.split("#", 1)[0].rstrip(".:;").replace("{query}", "old+telegram+channel")
        if u:
            listed.setdefault(u, set()).add(name)
sm_norm = {norm(u) for u in sitemap}
not_in_sitemap = {}
with cf.ThreadPoolExecutor(max_workers=20) as pool:
    for url, st, loc in pool.map(probe, sorted(listed)):
        src = "/".join(sorted(listed[url]))
        if st != 200:
            err(url, f"listed in {src} but returns {st}" + (f" -> {loc}" if loc else ""))
        elif (
            not re.search(r"\.\w{2,4}$", url.split("?")[0])
            and not url.split("?")[0].startswith(SITE + "/api/")
            and norm(url) not in sm_norm
            and norm(url) not in (SITE + "/", SITE + "/order/", SITE + "/mcp/")
        ):
            not_in_sitemap.setdefault(src, []).append(url)

for src, urls_ in not_in_sitemap.items():
    if len(urls_) <= 3:
        for u in urls_:
            err(u, f"listed in {src} but missing from sitemap.xml")
    else:
        err(urls_[0], f"{len(urls_)} URLs listed in {src} are missing from sitemap.xml, e.g. " + ", ".join(u[len(SITE):] for u in urls_[:4]))

# ---------------------------------------------------------------- 6. answer-readiness (warnings only)
TOPICS = {
    "safety": r"\bsafe|secur|scam|risk|verif|evidence|legit",
    "transfer process": r"transfer|hand ?over|delivery|deliver",
    "price": r"\$\s?\d",
    "payment": r"payment|\bpay\b|crypto|usdt|\bbtc\b",
    "replacement": r"replac|refund|guarantee",
}
for p in product_paths:
    body = page(p)
    if not body:
        continue
    t = text_of(re.search(r"<main.*?</main>", body, re.S).group(0) if "<main" in body else body).lower()
    missing = [k for k, pat in TOPICS.items() if not re.search(pat, t, re.I)]
    if missing:
        warn(SITE + p, "answer-readiness: page never mentions " + ", ".join(missing))

# ---------------------------------------------------------------- report
errors[:] = list(dict.fromkeys(errors))
print(f"consistency audit: {len(product_paths)} product pages, {len(listed)} llms URLs, {len(errors)} problems, {len(warnings)} warnings")
for e in errors:
    print("PROBLEM", e)
for w in warnings:
    print("WARN   ", w)
if errors or warnings:
    body = ""
    if errors:
        body += "PROBLEMS\n" + "\n".join(errors[:120])
    if warnings:
        body += ("\n\n" if body else "") + "WARNINGS (answer-readiness)\n" + "\n".join(warnings[:60])
    notify(f"⚠️ agedsocials.com consistency: {len(errors)} problems, {len(warnings)} warnings ({datetime.date.today()})", body)
