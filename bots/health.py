"""Daily health check: every sitemap URL answers 200, key/AI search APIs respond, share images load, and flagship Telegram channels stay healthy. Reports only problems."""
import concurrent.futures as cf
import html
import json
import re
import time

try:
    from bots.common import SITE, fetch, notify, sitemap_entries
except ImportError:
    from common import SITE, fetch, notify, sitemap_entries

FLAGSHIP_TG_CHANNELS = (
    "BuyOldTelegramChannel",
    "BuyAgedTelegramGroups",
    "BuyOldTelegramAccounts2026",
    "StaryeKanalyTelegram",
    "StaryeChatyTelegram",
    "ChushouDianbaoQun",
    "FeijihaoTelegram",
    "EskiTelegramGruplari",
    "ShiraQanawatTelegram",
    "ComprarCanalTelegram",
)

FORBIDDEN_NON_TG_WORDS = (
    "instagram",
    "tiktok",
    "youtube",
    "twitter",
    "facebook",
    "reddit",
    "snapchat",
    "discord",
    "linkedin",
    "pinterest",
    "threads",
    "twitch",
    "onlyfans",
    "spotify",
)

EXPECTED_MCP_TOOLS = (
    "check_telegram_account_age",
    "get_telegram_asset_prices",
    "estimate_channel_value",
    "search_agedsocials",
)


def visible_text(html_body):
    """Extract visible text from HTML, stripping head/script/style/meta tags."""
    s = re.sub(r"<(head|script|style|noscript)[^>]*>.*?</\1>", " ", html_body, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def fetch_with_retries(url, *, headers=None, retries=2, retry_delay=1.0, fetch_fn=fetch, sleep_fn=time.sleep):
    """Fetch a URL, retrying on transient network/5xx failures up to `retries` times."""
    attempts = retries + 1
    status, body = 0, ""
    for attempt in range(attempts):
        if headers is not None:
            status, body = fetch_fn(url, headers=headers)
        else:
            status, body = fetch_fn(url)
        if status != 0 and status < 500:
            return status, body
        if attempt < attempts - 1 and retry_delay > 0:
            sleep_fn(retry_delay)
    return status, body


def check_page(url, fetch_fn=fetch, sleep_fn=time.sleep):
    status, body = fetch_fn(url)
    for _ in range(2):
        if status != 0:
            break
        sleep_fn(0.5)
        status, body = fetch_fn(url)
    issues = []
    if status != 200:
        issues.append(f"{status} {url}")
    elif "<title>" not in body:
        issues.append(f"no <title> {url}")
    images = re.findall(r'<meta property="og:image" content="([^"]+)"', body)[:1]
    return issues, images


def check_image(img, fetch_fn=fetch, sleep_fn=time.sleep):
    status, _ = fetch_fn(img, method="HEAD")
    for _ in range(2):
        if status != 0:
            break
        sleep_fn(0.5)
        status, _ = fetch_fn(img, method="HEAD")
    return None if status == 200 else f"{status} image {img}"


def _fetch_once_with_zero_retry(url, fetch_fn, **kwargs):
    status, body = fetch_fn(url, **kwargs) if kwargs else fetch_fn(url)
    if status == 0:
        status, body = fetch_fn(url, **kwargs) if kwargs else fetch_fn(url)
    return status, body


def check_agent_endpoints(site=SITE, fetch_fn=fetch):
    """Check checkout API, AI Agent Search API (JSON & Markdown), OpenSearch, Markdown negotiation, MCP server, and A2A agent card."""
    issues = []

    # 1. Existing checkout status API
    path = "/api/shop/status"
    status, body = _fetch_once_with_zero_retry(site + path, fetch_fn)
    if status != 200 or '"enabled"' not in body:
        issues.append(f"API {path} -> {status} {body[:120]}")

    # 2. Live AI Agent Search API (JSON)
    search_json_path = "/api/search?q=old+telegram+channel"
    status, body = _fetch_once_with_zero_retry(site + search_json_path, fetch_fn)
    if status != 200:
        issues.append(f"API {search_json_path} -> {status} {body[:120]}")
    else:
        try:
            data = json.loads(body)
        except ValueError:
            issues.append(f"API {search_json_path} -> invalid JSON")
        else:
            results = data.get("results") if isinstance(data, dict) else None
            if not isinstance(results, list) or not results:
                issues.append(f"API {search_json_path} -> empty or missing 'results'")

    # 3. Live AI Agent Markdown Search
    search_md_path = "/api/search?q=aged+telegram+account&format=md"
    status, body = _fetch_once_with_zero_retry(site + search_md_path, fetch_fn)
    if status != 200 or "agedsocials.com" not in body:
        issues.append(f"API {search_md_path} -> {status} (missing agedsocials.com)")

    # 4. Live OpenSearch descriptor
    opensearch_path = "/opensearch.xml"
    status, body = _fetch_once_with_zero_retry(site + opensearch_path, fetch_fn)
    if status != 200 or "OpenSearchDescription" not in body:
        issues.append(f"OpenSearch {opensearch_path} -> {status} (missing OpenSearchDescription)")

    # 5. Live Markdown negotiation on homepage
    status, body = _fetch_once_with_zero_retry(site + "/", fetch_fn, headers={"Accept": "text/markdown"})
    stripped = body.strip() if isinstance(body, str) else ""
    looks_html = stripped.lower().startswith(("<!doctype", "<html"))
    if status != 200 or not stripped or looks_html or "AgedSocials" not in stripped:
        issues.append(f"Markdown negotiation / -> {status} (invalid or non-Markdown response)")

    # 6. Live Remote MCP Server (POST /mcp: initialize + tools/list)
    mcp_path = "/mcp"
    mcp_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    init_payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "agedsocials-health", "version": "1.0"},
        },
    }).encode("utf-8")
    status, body = _fetch_once_with_zero_retry(
        site + mcp_path, fetch_fn, method="POST", data=init_payload, headers=mcp_headers
    )
    if status != 200:
        issues.append(f"MCP {mcp_path} initialize -> {status} {body[:120]}")
    else:
        try:
            init_data = json.loads(body)
        except ValueError:
            issues.append(f"MCP {mcp_path} initialize -> invalid JSON")
        else:
            result = init_data.get("result") if isinstance(init_data, dict) else None
            if not isinstance(result, dict) or not result.get("protocolVersion"):
                issues.append(f"MCP {mcp_path} initialize -> missing protocolVersion")

    list_payload = json.dumps({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/list",
        "params": {},
    }).encode("utf-8")
    status, body = _fetch_once_with_zero_retry(
        site + mcp_path, fetch_fn, method="POST", data=list_payload, headers=mcp_headers
    )
    if status != 200:
        issues.append(f"MCP {mcp_path} tools/list -> {status} {body[:120]}")
    else:
        try:
            list_data = json.loads(body)
        except ValueError:
            issues.append(f"MCP {mcp_path} tools/list -> invalid JSON")
        else:
            tools = (list_data.get("result") or {}).get("tools") if isinstance(list_data, dict) else None
            tool_names = {t.get("name") for t in tools if isinstance(t, dict)} if isinstance(tools, list) else set()
            missing = [name for name in EXPECTED_MCP_TOOLS if name not in tool_names]
            if missing:
                issues.append(f"MCP {mcp_path} tools/list -> missing tools: {', '.join(missing)}")

    # 7. Live A2A Agent Card
    card_path = "/.well-known/agent-card.json"
    status, body = _fetch_once_with_zero_retry(site + card_path, fetch_fn)
    if status != 200:
        issues.append(f"Agent card {card_path} -> {status} {body[:120]}")
    else:
        try:
            card_data = json.loads(body)
        except ValueError:
            issues.append(f"Agent card {card_path} -> invalid JSON")
        else:
            if not isinstance(card_data, dict) or "AgedSocials" not in body or f"{site}/mcp" not in body:
                issues.append(f"Agent card {card_path} -> missing AgedSocials or {site}/mcp")

    return issues


