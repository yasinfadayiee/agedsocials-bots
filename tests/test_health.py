"""Unit tests for daily health checks (AI search APIs, Markdown negotiation, OpenSearch, and flagship Telegram channels)."""
import json
import unittest

from bots import health


class HealthBotTests(unittest.TestCase):
    def test_agent_endpoints_all_pass(self):
        def fake_fetch(url, method="GET", data=None, headers=None):
            if url.endswith("/api/shop/status"):
                return 200, '{"enabled":true}'
            if url.endswith("/api/search?q=old+telegram+channel"):
                return 200, json.dumps({"ok": True, "results": [{"title": "Old Telegram Channels"}]})
            if url.endswith("/api/search?q=aged+telegram+account&format=md"):
                return 200, "# Search\nSee https://agedsocials.com/aged-telegram-accounts/"
            if url.endswith("/opensearch.xml"):
                return 200, '<?xml version="1.0"?><OpenSearchDescription></OpenSearchDescription>'
            if url.endswith("/") and headers == {"Accept": "text/markdown"}:
                return 200, "# AgedSocials — Pure Telegram Assets\n"
            if url.endswith("/mcp") and method == "POST":
                req = json.loads(data.decode("utf-8"))
                if req.get("method") == "initialize":
                    return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}})
                if req.get("method") == "tools/list":
                    tools = [{"name": n} for n in health.EXPECTED_MCP_TOOLS]
                    return 200, json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": tools}})
            if url.endswith("/.well-known/agent-card.json"):
                return 200, json.dumps({"name": "AgedSocials", "interfaces": [{"url": "https://agedsocials.com/mcp"}]})
            return 404, "not found"

        issues = health.check_agent_endpoints(site="https://agedsocials.com", fetch_fn=fake_fetch)
        self.assertEqual(issues, [])

    def test_agent_endpoints_catch_failures(self):
        def fake_fetch(url, method="GET", data=None, headers=None):
            if url.endswith("/api/shop/status"):
                return 503, "down"
            if url.endswith("/api/search?q=old+telegram+channel"):
                return 200, json.dumps({"ok": True, "results": []})
            if url.endswith("/api/search?q=aged+telegram+account&format=md"):
                return 200, "# Empty search output"
            if url.endswith("/opensearch.xml"):
                return 200, "<xml>wrong</xml>"
            if url.endswith("/") and headers == {"Accept": "text/markdown"}:
                return 200, "<!doctype html><html><title>AgedSocials</title></html>"
            if url.endswith("/mcp") and method == "POST":
                req = json.loads(data.decode("utf-8"))
                if req.get("method") == "initialize":
                    return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}})
                if req.get("method") == "tools/list":
                    return 200, json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "search_agedsocials"}]}})
            if url.endswith("/.well-known/agent-card.json"):
                return 200, json.dumps({"name": "WrongBrand"})
            return 404, ""

        issues = health.check_agent_endpoints(site="https://agedsocials.com", fetch_fn=fake_fetch)
        self.assertEqual(len(issues), 8)
        self.assertTrue(any("/api/shop/status" in i for i in issues))
        self.assertTrue(any("empty or missing 'results'" in i for i in issues))
        self.assertTrue(any("format=md" in i for i in issues))
        self.assertTrue(any("opensearch.xml" in i for i in issues))
        self.assertTrue(any("Markdown negotiation" in i for i in issues))
        self.assertTrue(any("initialize -> missing protocolVersion" in i for i in issues))
        self.assertTrue(any("missing tools:" in i for i in issues))
        self.assertTrue(any("agent-card.json" in i for i in issues))

    def test_agent_search_invalid_json(self):
        def fake_fetch(url, method="GET", data=None, headers=None):
            if url.endswith("/api/search?q=old+telegram+channel"):
                return 200, "{not-json"
            if url.endswith("/api/shop/status"):
                return 200, '{"enabled":true}'
            if url.endswith("/api/search?q=aged+telegram+account&format=md"):
                return 200, "agedsocials.com"
            if url.endswith("/opensearch.xml"):
                return 200, "<OpenSearchDescription/>"
            if url.endswith("/") and headers == {"Accept": "text/markdown"}:
                return 200, "# AgedSocials"
            if url.endswith("/mcp") and method == "POST":
                req = json.loads(data.decode("utf-8"))
                if req.get("method") == "initialize":
                    return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}})
                if req.get("method") == "tools/list":
                    tools = [{"name": n} for n in health.EXPECTED_MCP_TOOLS]
                    return 200, json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": tools}})
            if url.endswith("/.well-known/agent-card.json"):
                return 200, json.dumps({"name": "AgedSocials", "mcp": "https://agedsocials.com/mcp"})
            return 404, ""

        issues = health.check_agent_endpoints(site="https://agedsocials.com", fetch_fn=fake_fetch)
        self.assertEqual(len(issues), 1)
        self.assertIn("invalid JSON", issues[0])

    def test_check_page_retries_once_on_status_zero(self):
        calls = []

        def flaky_fetch(url):
            calls.append(url)
            if len(calls) == 1:
                return 0, "transient timeout"
            return 200, '<html><head><title>OK</title><meta property="og:image" content="https://agedsocials.com/og.png"></head></html>'

        issues, images = health.check_page("https://agedsocials.com/", fetch_fn=flaky_fetch, sleep_fn=lambda _: None)
        self.assertEqual(issues, [])
        self.assertEqual(images, ["https://agedsocials.com/og.png"])
        self.assertEqual(len(calls), 2)

    def test_telegram_channel_ignores_head_twitter_meta_and_checks_visible_text(self):
        html_body = (
            '<html><head><meta name="twitter:card" content="summary">'
            '<meta property="twitter:site" content="@Telegram"></head>'
            '<body><div class="tgme_widget_message_text">'
            'Buy old Telegram channels. Promo code WEB5 for 5% off + 72h warranty.'
            '</div></body></html>'
        )
        issues = health.check_telegram_channel(
            "BuyOldTelegramChannel",
            fetch_fn=lambda url: (200, html_body),
            sleep_fn=lambda _: None,
        )
        self.assertEqual(issues, [])

    def test_telegram_channel_flags_missing_web5_and_forbidden_words(self):
        html_body = (
            "<html><head></head><body>"
            "<p>Buy aged Instagram and TikTok accounts here!</p>"
            "</body></html>"
        )
        issues = health.check_telegram_channel(
            "BadChannel",
            fetch_fn=lambda url: (200, html_body),
            sleep_fn=lambda _: None,
        )
        self.assertEqual(len(issues), 2)
        self.assertTrue(any("missing WEB5" in i for i in issues))
        self.assertTrue(any("instagram" in i and "tiktok" in i for i in issues))

    def test_telegram_channel_retries_twice_on_transient_timeout(self):
        calls = []
        sleeps = []

        def flaky_fetch(url):
            calls.append(url)
            if len(calls) < 3:
                return 0, "timed out"
            return 200, "<html><body>Telegram channels code WEB5</body></html>"

        issues = health.check_telegram_channel(
            "BuyOldTelegramChannel",
            retries=2,
            retry_delay=0.5,
            fetch_fn=flaky_fetch,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(issues, [])
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [0.5, 0.5])

    def test_telegram_channel_reports_failure_after_exhausting_retries(self):
        calls = []

        def failing_fetch(url):
            calls.append(url)
            return 0, "timed out"

        issues = health.check_telegram_channel(
            "BuyOldTelegramChannel",
            retries=2,
            retry_delay=0.1,
            fetch_fn=failing_fetch,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(issues), 1)
        self.assertIn("-> 0", issues[0])

    def test_flagship_channel_list_contains_all_ten(self):
        self.assertEqual(len(health.FLAGSHIP_TG_CHANNELS), 10)
        expected = {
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
        }
        self.assertEqual(set(health.FLAGSHIP_TG_CHANNELS), expected)


if __name__ == "__main__":
    unittest.main()
