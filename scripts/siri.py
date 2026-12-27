"""HomeKit switches for the scoreboard. No display hardware access required."""
import logging
import os
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
import re
import signal
from threading import Thread

import requests

# HAP assigns IDs in insertion order. Append new switches to preserve pairings.
SWITCHES = {"power": "Scoreboard", "nfl": "NFL Scores", "nebraska": "Nebraska Scores",
            "weather": "Weather Board", "apple-tv": "Now Playing Board", "countdown": "Game Day",
            "ncaaf": "College Football Scores", "ncaab": "College Basketball Scores",
            "mlb": "MLB Scores", "ncaabs": "College Baseball Scores"}
SPORTS = ("nfl", "nba", "mlb", "ncaaf", "ncaab", "ncaabs", "ncaavb", "ncaamvb")


def display_args(saved, key):
    fields = saved.get("fields", {})
    mode = fields.get("display-mode", "sports") if key == "power" else key
    if key in SPORTS or key == "nebraska":
        mode = "sports"
    args = {"mode": mode}
    if mode == "weather":
        args.update(city=saved.get("cities", []), default_city=fields.get("default-city", "").strip())
    elif mode == "apple-tv":
        args["apple_tv_name"] = fields.get("apple-tv-name", "").strip()
    elif mode == "rankings":
        for sport in ("ncaaf", "ncaab"):
            if fields.get(sport + "-rankings"):
                args[sport.upper() + "Rankings"] = "1"
    elif mode == "sports":
        if key in SPORTS:
            args[key.upper()] = "1"
        elif key == "nebraska":
            args["school_team"] = "NEB"
        else:
            args.update({sport.upper(): "1" for sport in SPORTS if fields.get(sport)})
            school = fields.get("school-team", "").strip()
            if school:
                args["school_team"] = school
            if "NCAAF" in args:
                args["conf"] = [name + "|ncaaf" for name in (
                    "ACC", "Big 12", "Big Ten", "CUSA", "SEC", "Pac-12", "AAC", "MAC", "Sun Belt", "MWC")
                    if fields.get("conf-ncaaf-" + name.replace(" ", ""))]
            if len(args) == 1:
                args["NFL"] = "1"
        for flag in ("scrolling", "live-only"):
            if fields.get(flag):
                args[flag.replace("-", "_")] = "1"
        if fields.get("celebrations-enabled"):
            args["celebration_seconds"] = fields.get("celebration-seconds", "30")
            args["celebration_team"] = [name[10:].replace("college-football-", "college-football:", 1)
                                        .replace("nfl-", "nfl:", 1)
                                        for name, on in fields.items() if on and name.startswith("celebrate-")]
    elif mode == "countdown":
        args["event"] = fields.get("countdown-event", "").strip()
        sport, league, _, abbr = saved.get("countdown", [""] * 4)
        if abbr and league:
            args.update(sport=sport, league=league, team_abbr=abbr,
                        team_id=fields.get("countdown-team-picker", ""))
            if sport == "football" and fields.get("countdown-odds"):
                args["countdown_odds"] = "1"
        else:
            dt = datetime.fromisoformat(fields.get("countdown-datetime", ""))
            for field in ("month", "day", "hour", "minute"):
                args[field] = str(getattr(dt, field))
    return args


class Controller:
    def __init__(self, host):
        self.url = f"http://{host}:5001"
        self.session = requests.Session()
        self.session.trust_env = False

    def request(self, path, **kwargs):
        r = self.session.request("POST" if kwargs else "GET", self.url + path,
                                 timeout=(3, 45), allow_redirects=False, **kwargs)
        r.raise_for_status()
        return r.text if path == "/" else r.json()

    def change(self, key, on):
        status = self.request("/status")
        active = status["running"] and (key == "power" or status.get("mode") == key)
        if active == on:
            return
        args = display_args(self.request("/settings"), key) if on else {}
        token = re.search(r'const csrfToken = "([\w-]+)"', self.request("/"))
        if not token:
            raise ValueError("Controller token unavailable")
        self.request("/start" if on else "/stop", json=args, headers={
            "X-CSRF-Token": token[1], "X-Replace-Display": "1"})


def main():
    from pyhap.accessory import Accessory, Bridge
    from pyhap.accessory_driver import AccessoryDriver
    from pyhap.const import CATEGORY_SWITCH

    os.umask(0o077)
    state = Path.home() / ".local/state/scoreboard-siri"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    state.chmod(0o700)
    host = os.environ["SCOREBOARD_HOST"]
    controller = Controller(host)
    driver = AccessoryDriver(address=host, listen_address=host, port=51826,
                             persist_file=str(state / "homekit.state"))

    class PrivateBridge(Bridge):
        def setup_message(self):
            # Keep the generated HomeKit PIN out of the system journal.
            (state / "pairing-code").write_bytes(self.driver.state.pincode + b"\n")

    bridge = PrivateBridge(driver, "Scoreboard Bridge")
    commands = Queue()
    switches = {}
    for key, name in SWITCHES.items():
        acc = Accessory(driver, name)
        acc.category = CATEGORY_SWITCH
        acc.set_info_service(serial_number="scoreboard-" + key)
        service = acc.add_preload_service("Switch")
        switches[key] = service.configure_char(
            "On", value=False, setter_callback=lambda on, k=key: commands.put((k, bool(on))))
        bridge.add_accessory(acc)
    driver.add_accessory(accessory=bridge)

    def sync(status):
        for key, char in switches.items():
            char.set_value(status["running"] and (key == "power" or status.get("mode") == key))

    def worker():
        while True:
            try:
                command = commands.get(timeout=3)
            except Empty:
                command = None
            if command:
                try:
                    controller.change(*command)
                except Exception as exc:
                    logging.warning("Display command failed (%s)", type(exc).__name__)
            try:
                status = controller.request("/status")
                driver.loop.call_soon_threadsafe(sync, status)
            except (requests.RequestException, ValueError):
                logging.warning("Controller unavailable")

    signal.signal(signal.SIGTERM, driver.signal_handler)
    Thread(target=worker, daemon=True).start()
    driver.start()


if __name__ == "__main__":
    main()
