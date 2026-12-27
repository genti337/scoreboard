from unittest import TestCase
from unittest.mock import Mock
from scripts.siri import Controller, SWITCHES, display_args


class SiriTests(TestCase):
    def test_sports(self):
        saved = {"fields": {"ncaaf": True, "scrolling": True, "conf-ncaaf-BigTen": True,
                            "celebrations-enabled": True, "celebrate-college-football-NEB": True,
                            "celebrate-nfl-HOU": True}}
        args = display_args(saved, "power")
        self.assertEqual(args["conf"], ["Big Ten|ncaaf"])
        self.assertEqual(args["celebration_team"], ["college-football:NEB", "nfl:HOU"])
        self.assertEqual(args["scrolling"], "1")
        self.assertEqual(display_args(saved, "nebraska")["school_team"], "NEB")
        self.assertNotIn("NCAAF", display_args(saved, "nfl"))

    def test_league_switches(self):
        self.assertEqual(list(SWITCHES)[:6],
                         ["power", "nfl", "nebraska", "weather", "apple-tv", "countdown"])
        saved = {"fields": {"display-mode": "weather", "school-team": "NEB",
                            "nfl": True, "scrolling": True, "live-only": True}}
        for league in ("ncaaf", "ncaab", "mlb", "ncaabs"):
            with self.subTest(league=league):
                self.assertIn(league, SWITCHES)
                self.assertEqual(display_args(saved, league),
                                 {"mode": "sports", league.upper(): "1",
                                  "scrolling": "1", "live_only": "1"})

    def test_saved_modes(self):
        saved = {"fields": {"display-mode": "weather", "apple-tv-name": "TV",
                             "countdown-datetime": "2027-03-05T08:30"}, "cities": ["Austin"]}
        self.assertEqual(display_args(saved, "power")["city"], ["Austin"])
        self.assertEqual(display_args(saved, "apple-tv")["apple_tv_name"], "TV")
        self.assertEqual(display_args(saved, "countdown")["hour"], "8")
        with self.assertRaises(ValueError):
            display_args({}, "countdown")

    def test_inactive_off_and_redundant_on_are_safe(self):
        client = Controller("localhost")
        client.request = Mock(return_value={"running": True, "mode": "weather"})
        for key, value in (("nfl", False), ("weather", True), ("power", True)):
            client.change(key, value)
        self.assertEqual(client.request.call_count, 3)

    def test_mode_switch_uses_csrf(self):
        client = Controller("localhost")
        client.request = Mock(side_effect=[{"running": True, "mode": "weather"}, {},
                                           'const csrfToken = "example";', {}])
        client.change("nfl", True)
        client.request.assert_called_with("/start", json={"mode": "sports", "NFL": "1"},
                                          headers={"X-CSRF-Token": "example", "X-Replace-Display": "1"})
