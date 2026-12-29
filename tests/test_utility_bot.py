"""Unit tests for the AgedSocials Telegram utility bot."""
import unittest

from bots.utility_bot import dispatch_message, estimate_age


class UtilityBotTests(unittest.TestCase):
    def test_start_and_help(self):
        out = dispatch_message("/start")
        self.assertIn("/age", out)
        self.assertIn("/transfer", out)
        self.assertIn("/search", out)
        self.assertIn("agedsocials.com/telegram-account-age-checker/", out)
        self.assertIn("[TG-UTILBOT]", out)

    def test_age_estimation(self):
        est = estimate_age(100000000)
        self.assertEqual(est["status"], "interpolated")
        self.assertTrue(est["estimated_date"].startswith("2015-"))
        msg = dispatch_message("/age 100000000")
        self.assertIn("Estimated creation date: 2015-", msg)
        self.assertIn("[TG-UTILBOT]", msg)
        bad = dispatch_message("/age nope")
        self.assertIn("numeric Telegram User ID", bad)

    def test_transfer_checklist(self):
        msg = dispatch_message("/transfer")
        self.assertIn("7 days", msg)
        self.assertIn("Transfer Ownership", msg)
        self.assertIn("[TG-UTILBOT]", msg)

    def test_search_checker(self):
        short_msg = dispatch_message("/search tg")
        self.assertIn("at least 4 characters", short_msg)
        ok_msg = dispatch_message("/search @socialstore_pro")
        self.assertIn("passes length & format checks", ok_msg)
        self.assertIn("[TG-UTILBOT]", ok_msg)


if __name__ == "__main__":
    unittest.main()
