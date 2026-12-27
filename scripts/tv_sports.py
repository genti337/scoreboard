"""Match Apple TV broadcast titles locally against ESPN scoreboard entries."""
import asyncio
import re
import requests

LEAGUES = {
    "nfl": ("football", "NFL"),
    "college-football": ("football", "NCAAF"),
    "nba": ("basketball", "NBA"),
    "mens-college-basketball": ("basketball", "NCAAB"),
    "womens-college-basketball": ("basketball", "NCAAW"),
    "mlb": ("baseball", "MLB"),
    "college-baseball": ("baseball", "NCAA Baseball"),
}
SEPARATOR = re.compile(r"\s+(?:at|vs?\.?|versus|@)\s+", re.I)


def scoreboard_url(league):
    sport, _ = LEAGUES[league]
    return f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard"


def games(league):
    params = {"limit": 500}
    if league in ("college-football", "mens-college-basketball", "womens-college-basketball"):
        params["groups"] = 80 if league == "college-football" else 50
    response = requests.get(scoreboard_url(league),
                            params=params, timeout=6)
    response.raise_for_status()
    return response.json().get("events", [])


def words(text):
    return " " + " ".join(re.findall("[a-z0-9]+", text.lower())) + " "


def matches(team, side):
    return any(words(name) in words(side) for name in
               (team.get(key) for key in ("displayName", "shortDisplayName", "location", "name", "abbreviation"))
               if name and len(name) >= 2)


def latest_drive(situation):
    """Forward only the play fields used by the football celebration detector."""
    play = situation.get("lastPlay")
    if not isinstance(play, dict) or not play.get("id"):
        return {"plays": []}

    def obj(value):
        return value if isinstance(value, dict) else {}

    def team_id(source):
        return {"id": str(obj(source.get("team")).get("id") or "")}

    start, end = obj(play.get("start")), obj(play.get("end"))
    kind = str(obj(play.get("type")).get("text") or "")
    result = str(obj(play.get("drive")).get("result") or "").upper()
    return {"result": result, "last_type": kind.lower(), "plays": [{
        "id": str(play["id"]), "type": {"text": kind}, "text": str(play.get("text") or ""),
        "team": team_id(play), "scoringPlay": bool(play.get("scoringPlay") or play.get("scoreValue")),
        "start": {"team": team_id(start), "down": start.get("down")},
        "end": {"team": team_id(end)}
    }]}


def card(league, event):
    comp = event["competitions"][0]
    status = comp["status"]["type"]
    state = status["state"]
    situation = comp.get("situation") or {}
    extra = ""
    if state == "in":
        extra = situation.get("shortDownDistanceText") or situation.get("downDistanceText", "")
        if "outs" in situation:
            extra = f'{situation["outs"]} OUT  ' + " ".join(
                str(i) for i, key in enumerate(("onFirst", "onSecond", "onThird"), 1) if situation.get(key))
    event_id = str(event["id"])
    if not re.fullmatch("[0-9]{1,15}", event_id) or state not in ("pre", "in", "post"):
        raise ValueError("Invalid game")
    result = dict(event_id=event_id, league=league, label=LEAGUES[league][1] + (" LIVE" if state == "in" else ""),
                  state=state, clock=status.get("shortDetail") or status.get("description", ""),
                  extra=extra or {"pre": "UP NEXT", "post": "FINAL"}.get(state, "ESPN"),
                  possession=str(situation.get("possession") or ""))
    for entry in comp["competitors"]:
        team = entry["team"]
        side = entry["homeAway"]
        abbr = team["abbreviation"]
        if not re.fullmatch("[A-Za-z0-9&.-]{1,12}", abbr):
            raise ValueError("Invalid team abbreviation")
        result[side + "_abbr"] = abbr
        result[side + "_id"] = str(team["id"]) if str(team.get("id")).isdigit() else ""
        color = team.get("color") or ""
        result[side + "_color"] = color if re.fullmatch("[a-fA-F0-9]{6}", color) else ""
        result[side + "_score"] = "-" if state == "pre" else str(entry.get("score", "-"))
    for side in ("away", "home"):
        if not result.get(side + "_abbr") or (state != "pre" and not result[side + "_score"].isdigit()):
            raise ValueError("Incomplete matchup")
    if league in ("nfl", "college-football") and state != "pre":
        result["drive"] = latest_drive(situation)
    if league in ("nfl", "college-football") and state == "in":
        # Timeout counts must still change when stabilize_spot holds the field.
        for side in ("away", "home"):
            count = situation.get(side + "Timeouts")
            if type(count) is int and 0 <= count <= 3:
                result[side + "_timeouts"] = count
        # Keep ESPN's field names so both displays use the same football parser.
        field = {"date": comp.get("date", event.get("date", "")),
                 "status": comp["status"], "competitors": []}
        field["situation"] = {k: situation[k] for k in (
            "possession", "possessionText", "yardLine", "shortDownDistanceText",
            "downDistanceText", "down", "distance", "isGoalToGo") if k in situation}
        for entry in comp["competitors"]:
            side = entry["homeAway"]
            team = entry["team"]
            field["competitors"].append({
                "homeAway": side, "score": result[side + "_score"],
                "records": entry.get("records") or entry.get("record") or [],
                "curatedRank": entry.get("curatedRank") or {},
                "team": {"id": result[side + "_id"], "abbreviation": result[side + "_abbr"],
                         "color": result[side + "_color"], "alternateColor": team.get("alternateColor") or ""}
            })
        result["football"] = {"id": event_id, "status": event.get("status", {}), "competitions": [field]}
    return result


