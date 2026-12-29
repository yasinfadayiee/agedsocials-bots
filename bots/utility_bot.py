"""Zero-dependency Telegram utility bot for AgedSocials.

Commands:
  /start, /help   — Command list & web age-checker link
  /age <id>       — Estimate Telegram account creation month/year from numeric user ID
  /transfer       — 7-day Telegram 2FA + ownership handover safety checklist
  /search <query> — Check Telegram Global Search indexing rules for a title or @username

Usage:
  UTIL_BOT_TOKEN=<token> python bots/utility_bot.py          # long-polling loop
  UTIL_BOT_TOKEN=<token> python bots/utility_bot.py --once   # single getUpdates poll
  python bots/utility_bot.py --self-test                     # offline smoke test
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ANCHORS: list[tuple[int, str]] = [
    (2768409, "2013-11-01"),
    (7679610, "2013-12-31"),
    (11538514, "2014-01-31"),
    (15835244, "2014-02-20"),
    (23646077, "2014-02-26"),
    (38015510, "2014-03-01"),
    (44634663, "2014-05-05"),
    (46145305, "2014-05-15"),
    (54845238, "2014-09-20"),
    (63263518, "2014-10-27"),
    (101260938, "2015-03-06"),
    (101323197, "2015-03-12"),
    (103151531, "2015-06-04"),
    (103258382, "2015-05-27"),
    (109393468, "2015-08-08"),
    (111220210, "2015-04-20"),
    (112594714, "2015-08-15"),
    (116812045, "2015-07-24"),
    (122600695, "2015-07-24"),
    (124872445, "2015-08-18"),
    (125828524, "2015-10-04"),
    (130029930, "2015-09-03"),
    (133909606, "2015-10-07"),
    (143445125, "2015-12-01"),
    (148670295, "2016-01-07"),
    (152079341, "2016-01-21"),
    (157242073, "2015-11-06"),
    (171295414, "2016-03-08"),
    (181783990, "2016-04-09"),
    (222021233, "2016-06-08"),
    (225034354, "2016-06-18"),
    (278941742, "2016-09-09"),
    (285253072, "2016-10-18"),
    (294851037, "2016-11-20"),
    (297621225, "2016-12-15"),
    (328594461, "2016-12-28"),
    (337808429, "2017-02-21"),
    (341546272, "2017-02-22"),
    (352940995, "2017-02-23"),
    (369669043, "2017-03-30"),
    (400169472, "2017-07-30"),
    (805158066, "2019-07-15"),
    (1974255900, "2021-10-12"),
    (5027000000, "2021-12-15"),
    (5170000000, "2022-02-15"),
    (5351000000, "2022-05-15"),
    (5469000000, "2022-08-15"),
    (5720000000, "2022-11-15"),
    (5870000000, "2023-02-15"),
    (6001000000, "2023-05-15"),
    (6523000000, "2023-08-15"),
    (6647000000, "2023-11-15"),
    (6718000000, "2024-02-15"),
    (7095000000, "2024-05-15"),
    (7358000000, "2024-08-15"),
    (7665000000, "2024-11-15"),
    (7908000000, "2025-03-31"),
    (8190000000, "2025-08-15"),
    (8355000000, "2025-11-15"),
]

SALES_CTA = "https://t.me/SocialStore_pro?text=Hi%20SocialStore%20(WEB5)%20[TG-UTILBOT]"
SEARCH_CTA = (
    "https://t.me/SocialStore_pro?text=Hi%20SocialStore%2C%20I%20need%20an%20aged%20Telegram%20"
    "channel%20for%20search%20(WEB5)%20[TG-UTILBOT]"
)


def _anchor_points() -> list[tuple[int, int]]:
    pts = []
    for uid, dstr in ANCHORS:
        ts = int(dt.datetime.strptime(dstr, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp())
        pts.append((uid, ts))
    return pts


POINTS = _anchor_points()


def estimate_age(user_id: int) -> dict:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("user_id must be a positive integer")
    if user_id <= POINTS[0][0]:
        ts = POINTS[0][1]
        return {
            "user_id": user_id,
            "status": "before_or_at_first_anchor",
            "estimated_date": dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime("%Y-%m"),
        }
    if user_id > POINTS[-1][0]:
        ts = POINTS[-1][1]
        return {
            "user_id": user_id,
            "status": "above_last_anchor",
            "estimated_date": f"after {dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime('%Y-%m')}",
        }
    for (id0, ts0), (id1, ts1) in zip(POINTS, POINTS[1:]):
        if id0 <= user_id <= id1:
            ratio = 0.0 if id1 == id0 else (user_id - id0) / (id1 - id0)
            est_ts = round(ts0 + ratio * (ts1 - ts0))
            return {
                "user_id": user_id,
                "status": "interpolated",
                "estimated_date": dt.datetime.fromtimestamp(est_ts, tz=dt.timezone.utc).strftime("%Y-%m"),
                "window_start": dt.datetime.fromtimestamp(ts0, tz=dt.timezone.utc).strftime("%Y-%m"),
                "window_end": dt.datetime.fromtimestamp(ts1, tz=dt.timezone.utc).strftime("%Y-%m"),
            }
    raise RuntimeError("Unable to bracket user_id")


def handle_start() -> str:
    return (
        "AgedSocials Telegram Verification Tools\n\n"
        "Commands:\n"
        "• /age <numeric_id> — Estimate Telegram account creation month/year\n"
        "• /transfer — 7-day 2FA & native ownership transfer safety checklist\n"
        "• /search <title or @username> — Check Telegram Global Search indexing rules\n\n"
        "Web checker: https://agedsocials.com/telegram-account-age-checker/\n"
        f"Need pre-verified aged Telegram assets? {SALES_CTA}"
    )


def handle_age(arg: str) -> str:
    m = re.search(r"\b(\d{5,15})\b", arg or "")
    if not m:
        return (
            "Send a numeric Telegram User ID, e.g.:\n"
            "/age 123456789\n\n"
            "Browser checker: https://agedsocials.com/telegram-account-age-checker/"
        )
    uid = int(m.group(1))
    est = estimate_age(uid)
    window = ""
    if est.get("window_start") and est.get("window_end"):
        window = f" (anchor window: {est['window_start']} to {est['window_end']})"
    return (
        f"Telegram User ID: {uid}\n"
        f"Estimated creation date: {est['estimated_date']}{window}\n"
        "Note: Pair ID estimates with Telegram's native first-contact Joined date.\n\n"
        "Full checker & table: https://agedsocials.com/telegram-account-age-checker/\n"
        f"Buy verified aged Telegram accounts/channels/groups: {SALES_CTA}"
    )


def handle_transfer() -> str:
    return (
        "Telegram Safe Ownership Transfer Checklist (7-Day 2FA Rule)\n\n"
        "1. Enable Two-Step Verification (Cloud Password) on your account at least 7 days before receiving ownership.\n"
        "2. Keep your active Telegram session logged in for at least 24 hours on the receiving device.\n"
        "3. Never share passwords, login codes, or recovery emails — Telegram transfers channels & groups natively.\n"
        "4. Seller adds you as Administrator with all rights, then runs Transfer Ownership so your role shows 'Owner'.\n"
        "5. Immediately remove the previous owner from Admins, revoke old invite links, and audit connected bots.\n"
        "6. For aged accounts: change 2FA password immediately and terminate old sessions after the 24-hour lock.\n\n"
        "Full transfer checker: https://agedsocials.com/telegram-ownership-transfer-checker/\n"
        f"Verified handovers (314 deals, 48h warranty): {SALES_CTA}"
    )


def handle_search(arg: str) -> str:
    raw = (arg or "").strip()
    if not raw:
        return (
            "Send a channel title or @username to check Telegram Global Search rules, e.g.:\n"
            "/search @my_crypto_news\n"
            "/search Old Telegram Channels"
        )
    notes = []
    if raw.startswith("@"):
        handle = raw[1:]
        if len(handle) < 5:
            notes.append("• Username too short: public Telegram usernames require at least 5 characters.")
        elif not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", handle):
            notes.append("• Username format warning: start with a letter and use only letters, digits, and underscores (5–32 chars).")
        else:
            notes.append(f"• Username @{handle} passes length & format checks ({len(handle)} chars).")
    else:
        if len(raw) < 4:
            notes.append("• Title too short: Telegram Global Search typically requires at least 4 characters to match queries.")
        if len(raw) > 32:
            notes.append(f"• Front-load keywords: title is {len(raw)} chars; place your main search phrase in the first 32 characters.")
        else:
            notes.append(f"• Title length ({len(raw)} chars) fits cleanly inside the primary 32-char display window.")
    notes.extend([
        "• Make the channel/group Public with an active @username and clean non-spam post history.",
        "• Older creation years + matching exact-phrase title/username help visibility in Telegram Global Search.",
    ])
    return (
        f"Telegram Global Search Check: {raw}\n\n"
        + "\n".join(notes)
        + f"\n\nNeed an aged Telegram channel ready for search? {SEARCH_CTA}"
    )


def dispatch_message(text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        return handle_start()
    parts = clean.split(None, 1)
    cmd = parts[0].split("@", 1)[0].lower()
    arg = parts[1] if len(parts) > 1 else ""
    if cmd in ("/start", "/help"):
        return handle_start()
    if cmd == "/age":
        return handle_age(arg)
    if cmd == "/transfer":
        return handle_transfer()
    if cmd == "/search":
        return handle_search(arg)
    if re.fullmatch(r"\d{5,15}", clean):
        return handle_age(clean)
    return handle_start()


def tg_call(token: str, method: str, payload: dict | None = None, timeout: int = 35) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_poll(token: str, once: bool = False) -> None:
    offset = 0
    while True:
        try:
            res = tg_call(token, "getUpdates", {"offset": offset, "timeout": 1 if once else 25})
            for upd in res.get("result", []):
                offset = max(offset, upd["update_id"] + 1)
                msg = upd.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                text = msg.get("text") or ""
                if chat_id and text:
                    reply = dispatch_message(text)
                    tg_call(
                        token,
                        "sendMessage",
                        {"chat_id": chat_id, "text": reply, "disable_web_page_preview": True},
                    )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"Poll warning: {exc}", file=sys.stderr)
            if once:
                break
            time.sleep(3)
        if once:
            break


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AgedSocials Telegram Utility Bot")
    parser.add_argument("--once", action="store_true", help="Run one getUpdates poll and exit")
    parser.add_argument("--self-test", action="store_true", help="Run offline command checks and exit")
    args = parser.parse_args(argv)
    if args.self_test:
        assert "2015-" in dispatch_message("/age 100000000")
        assert "7-Day 2FA" in dispatch_message("/transfer")
        assert "[TG-UTILBOT]" in dispatch_message("/search Old Telegram Channels")
        print("UTILITY_BOT_SELF_TEST_OK")
        return 0
    token = os.environ.get("UTIL_BOT_TOKEN", "").strip()
    if not token:
        print("Set UTIL_BOT_TOKEN to run the utility bot.", file=sys.stderr)
        return 2
    run_poll(token, once=args.once)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
