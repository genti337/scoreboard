import asyncio
import unittest
from unittest.mock import patch

from scripts import tv_sports as sports


def event():
    return {"id": "123", "competitions": [{
        "status": {"type": {"state": "in", "shortDetail": "3:12 - 4th"}},
        "situation": {"possession": "1", "shortDownDistanceText": "3rd & 4"},
        "competitors": [
            {"homeAway": "home", "score": "20", "team": {"id": "1", "abbreviation": "KC",
             "displayName": "Kansas City Chiefs", "name": "Chiefs"}},
            {"homeAway": "away", "score": "17", "team": {"id": "2", "abbreviation": "BUF",
             "displayName": "Buffalo Bills", "name": "Bills"}}]}]}


class SportsTest(unittest.IsolatedAsyncioTestCase):
    @patch.object(sports, "games", return_value=[event()])
    def test_both_teams_required(self, games):
        self.assertFalse(sports.lookup("nfl", "", ["Bills", "Jets"]))
        self.assertFalse(sports.lookup("nfl", "", ["Bills", "KCC"]))
        card, = sports.lookup("nfl", "", ["NFL: Buffalo Bills", "Kansas City Chiefs"])
        self.assertEqual((card["home_score"], card["away_abbr"], card["extra"]),
                         ("20", "BUF", "3rd & 4"))
        with patch.object(sports.requests, "get") as get:
            get.return_value.json.return_value = event()
            self.assertEqual(sports.lookup("nfl", "123", []), [card])

    @patch.object(sports, "games", return_value=[event()])
    async def test_ambiguous_and_channel_change(self, games):
        feed = sports.SportsFeed()
        self.assertIsNone(await feed.fetch(["Bills", "Chiefs"]))
        games.side_effect = lambda league: [event()] if league == "nfl" else []
        title = "Chiefs vs. Bills"
        self.assertIsNone(feed.current(title))
        with patch.object(sports, "poll_game") as poll, patch.object(sports.FootballTimeouts, "update"):
            await asyncio.wait_for(feed.task, timeout=5)
            poll.assert_awaited_once()
        self.assertEqual(feed.current(title)["away_score"], "17")
        self.assertIsNone(feed.current("News"))

    def test_pregame(self):
        game = event()
        game["competitions"][0]["status"]["type"]["state"] = "pre"
        self.assertEqual(sports.card("nfl", game)["home_score"], "-")