def lookup(league, selection, sides):
    try:
        if selection:
            if not re.fullmatch("[0-9]{1,15}", selection):
                return []
            response = requests.get(f"{scoreboard_url(league)}/{selection}", timeout=6)
            response.raise_for_status()
            game = card(league, response.json())
            return [game] if game["event_id"] == selection else []
        found = []
        for event in games(league):
            comp = event["competitions"][0]
            if comp["status"]["type"]["state"] != "in" or len(comp["competitors"]) != 2:
                continue
            a, b = [entry["team"] for entry in comp["competitors"]]
            if any(matches(a, left) and matches(b, right) for left, right in (sides, sides[::-1])):
                found.append(card(league, event))
        return found
    except (requests.RequestException, KeyError, ValueError, TypeError, IndexError, AttributeError):
        return []


def scoring_label(drive):
    """Describe the completed play in the field's ten-character status slot."""
    kind = drive.get("last_type", "")
    if not kind or any(word in kind for word in ("miss", "blocked", "failed", "no good", "no play")):
        return ""
    if "touchdown" in kind:
        return "TOUCHDOWN"
    if "safety" in kind:
        return "SAFETY"
    scored = "good" in kind or any(play.get("scoringPlay") for play in drive["plays"])
    if not scored:
        return ""
    if "field goal" in kind:
        return "FG GOOD"
    if "extra point" in kind or "pat good" in kind:
        return "PAT GOOD"
    if any(term in kind for term in ("two-point", "two point", "2pt", "conversion")):
        return "2-PT GOOD"
    return "SCORE"


def stabilize_spot(game, previous=None):
    """Ignore stale timeout coordinates without delaying clock or score updates."""
    if "football" not in game or game["state"] != "in":
        return
    comp = game["football"]["competitions"][0]
    situation = comp["situation"]
    down = situation.get("down")
    yard = situation.get("yardLine")
    play = game["drive"].get("last_type", "")
    timeout = "timeout" in play or "time out" in play
    valid_down = type(down) is int and 1 <= down <= 4
    if down is None:
        label = situation.get("shortDownDistanceText") or situation.get("downDistanceText") or ""
        valid_down = bool(re.match(r"^(1st|2nd|3rd|4th)\b", str(label), re.I))
    # A score often arrives with down = -1. Do not revive the previous
    # line of scrimmage or override a new kickoff, try, or period status.
    status = comp["status"]["type"]
    period_end = re.match(r"end of ([1-4])(?:st|nd|rd|th)\b", str(status.get("shortDetail", "")), re.I)
    # ESPN can keep STATUS_IN_PROGRESS throughout the halftime break.
    if (status.get("name") == "STATUS_HALFTIME" or
            any(re.fullmatch(r"half[ -]?time|end of (?:2nd|second)(?: quarter)?|end of (?:1st|first) half",
                             str(status.get(key, "")).strip(), re.I)
                for key in ("shortDetail", "detail", "description"))):
        comp["status"] = {**comp["status"], "type": {**status, "shortDetail": "Halftime"}}
        comp["situation"] = {}
        game.update(clock="Halftime", extra="Halftime", possession="")
        return
    if period_end:
        comp["situation"] = {"shortDownDistanceText": "END Q" + period_end.group(1)}
        return
    if not timeout and valid_down and (type(yard) is int and 0 <= yard <= 100
                                      or situation.get("possessionText")):
        return

    special = any(str(status.get(k, "")).lower().startswith(
        ("kickoff", "kick off", "pat", "extra point", "two-point", "2-point",
         "half", "end of", "delay", "suspend")) for k in ("shortDetail", "detail", "description"))
    if not valid_down and not special:
        label = scoring_label(game["drive"])
        if label and all(situation.get(k) in (None, "", "--", "-", "N/A")
                         for k in ("shortDownDistanceText", "downDistanceText")):
            comp["situation"] = {"shortDownDistanceText": label}
            return

    # Only carry field data within the same possession. Drop an untrusted
    # marker when joining during a timeout or after a change of possession.
    held = {}
    if (previous and "football" in previous and previous["state"] == "in"
            and all(previous[k] == game[k] for k in ("league", "event_id", "away_score", "home_score"))):
        old = previous["football"]["competitions"][0]["situation"]
        if old.get("possession") and (not situation.get("possession")
                                      or old["possession"] == situation["possession"]):
            held = old.copy()
    if held:
        comp["situation"] = held
    else:
        situation.pop("yardLine", None)
        situation.pop("possessionText", None)