def check_telegram_channel(handle, *, retries=2, retry_delay=1.0, fetch_fn=fetch, sleep_fn=time.sleep):
    """Spot-check a public Telegram channel preview page (https://t.me/s/<handle>)."""
    url = f"https://t.me/s/{handle}"
    status, body = fetch_with_retries(url, retries=retries, retry_delay=retry_delay, fetch_fn=fetch_fn, sleep_fn=sleep_fn)
    if status != 200:
        return [f"TG channel @{handle} -> {status} {url}"]
    txt = visible_text(body)
    issues = []
    if "WEB5" not in txt:
        issues.append(f"TG channel @{handle}: missing WEB5")
    found = [w for w in FORBIDDEN_NON_TG_WORDS if re.search(r"\b" + re.escape(w) + r"\b", txt, re.I)]
    if found:
        issues.append(f"TG channel @{handle}: forbidden non-TG words: {', '.join(found)}")
    return issues


def check_flagship_telegram_channels(
    handles=FLAGSHIP_TG_CHANNELS,
    *,
    retries=2,
    retry_delay=1.0,
    fetch_fn=fetch,
    sleep_fn=time.sleep,
):
    issues = []
    with cf.ThreadPoolExecutor(max_workers=5) as pool:
        futs = [
            pool.submit(
                check_telegram_channel,
                h,
                retries=retries,
                retry_delay=retry_delay,
                fetch_fn=fetch_fn,
                sleep_fn=sleep_fn,
            )
            for h in handles
        ]
        for fut in futs:
            issues.extend(fut.result())
    return issues


def run_health_check(
    *,
    site=SITE,
    fetch_fn=fetch,
    sitemap_fn=sitemap_entries,
    notify_fn=notify,
    sleep_fn=time.sleep,
):
    problems = []
    entries = sitemap_fn()
    urls = [u for u, _ in entries]

    images = set()
    with cf.ThreadPoolExecutor(max_workers=12) as pool:
        for issues, imgs in pool.map(lambda u: check_page(u, fetch_fn=fetch_fn, sleep_fn=sleep_fn), urls):
            problems.extend(issues)
            images.update(imgs)

    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        for issue in pool.map(lambda img: check_image(img, fetch_fn=fetch_fn, sleep_fn=sleep_fn), sorted(images)):
            if issue:
                problems.append(issue)

    problems.extend(check_agent_endpoints(site=site, fetch_fn=fetch_fn))
    problems.extend(check_flagship_telegram_channels(fetch_fn=fetch_fn, sleep_fn=sleep_fn))

    print(
        f"checked {len(urls)} pages, {len(images)} share images, "
        f"7 agent/API endpoints, {len(FLAGSHIP_TG_CHANNELS)} flagship TG channels: "
        f"{len(problems)} problems"
    )
    for p in problems:
        print("PROBLEM", p)
    if problems:
        notify_fn(f"⚠️ agedsocials.com: {len(problems)} problems found", "\n".join(problems[:150]))
    return problems


if __name__ == "__main__":
    run_health_check()