def second_half_plays(game):
    """Check a mid-half join once, without downloading drives on routine polls."""
    url = scoreboard_url(game["league"]).removesuffix("scoreboard") + "summary"
    try:
        response = requests.get(url, params={"event": game["event_id"]}, timeout=5)
        response.raise_for_status()
        drives = response.json()["drives"]
        history = list(drives["previous"]) + [drives.get("current") or {}]
        plays = [dict(p, drive_team=str((drive.get("team") or {}).get("id") or ""))
                 for drive in history for p in drive.get("plays", [])
                 if p.get("period", {}).get("number") in (3, 4)]
        if not plays:
            return None
        return [p for p in plays if p.get("type", {}).get("text", "").lower() == "timeout"]
    except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError):
        return None


SIDES = ("away", "home")


def timeout_caller(game, play):
    """Return the caller, timeout number, and whether to count the play."""
    text = str(play.get("text") or "").lower()
    if re.search(r"\b(officials?|media|tv|injury|two[ -]minute|replay|review|uncharged)\b|no timeout", text):
        return None
    number = re.search(r"timeout\s*(?:#|no\.?)\s*(\d+)", text)
    ordinal = int(number[1]) if number and len(number[1]) < 3 else 0
    if ordinal > 3:
        return None
    # ESPN summaries often omit team.id. The offense at the start of the
    # play may be the opponent, especially on late defensive timeouts.
    caller = re.search(r"timeout(?:\s*(?:#|no\.?)\s*\d+)?\s+(?:by\s+)?([\w&.-]+)", text)
    team_id = str((play.get("team") or {}).get("id") or "")
    side = next((s for s in SIDES if caller and caller[1].upper() == game[s + "_abbr"].upper()), None)
    if not side and team_id:
        side = next((s for s in SIDES if team_id == game[s + "_id"]), None)
    if not side:
        participants = [str(t.get("id")) for t in play.get("teamParticipants") or []
                        if isinstance(t, dict) and t.get("timeout") is True]
        side = next((s for s in SIDES if game[s + "_id"] in participants), None)
    if not side:
        return None
    explicit = bool(number or re.search(r"\b(charged timeout|timeout charged|team timeout)\b", text))
    if not explicit and game["league"] == "college-football":
        if re.search(r"clock 0?2:00\b", text):
            return None
        # On a defensive stop ESPN names the caller but the opponent keeps
        # the drive. A change of possession (e.g. a punt) is not this case.
        offense = play.get("drive_team")
        end = str(((play.get("end") or {}).get("team") or {}).get("id") or "")
        opponent = "home" if side == "away" else "away"
        if offense and end and end != offense:
            return None
        defensive = offense and offense == end == game[opponent + "_id"]
        return side, ordinal, bool(defensive)
    return side, ordinal, explicit


class FootballTimeouts:
    """Reconcile counter and play evidence independently for each half."""
    def __init__(self):
        self.key = None
        self.seen = set()
        self.charges = {}
        self.offset = {}
        self.last_raw = {}
        self.remaining = {}
        self.offense = ""

    def record(self, game, play):
        key = str(play.get("id") or "")
        caller = timeout_caller(game, play)
        if not key or key in self.seen or not caller:
            return
        self.seen.add(key)
        side, ordinal, explicit = caller
        if explicit:
            # Numbered plays are cumulative, even when earlier polls were missed.
            count = max(self.charges[side], ordinal) if ordinal else self.charges[side] + 1
            self.charges[side] = min(3, count)
        return side

    async def update(self, game):
        if "football" not in game or game["state"] != "in":
            return
        period = game["football"]["competitions"][0]["status"].get("period")
        if period not in (1, 2, 3, 4):
            return  # Leave overtime to ESPN.
        key = (game["league"], game["event_id"], period >= 3)
        raw = {s: game[s + "_timeouts"] for s in SIDES if s + "_timeouts" in game}
        if self.key != key:
            crossed_half = key[2] and self.key == (*key[:2], False)
            self.offense = ""
            self.key = key
            self.seen.clear()
            self.charges = dict.fromkeys(SIDES, 0)
            self.remaining.clear()
            self.last_raw.clear()
            self.offset.clear()
            stale = crossed_half
            if key[2] and not crossed_half and any(n < 3 for n in raw.values()):
                history = await asyncio.to_thread(second_half_plays, game)
                if history is not None:
                    possible = dict.fromkeys(SIDES, 0)
                    for play in history:
                        side = self.record(game, play)
                        if side:
                            possible[side] += 1
                    # A mid-half join must not blindly grant three timeouts.
                    # A pair reporting more uses than possible is stale.
                    stale = any(3 - n > possible[s] for s, n in raw.items())
            if stale:
                self.remaining = dict.fromkeys(SIDES, 3)
                # A missing first sample can be followed by the old counters.
                self.offset = {s: None for s in SIDES}

        drive = game["drive"]
        if drive.get("last_type") == "timeout":
            for play in drive["plays"]:
                self.record(game, dict(play, drive_team=self.offense))
        else:
            self.offense = game.get("possession", "")
        for side in SIDES:
            if side in raw:
                n = raw[side]
                if self.offset.get(side, 0) is None:
                    self.offset[side] = 3 - n
                if n > self.last_raw.get(side, n):
                    self.offset.pop(side, None)  # ESPN refreshed the baseline.
                self.last_raw[side] = n
                self.remaining[side] = n + self.offset.get(side, 0)
            if side in self.remaining or self.charges[side]:
                # A delayed counter and a play can describe the same timeout.
                # Compare totals instead of subtracting both from the display.
                game[side + "_timeouts"] = min(self.remaining.get(side, 3), 3 - self.charges[side])


async def poll_game(league, event_id, publish, *, initial=None, timeouts=None):
    timeouts = timeouts or FootballTimeouts()
    loop = asyncio.get_running_loop()
    previous = initial
    if initial is not None:
        await asyncio.sleep(10)
    while True:
        started = loop.time()
        result = await asyncio.to_thread(lookup, league, event_id, [])
        if result:
            stabilize_spot(result[0], previous)
            await timeouts.update(result[0])
            previous = result[0]
            publish(previous)
            if result[0]["state"] == "post":
                return
        await asyncio.sleep(max(0, started + 10 - loop.time()))


class SportsFeed:
    def __init__(self):
        self.key = None
        self.task = None
        self.game = None

    async def fetch(self, sides):
        batches = await asyncio.gather(*(asyncio.to_thread(lookup, league, "", sides)
                                         for league in LEAGUES))
        games_found = [game for batch in batches for game in batch]
        return games_found[0] if len(games_found) == 1 else None

    def save(self, game):
        self.game = game

    async def follow(self, sides):
        while True:
            game = await self.fetch(sides)
            if game:
                stabilize_spot(game)
                timeouts = FootballTimeouts()
                await timeouts.update(game)
                self.save(game)
                await poll_game(game["league"], game["event_id"], self.save, initial=game, timeouts=timeouts)
                return
            await asyncio.sleep(60)

    def current(self, title):
        if title != self.key:
            if self.task:
                self.task.cancel()
            self.key, self.task, self.game = title, None, None
            sides = SEPARATOR.split(title, maxsplit=1)
            if len(sides) == 2:
                self.task = asyncio.create_task(self.follow(sides))
        return self.game
