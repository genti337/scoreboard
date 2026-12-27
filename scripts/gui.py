from flask import Flask, render_template_string, request, jsonify
import subprocess
import atexit
import hmac
import ipaddress
import socket
from importlib.util import find_spec
import json
import os
import re
import sys
from pathlib import Path
import secrets
from tempfile import NamedTemporaryFile
import signal
import threading
from functools import wraps
import requests
import pytz
from datetime import datetime, timezone
from werkzeug.exceptions import HTTPException

if __name__ == "__main__" and not __package__:
    import tv_sports
else:
    from scripts import tv_sports

app = Flask(__name__)
ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = Path(os.environ.get("SCOREBOARD_STATE_DIR", ROOT / ".controller"))
STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
CSRF_TOKEN = secrets.token_urlsafe(32)
SETTINGS_FILE = STATE_DIR / "settings.json"
process_lock = threading.RLock()
COUNTDOWN_LEAGUES = {
    "nfl": "football", "college-football": "football",
    "mlb": "baseball", "college-baseball": "baseball",
    "nba": "basketball", "mens-college-basketball": "basketball",
    "womens-college-volleyball": "volleyball", "mens-college-volleyball": "volleyball",
}
COUNTDOWN_LABELS = {
    "nfl": "NFL football", "college-football": "College football",
    "nba": "NBA basketball", "mens-college-basketball": "Men's college basketball",
    "mlb": "MLB baseball", "college-baseball": "College baseball",
    "womens-college-volleyball": "Women's college volleyball",
    "mens-college-volleyball": "Men's college volleyball",
}


def controller_password(directory):
    path = directory / "controller-password"
    if not path.exists():
        with open(path, "x", opener=lambda name, flags: os.open(name, flags, 0o600)) as handle:
            handle.write(secrets.token_urlsafe(24) + "\n")
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise RuntimeError("Controller password must be a private file (chmod 600).")
    password = path.read_text().strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,}", password):
        raise RuntimeError("Invalid controller password file.")
    return password


def configure_access(host, lan_cidr=None):
    local = host in ("127.0.0.1", "::1", "localhost")
    app.config["TRUSTED_HOSTS"] = ["localhost", "127.0.0.1", "[::1]"] if local else None
    network = None
    if lan_cidr and not local:
        network = ipaddress.IPv4Network(lan_cidr)
        if not network.is_private or ipaddress.IPv4Address(host) not in network:
            raise ValueError("Password-free access requires a matching private LAN address.")
        name = socket.gethostname().split(".")[0]
        app.config["TRUSTED_HOSTS"] = [host, name, name + ".local"]
    app.config["PASSWORDLESS_NETWORK"] = network
    app.config["CONTROLLER_PASSWORD"] = None if local or network else controller_password(STATE_DIR)


HOST = os.environ.get("SCOREBOARD_HOST", "127.0.0.1")
configure_access(HOST, os.environ.get("SCOREBOARD_PASSWORDLESS_LAN"))


@app.before_request
def protect_controller():
    password = app.config["CONTROLLER_PASSWORD"]
    network = app.config["PASSWORDLESS_NETWORK"]
    if network:
        if not request.remote_addr or ipaddress.ip_address(request.remote_addr) not in network:
            return jsonify(error="Home network only."), 403
    elif password is None:
        if request.remote_addr not in ("127.0.0.1", "::1"):
            return jsonify(error="Local access only."), 403
    else:
        auth = request.authorization
        if not (auth and auth.type == "basic" and auth.username == "scoreboard"
                and hmac.compare_digest((auth.password or "").encode(), password.encode())):
            return jsonify(error="Sign in required."), 401, {"WWW-Authenticate": 'Basic realm="Scoreboard"'}
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if not hmac.compare_digest(request.headers.get("X-CSRF-Token", "").encode(), CSRF_TOKEN.encode()):
            return jsonify(error="Page expired. Reload and try again."), 403


@app.after_request
def response_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@app.errorhandler(HTTPException)
def controller_http_error(error):
    response = error.get_response()
    if request.path != "/":
        message = f"{error.name} (HTTP {error.code})."
        if error.code >= 500:
            message += " Check the controller log."
        response.set_data(app.json.dumps({"error": message}))
        response.mimetype = "application/json"
    return response


HTML = """
<!DOCTYPE html>
<html>
<head>
  <title>Display Controller</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <style>
    body { font-family: sans-serif; text-align: center; margin-top: 30px; }
    button { font-size: 20px; padding: 10px 40px; margin: 20px; }
    .section-label { font-size: 20px; font-weight: bold; margin-top: 20px; }
    .checkbox-group label { font-size: 18px; display: block; margin: 4px 0; }
    input[type="text"], input[type="datetime-local"], #countdown-team-search, select {
      font-size: 18px; padding: 6px; width: 80%;
    }
    .team-picker { max-width: 620px; margin: 16px auto; padding: 18px; text-align: left; background: #f5f7fa; border: 1px solid #dbe1e8; border-radius: 14px; }
    .picker-heading { font-weight: bold; margin-bottom: 12px; }
    #celebration-count, .picker-note { font-size: 14px; color: #526071; }
    .picker-controls { display: flex; gap: 8px; margin-top: 16px; }
    .picker-controls select { width: 38%; }
    .picker-controls input { min-width: 0; width: 62%; padding: 10px; font-size: 16px; border: 1px solid #aeb9c7; border-radius: 6px; }
    .team-picker button { font-size: 16px; padding: 8px 12px; margin: 4px; border: 1px solid #bbc7d6; border-radius: 20px; background: white; color: #163454; cursor: pointer; }
    #celebration-selected button { background: #163454; color: white; border-color: #163454; }
    .team-picker button:focus-visible { outline: 3px solid #448bef; outline-offset: 2px; }
    #celebration-results { margin-top: 10px; }
    #celebration-preview-team { display: block; width: 100%; margin-top: 6px; }
    #temp { font-size: 18px; margin-top: 30px; color: #555; }
    .hidden { display: none; }
    .city-tag {
      display: inline-block;
      background: #eee;
      padding: 5px 10px;
      margin: 5px;
      border-radius: 8px;
      font-size: 16px;
    }
    .remove-city {
      color: red;
      font-weight: bold;
      margin-left: 8px;
      cursor: pointer;
    }
  </style>
</head>
<body>
  <h1>Display Controller</h1>
  <button id="toggle-btn" onclick="toggleApp()" disabled>Checking Display…</button>
  <div id="status" role="status" aria-live="polite"></div>
  <p>Changes apply the next time you start the display.</p>

  <div class="section-label">Mode</div>
  <select id="display-mode" onchange="handleModeChange()" style="font-size: 18px; margin-top: 10px;">
    <option value="sports">Sports</option>
    <option value="rankings">Rankings</option>
    <option value="weather">Weather Display</option>
    <option value="countdown">Countdown</option>
    <option value="apple-tv">Apple TV Now Playing</option>
  </select>

  <div id="sports-wrapper">
    <label><input type="checkbox" id="scrolling"> Scroll scores</label>
    <label><input type="checkbox" id="live-only"> Only show live games</label>
    <label for="school-team">Follow a school across sports</label>
    <input type="text" id="school-team" list="school-teams" maxlength="12"
           autocapitalize="characters" placeholder="Team abbreviation, e.g. NEB">
    <datalist id="school-teams">
      <option value="NEB">Nebraska Cornhuskers</option>
      {% for team in celebration_catalog["college-football"] if team != "NEB" %}
      <option value="{{ team }}"></option>
      {% endfor %}
    </datalist>
    <p>Follow this school's football, men's basketball, baseball, and volleyball. Between games, see the next matchup or latest result. Clear the field to use the league and conference selections.</p>
    <div class="section-label">Sports</div>
    <div class="checkbox-group">
      <label><input type="checkbox" id="mlb" onchange="updateConferenceSection()"> MLB</label>
      <label><input type="checkbox" id="nba" onchange="updateConferenceSection()"> NBA</label>
      <label><input type="checkbox" id="ncaaf" onchange="updateConferenceSection()"> NCAAF</label>
      <label><input type="checkbox" id="ncaab" onchange="updateConferenceSection()"> NCAAB</label>
      <label><input type="checkbox" id="ncaabs" onchange="updateConferenceSection()"> NCAABS</label>
      <label><input type="checkbox" id="nfl" onchange="updateConferenceSection()"> NFL</label>
      <label><input type="checkbox" id="ncaavb"> Women's college volleyball</label>
      <label><input type="checkbox" id="ncaamvb"> Men's college volleyball</label>
    </div>
  </div>

  <div id="celebrations-wrapper">
    <div class="section-label">Scoring celebrations</div>
    <label><input type="checkbox" id="celebrations-enabled"> Enable full-board celebrations</label>
    <label>Seconds per celebration <input type="number" id="celebration-seconds" min="1" max="300" value="30"></label>
    <p>Choose teams below. Enable their football league above; conference filters still apply. Stop and Start to apply changes.</p>
    <div class="team-picker">
      <div class="picker-heading">Your celebration teams <span id="celebration-count"></span></div>
      <div id="celebration-selected" aria-live="polite"></div>
      <div class="picker-controls">
        <select id="celebration-league" aria-label="Filter team league" onchange="filterCelebrationTeams()">
          <option value="nfl">NFL</option><option value="college-football">College football</option>
        </select>
        <input type="search" id="celebration-search" placeholder="Search abbreviation, e.g. DAL or NEB" aria-label="Search celebration teams" oninput="filterCelebrationTeams()">
      </div>
      <div id="celebration-results"></div>
      <p id="celebration-results-note" class="picker-note"></p>
      <label for="celebration-preview-team">Team to preview</label>
      <select id="celebration-preview-team"></select>
    <select id="celebration-preview-kind">
      <option value="touchdown">Touchdown</option>
      <option value="field-goal-good">Field goal good</option>
      <option value="field-goal-missed">Field goal missed</option>
      <option value="field-goal-blocked">Field goal blocked</option>
      <option value="interception">Interception</option>
      <option value="fumble-recovery">Fumble recovery</option>
      <option value="turnover-on-downs">Turnover on downs</option>
      <option value="pat-good">PAT good</option>
      <option value="pat-missed">PAT missed</option>
      <option value="pat-blocked">PAT blocked</option>
    </select>
    <button onclick="previewCelebration()">Preview celebration (display must be stopped)</button>
    </div>
    <div hidden>
    {% for league, teams in celebration_catalog.items() %}
    {% for team in teams %}
    <input type="checkbox" id="celebrate-{{ league }}-{{ team }}" data-celebration="{{ league }}:{{ team }}">
    {% endfor %}
    {% endfor %}
    </div>
  </div>

  <div id="conference-wrapper">
    <div class="section-label">Conferences</div>
    <div id="conference-section" class="checkbox-group"></div>
  </div>

  <div id="rankings-wrapper">
    <div class="section-label">Sports</div>
    <div class="checkbox-group">
      <label><input type="checkbox" id="ncaaf-rankings"> NCAAF</label>
      <label><input type="checkbox" id="ncaab-rankings"> NCAAB</label>
    </div>
  </div>

  <div id="weather-wrapper" class="hidden">
    <label for="default-city">Default location</label>
    <input type="text" id="default-city" placeholder="League City, TX">
    <p>Leave blank to estimate your location from the Pi’s internet connection.</p>
    <div class="section-label">Additional Cities</div>
    <button onclick="openCityModal()">➕ Add City</button>
    <div id="city-list"></div>
  </div>

  <div id="city-modal" class="modal hidden">
    <div class="modal-content">
      <span class="modal-close" onclick="closeCityModal()">&times;</span>
      <h3>Add a City</h3>
      <input type="text" id="city-input" placeholder="Enter city name" />
      <br><br>
      <button onclick="addCity()">Add</button>
    </div>
  </div>

  <div id="countdown-wrapper" class="hidden">
    <div class="section-label">Countdown Target</div>

    <label for="holiday-preset">Holiday Preset:</label>
    <select id="holiday-preset" onchange="setHolidayCountdown()">
      <option value="">-- Select a Holiday --</option>
      <option value="christmas">🎄 Christmas</option>
      <option value="easter">🐣 Easter</option>
      <option value="halloween">🎃 Halloween</option>
      <option value="newyear">🎆 New Year</option>
    </select>

    <br><br>

    <label for="countdown-league">Sport</label>
    <select id="countdown-league" onchange="loadCountdownTeams()">
      <option value="">Select a sport</option>
      {% for league, label in countdown_labels.items() %}
      <option value="{{ league }}" data-sport="{{ countdown_leagues[league] }}">{{ label }}</option>
      {% endfor %}
    </select>
    <br>
    <div>
      <input type="search" id="countdown-team-search" aria-label="Filter teams"
             placeholder="Search by team name or abbreviation" oninput="renderCountdownTeamOptions()" disabled>
    </div>
    <label for="countdown-team-picker">Team</label>
    <select id="countdown-team-picker" onchange="setGamedayCountdown()" disabled>
      <option value="">Select a sport first</option>
    </select>

    <br><br>

    <input type="text" id="countdown-event" placeholder="Event Name">
    <br><br>
    <input type="datetime-local" id="countdown-datetime">
    <div id="countdown-odds-option" class="hidden">
      <label><input type="checkbox" id="countdown-odds"> Show football spread and over/under</label>
    </div>
    <br><br>
  </div>

  <div id="apple-tv-wrapper" class="hidden">
    <label for="apple-tv-name">Apple TV name (optional)</label>
    <input type="text" id="apple-tv-name" maxlength="100" placeholder="Leave blank for one paired Apple TV">
    <label for="tv-league">Sports display</label>
    <select id="tv-league">
      <option value="">Automatic from broadcast title</option>
      {% for league, sport in tv_leagues.items() %}
      <option value="{{ league }}">{{ sport[1] }}</option>
      {% endfor %}
    </select>
    <select id="tv-game" aria-label="Game to display" class="hidden"></select>
    <small>Pick a game to follow for this session if your app hides the title. Live scores may be ahead of your stream.</small>
  </div>
  <div id="temp">Temperature: Loading...</div>

  <script>
    let running = false;
    let cityList = [];

    const csrfToken = {{ csrf_token | tojson }};
    let busy = false;
    let saveTimer;
    async function api(path, options = {}) {
      const response = await fetch(path, {
        ...options,
        headers: {"Content-Type": "application/json", "X-CSRF-Token": csrfToken, ...options.headers}
      });
      const contentType = response.headers.get("Content-Type") || "";
      if (!contentType.toLowerCase().startsWith("application/json")) {
        throw new Error(`Controller request ${path} returned an unexpected response (HTTP ${response.status}). Check the controller URL and service log.`);
      }
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Request failed. Reload and try again.");
      return data;
    }
    function showStatus(data) {
      running = data.running;
      const button = document.getElementById("toggle-btn");
      button.textContent = running ? "Stop Display" : "Start Display";
      button.disabled = busy;
      document.getElementById("status").textContent = data.error || (running ? "Display running" : "Display stopped");
    }
    async function refreshStatus() {
      if (busy) return;
      try { showStatus(await api("/status")); }
      catch (error) {
        document.getElementById("status").textContent = error.message;
        document.getElementById("toggle-btn").disabled = true;
      }
    }
    async function previewCelebration() {
      if (running || busy) { alert("Stop the display before previewing."); return; }
      const team = document.getElementById("celebration-preview-team").value;
      if (!team) { alert("Choose a celebration team first."); return; }
      const args = {mode: "sports", celebration_preview_kind: document.getElementById("celebration-preview-kind").value, celebration_preview: team, celebration_seconds: document.getElementById("celebration-seconds").value};
      args[team.startsWith("nfl:") ? "NFL" : "NCAAF"] = "1";
      busy = true;
      try { await saveSettings(); showStatus(await api("/start", {method:"POST", body:JSON.stringify(args)})); }
      catch (error) { alert(error.message); }
      finally { busy = false; await refreshStatus(); }
    }
    function celebrationInputs() {
      return Array.from(document.querySelectorAll("input[data-celebration]"));
    }
    function celebrationTeamName(input) {
      const [league, abbr] = input.dataset.celebration.split(":");
      return abbr + " · " + (league === "nfl" ? "NFL" : "College");
    }
    function renderCelebrationTeams() {
      const selected = celebrationInputs().filter(el => el.checked);
      const container = document.getElementById("celebration-selected");
      container.replaceChildren();
      document.getElementById("celebration-count").textContent = "(" + selected.length + "/30)";
      if (!selected.length) container.textContent = "No teams selected. Search below to add your favorites.";
      const preview = document.getElementById("celebration-preview-team");
      const previous = preview.value;
      preview.replaceChildren();
      for (const input of selected) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.textContent = celebrationTeamName(input) + " ×";
        chip.setAttribute("aria-label", "Remove " + celebrationTeamName(input));
        chip.onclick = () => { input.checked = false; renderCelebrationTeams(); queueSave(); };
        container.appendChild(chip);
        preview.add(new Option(celebrationTeamName(input), input.dataset.celebration));
      }
      if (selected.some(input => input.dataset.celebration === previous)) preview.value = previous;
      preview.disabled = !selected.length;
      filterCelebrationTeams();
    }
    function filterCelebrationTeams() {
      const search = document.getElementById("celebration-search").value.trim().toUpperCase();
      const league = document.getElementById("celebration-league").value;
      const matches = celebrationInputs().filter(input => !input.checked &&
        input.dataset.celebration.startsWith(league + ":") &&
        input.dataset.celebration.split(":")[1].includes(search));
      const results = document.getElementById("celebration-results");
      results.replaceChildren();
      for (const input of matches.slice(0, 12)) {
        const add = document.createElement("button");
        add.type = "button";
        add.textContent = "+ " + input.dataset.celebration.split(":")[1];
        add.setAttribute("aria-label", "Add " + celebrationTeamName(input));
        add.onclick = () => {
          if (celebrationInputs().filter(el => el.checked).length >= 30) {
            alert("You can select up to 30 celebration teams."); return;
          }
          input.checked = true; renderCelebrationTeams(); queueSave();
        };
        results.appendChild(add);
      }
      document.getElementById("celebration-results-note").textContent = !matches.length ? "No matching teams to add." :
        matches.length > 12 ? "Showing 12 of " + matches.length + " teams. Type to narrow the list." : "Select a team to add it.";
    }
    const tvLeague = document.getElementById("tv-league");
    const tvGame = document.getElementById("tv-game");
    tvLeague.onchange = async () => {
      const league = tvLeague.value;
      tvGame.classList.toggle("hidden", !league);
      tvGame.replaceChildren(new Option("Loading games...", ""));
      if (!league) return;
      try {
        const games = await api("/tv-games/" + league);
        if (tvLeague.value !== league) return;
        tvGame.replaceChildren(new Option(games.length ? "Select a game" : "No games available", ""));
        for (const game of games) tvGame.add(new Option(game.label, game.id));
      } catch (error) {
        if (tvLeague.value === league) tvGame.replaceChildren(new Option(error.message, ""));
      }
    };
    function collectSettings() {
      const fields = {};
      document.querySelectorAll("input[id], select[id]").forEach(el => {
        // Celebration checkboxes default to unchecked when the page loads.
        if (el === tvLeague || el === tvGame || el.id === "city-input" || el.id === "countdown-team-search" ||
            (el.hasAttribute("data-celebration") && !el.checked)) return;
        fields[el.id] = el.type === "checkbox" ? el.checked : el.value;
      });
      const selection = selectedGamedayTeam();
      const countdown = selection ? [selection.sport, selection.league, selection.team, selection.abbr] : ["", "", "", ""];
      return {fields, cities: cityList, countdown};
    }
    async function saveSettings() {
      await api("/settings", {method: "POST", body: JSON.stringify(collectSettings())});
    }
    function queueSave() {
      clearTimeout(saveTimer);
      saveTimer = setTimeout(() => saveSettings().catch(error => {
        document.getElementById("status").textContent = error.message;
      }), 400);
    }
    function updateConferenceSection() {
      const previous = new Set(Array.from(document.querySelectorAll("#conference-section input:checked"), el => el.id));
      const section = document.getElementById("conference-section");
      section.innerHTML = "";

      const sports = [];

      if (document.getElementById("mlb").checked) sports.push("mlb");
      if (document.getElementById("nba").checked) sports.push("nba");
      if (document.getElementById("ncaaf").checked) sports.push("ncaaf");
      if (document.getElementById("ncaab").checked) sports.push("ncaab");
      if (document.getElementById("ncaabs").checked) sports.push("ncaabs");
      if (document.getElementById("nfl").checked) sports.push("nfl");

      const mockConfs = {
        ncaaf: ["ACC", "Big 12", "Big Ten", "CUSA", "SEC", "Pac-12", "AAC", "MAC", "Sun Belt", "MWC"]
      };

      for (const sport of sports) {
        const confs = mockConfs[sport] || [];
        if (confs.length === 0) continue;

        const label = document.createElement("div");
        label.style.fontWeight = "bold";
        label.style.marginTop = "10px";
        label.textContent = sport.toUpperCase();
        section.appendChild(label);

        for (const conf of confs) {
          const id = `conf-${sport}-${conf.replace(/\\s+/g, '')}`;
          const wrapper = document.createElement("label");
          wrapper.innerHTML = `
            <input type="checkbox" id="${id}" data-conf="${conf}" data-sport="${sport}"> ${conf}
          `;
          wrapper.querySelector("input").checked = previous.has(id);
          section.appendChild(wrapper);
          section.appendChild(document.createElement("br"));
        }
      }
    }

    async function toggleApp() {
      if (busy) return;
      busy = true;
      document.getElementById("toggle-btn").disabled = true;
      try {
      await saveSettings();
      const button = document.getElementById("toggle-btn");

      if (!running) {
        const mlb = document.getElementById("mlb").checked ? "MLB=1&" : "";
        const nba = document.getElementById("nba").checked ? "NBA=1&" : "";
        const ncaaf = document.getElementById("ncaaf").checked ? "NCAAF=1&" : "";
        const ncaab = document.getElementById("ncaab").checked ? "NCAAB=1&" : "";
        const ncaabs = document.getElementById("ncaabs").checked ? "NCAABS=1&" : "";
        const nfl = document.getElementById("nfl").checked ? "NFL=1&" : "";

        const mode = document.getElementById("display-mode").value;
        const modeArg = "mode=" + mode + (mode === "sports" && document.getElementById("scrolling").checked ? "&scrolling=1" : "") + (mode === "sports" && document.getElementById("live-only").checked ? "&live_only=1" : "");

        let ncaafRankings = "";
        let ncaabRankings = "";

        if (mode === "rankings") {
          if (document.getElementById("ncaaf-rankings").checked) {
            ncaafRankings = "NCAAFRankings=1&";
          }
          if (document.getElementById("ncaab-rankings").checked) {
            ncaabRankings = "NCAABRankings=1&";
          }
        }

        let cityArgs = "";

        if (mode === "weather") {
          const defaultCity = document.getElementById("default-city").value.trim();
          if (defaultCity) cityArgs += "&default_city=" + encodeURIComponent(defaultCity);
          for (const city of cityList) {
            cityArgs += "&city=" + encodeURIComponent(city);
          }
        }

        let confArgs = "";

        document.querySelectorAll("#conference-section input[type='checkbox']").forEach(box => {
          if (box.checked) {
            const conf = box.getAttribute("data-conf");
            const sport = box.getAttribute("data-sport");
            confArgs += "&conf=" + encodeURIComponent(conf + "|" + sport);
          }
        });

        let countdownArgs = "";

        if (mode === "countdown") {
          const event = document.getElementById("countdown-event").value.trim();
          const datetime = document.getElementById("countdown-datetime").value;
          const selection = selectedGamedayTeam();
          countdownArgs = "&event=" + encodeURIComponent(event);

          if (selection) {
            const {abbr, id, sport, league} = selection;
            countdownArgs += "&" + new URLSearchParams({sport, league, team_abbr: abbr, team_id: id});
            if (sport === "football" && document.getElementById("countdown-odds").checked)
              countdownArgs += "&countdown_odds=1";
          } else if (document.getElementById("countdown-league").value) {
            throw new Error("Select a team for the countdown.");
          } else if (datetime) {
            const dt = new Date(datetime);
            const month = dt.getMonth() + 1;
            const day = dt.getDate();
            const hour = dt.getHours();
            const minute = dt.getMinutes();

            countdownArgs += `&month=${month}&day=${day}&hour=${hour}&minute=${minute}`;
          }
        }

        let celebrationArgs = "";
        if (mode === "sports" && document.getElementById("celebrations-enabled").checked) {
          celebrationArgs = "&celebration_seconds=" + encodeURIComponent(document.getElementById("celebration-seconds").value);
          document.querySelectorAll("input[data-celebration]:checked").forEach(el => {
            celebrationArgs += "&celebration_team=" + encodeURIComponent(el.dataset.celebration);
          });
        }
        const params = new URLSearchParams(mlb + nba + ncaaf + ncaab + ncaabs + nfl + ncaafRankings + ncaabRankings + modeArg + cityArgs + confArgs + countdownArgs + celebrationArgs);
        if (mode === "apple-tv") params.set("apple_tv_name", document.getElementById("apple-tv-name").value.trim());
        if (mode === "apple-tv" && tvLeague.value) {
          if (!tvGame.value) throw new Error("Select a game or choose automatic matching.");
          params.set("tv_game", tvLeague.value + ":" + tvGame.value);
        }
        const school = document.getElementById("school-team").value.trim().toUpperCase();
        if (mode === "sports" && school) params.set("school_team", school);
        if (mode === "sports" && document.getElementById("ncaavb").checked) params.set("NCAAVB", "1");
        if (mode === "sports" && document.getElementById("ncaamvb").checked) params.set("NCAAMVB", "1");
        const started = await api("/start", {method: "POST", body: JSON.stringify(Object.fromEntries(
          Array.from(new Set(params.keys()), key => [key, ["city", "conf", "celebration_team"].includes(key) ? params.getAll(key) : params.get(key)])
        ))});
        if (started.countdown_time) document.getElementById("countdown-datetime").value = started.countdown_time;
        showStatus(started);
      } else {
        showStatus(await api("/stop", {method: "POST", body: "{}"}));
      }
      } catch (error) {
        document.getElementById("status").textContent = error.message;
      } finally {
        busy = false;
        document.getElementById("toggle-btn").disabled = false;
      }
    }

    function handleModeChange() {
      const mode = document.getElementById("display-mode").value;
      const isWeather = (mode === "weather");
      const isCountdown = (mode === "countdown");
      const isRankings = (mode === "rankings");
      const isSports = (mode === "sports");

      document.getElementById("celebrations-wrapper").classList.toggle("hidden", !isSports);
      document.getElementById("sports-wrapper").classList.toggle("hidden", !isSports);
      document.getElementById("weather-wrapper").classList.toggle("hidden", !isWeather);
      document.getElementById("conference-wrapper").classList.toggle("hidden", !isSports);
      document.getElementById("countdown-wrapper").classList.toggle("hidden", !isCountdown);
      document.getElementById("rankings-wrapper").classList.toggle("hidden", !isRankings);
      document.getElementById("apple-tv-wrapper").classList.toggle("hidden", mode !== "apple-tv");

      if (isSports) {
        updateConferenceSection();
      }
    }

    function updateTemp() {
      api("/temperature")
        .then(data => {
          document.getElementById("temp").textContent = "Temperature: " + data.temp_f + "°F";
        })
        .catch(err => {
          document.getElementById("temp").textContent = "Temperature: N/A";
        });
    }

    function openCityModal() {
      document.getElementById("city-input").value = "";
      document.getElementById("city-modal").classList.remove("hidden");
    }

    function closeCityModal() {
      document.getElementById("city-modal").classList.add("hidden");
    }

    function addCity() {
      const city = document.getElementById("city-input").value.trim();

      if (city.length > 0 && !cityList.includes(city)) {
        cityList.push(city);
        updateCityListDisplay();
      }

      closeCityModal();
      queueSave();
    }

    function removeCity(city) {
      cityList = cityList.filter(c => c !== city);
      updateCityListDisplay();
      queueSave();
    }

    function updateCityListDisplay() {
      const container = document.getElementById("city-list");
      container.innerHTML = "";

      for (const city of cityList) {
        const div = document.createElement("div");
        div.className = "city-tag";
        div.appendChild(document.createTextNode(city + " "));
        const remove = document.createElement("button");
        remove.textContent = "×";
        remove.setAttribute("aria-label", "Remove " + city);
        remove.onclick = () => removeCity(city);
        div.appendChild(remove);
        container.appendChild(div);
      }
    }

    function setHolidayCountdown() {
      const preset = document.getElementById("holiday-preset").value;
      const eventInput = document.getElementById("countdown-event");
      const datetimeInput = document.getElementById("countdown-datetime");

      const now = new Date();
      const year = now.getFullYear();

      let targetDate = null;
      let eventName = "";

      switch (preset) {
        case "christmas":
          eventName = "Christmas";
          targetDate = new Date(year, 11, 25, 0, 0);
          break;

        case "easter":
          eventName = "Easter";
          targetDate = calculateEasterDate(year);
          break;

        case "halloween":
          eventName = "Halloween";
          targetDate = new Date(year, 9, 31, 0, 0);
          break;

        case "newyear":
          eventName = "New Year";
          targetDate = new Date(year + 1, 0, 1, 0, 0);
          break;

        default:
          return;
      }

      if (targetDate) {
        document.getElementById("countdown-league").value = "";
        loadCountdownTeams();
        datetimeInput.value = toLocalIsoString(targetDate);
        eventInput.value = eventName;
        queueSave();
      }
    }

    function toLocalIsoString(date) {
      const pad = (n) => String(n).padStart(2, '0');
      return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
    }

    function calculateEasterDate(year) {
      const f = Math.floor;
      const G = year % 19;
      const C = f(year / 100);
      const H = (C - f(C / 4) - f((8 * C + 13) / 25) + 19 * G + 15) % 30;
      const I = H - f(H / 28) * (1 - f(29 / (H + 1)) * f((21 - G) / 11));
      const J = (year + f(year / 4) + I + 2 - C + f(C / 4)) % 7;
      const L = I - J;
      const month = 3 + f((L + 40) / 44);
      const day = L + 28 - 31 * f(month / 4);

      return new Date(year, month - 1, day, 0, 0);
    }

    let gamedayRequest = 0;
    const countdownTeamLists = new Map();

    function selectedGamedayTeam() {
      const league = document.getElementById("countdown-league");
      const picker = document.getElementById("countdown-team-picker");
      const option = picker.selectedOptions[0];
      if (!league.value || !option?.value) return null;
      return {league: league.value, sport: league.selectedOptions[0].dataset.sport,
              id: option.value, abbr: option.dataset.abbr, team: option.textContent};
    }

    function renderCountdownTeamOptions(selectedId) {
      const league = document.getElementById("countdown-league").value;
      const picker = document.getElementById("countdown-team-picker");
      const search = document.getElementById("countdown-team-search");
      const teams = countdownTeamLists.get(league) || [];
      const words = search.value.toLowerCase().trim().split(/\\s+/);
      const keepId = selectedId ?? picker.value;
      const filtered = teams.filter(team => {
        const text = (team.name + " " + team.abbr).toLowerCase();
        return words.every(word => text.includes(word));
      });
      picker.replaceChildren(new Option(filtered.length ? "Select a team" :
        (teams.length ? "No matching teams" : "No teams available"), ""));
      const selected = teams.find(team => team.id === keepId);
      if (selected && !filtered.includes(selected)) filtered.unshift(selected);
      for (const team of filtered) {
        const option = new Option(team.name, team.id);
        option.dataset.abbr = team.abbr;
        picker.add(option);
      }
      picker.value = keepId;
      if (!picker.value) picker.selectedIndex = 0;
      picker.disabled = picker.options.length === 1;
      search.disabled = !teams.length;
    }

    async function loadCountdownTeams(saved = null) {
      const requestId = ++gamedayRequest;
      const league = document.getElementById("countdown-league").value;
      const picker = document.getElementById("countdown-team-picker");
      const search = document.getElementById("countdown-team-search");
      const datetimeInput = document.getElementById("countdown-datetime");
      picker.disabled = true;
      search.disabled = true;
      search.value = "";
      picker.replaceChildren(new Option(league ? "Loading teams..." : "Select a sport first", ""));
      datetimeInput.readOnly = Boolean(league);
      document.getElementById("countdown-odds-option").classList.add("hidden");
      if (!league) return;
      if (!saved) datetimeInput.value = "";

      try {
        const teams = countdownTeamLists.get(league) || (await api("/countdown-teams/" + encodeURIComponent(league))).teams;
        countdownTeamLists.set(league, teams);
        if (requestId !== gamedayRequest) return;
        const team = saved?.id ? teams.find(team => team.id === saved.id) :
          teams.find(team => team.abbr === saved?.abbr);
        renderCountdownTeamOptions(team?.id || "");
        document.getElementById("countdown-odds-option").classList.toggle("hidden", selectedGamedayTeam()?.sport !== "football");
      } catch (error) {
        if (requestId !== gamedayRequest) return;
        picker.replaceChildren(new Option("Unable to load teams", ""));
        document.getElementById("status").textContent = error.message;
      }
    }

    async function setGamedayCountdown() {
      const requestId = ++gamedayRequest;
      const selection = selectedGamedayTeam();
      const datetimeInput = document.getElementById("countdown-datetime");
      datetimeInput.value = "";
      document.getElementById("countdown-odds-option").classList.toggle("hidden", selection?.sport !== "football");
      if (!selection) return;

      document.getElementById("holiday-preset").value = "";
      const displayName = selection.team.length > 24 ? selection.abbr : selection.team;
      document.getElementById("countdown-event").value = displayName + " Gameday!";
      try {
        const data = await api("/get_game_time", {method: "POST", body: JSON.stringify(selection)});
        if (requestId !== gamedayRequest) return;
        datetimeInput.value = data.countdown_time;
        queueSave();
      } catch (error) {
        if (requestId !== gamedayRequest) return;
        alert(error.message);
      }
    }

    window.onload = async function () {
      updateTemp();
      renderCelebrationTeams();
      try {
        const settings = await api("/settings");
        const fields = settings.fields || {};
        const restore = () => Object.entries(fields).forEach(([id, value]) => {
          const el = document.getElementById(id);
          if (el && el.id !== "city-input") {
            if (el.type === "checkbox") el.checked = value === true;
            else el.value = value;
          }
        });
        restore();
        handleModeChange();
        restore();
        renderCelebrationTeams();
        cityList = settings.cities || [];
        const [, savedLeague, , savedAbbr] = settings.countdown || [];
        const league = document.getElementById("countdown-league");
        if (!fields["countdown-league"] && savedLeague) league.value = savedLeague;
        if (league.value)
          await loadCountdownTeams({id: fields["countdown-team-picker"], abbr: savedAbbr});
        updateCityListDisplay();
      } catch (error) {
        document.getElementById("status").textContent = error.message;
      }
      const queueFieldSave = event => {
        if (event.target.id !== "countdown-team-search") queueSave();
      };
      document.addEventListener("change", queueFieldSave);
      document.addEventListener("input", queueFieldSave);
      await refreshStatus();
      setInterval(refreshStatus, 3000);
    };

    setInterval(updateTemp, 300000);
  </script>
</body>
</html>
"""

app.config["MAX_CONTENT_LENGTH"] = 32 * 1024


def locked(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        with process_lock:
            return function(*args, **kwargs)
    return wrapper


def validate_start(args):
    mode = args.get("mode", "sports")
    if mode not in ("sports", "weather", "countdown", "rankings", "apple-tv"):
        raise ValueError("Choose a valid display mode.")
    for key, value in args.items():
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str) and not item.isprintable():
                raise ValueError("Invalid control character.")
        if key in ("city", "conf", "celebration_team"):
            if not isinstance(value, list) or len(value) > 30 or any(not isinstance(item, str) or not item or len(item) > 100 for item in value):
                raise ValueError(f"Invalid {key} selection.")
        elif not isinstance(value, str) or len(value) > 200 or value.strip().startswith("-"):
            raise ValueError(f"Invalid {key} value.")
    if args.get("tv_game"):
        league, _, event = args["tv_game"].partition(":")
        if league not in tv_sports.LEAGUES or not re.fullmatch("[0-9]{1,15}", event):
            raise ValueError("Invalid TV game.")
    school = args.get("school_team", "").strip().upper()
    if school and not re.fullmatch(r"[A-Z0-9]{1,12}", school):
        raise ValueError("Enter a school abbreviation such as NEB.")
    if mode == "sports" and not school and not any(
        key in args for key in ("MLB", "NBA", "NCAAF", "NCAAB", "NCAABS", "NFL", "NCAAVB", "NCAAMVB")
    ):
        raise ValueError("Select at least one sport.")
    if mode == "rankings" and not any(key in args for key in ("NCAAFRankings", "NCAABRankings")):
        raise ValueError("Select at least one rankings sport.")
    if any(item.startswith("-") for key in ("city", "conf") for item in args.get(key, [])):
        raise ValueError("Selections cannot begin with a dash.")
    for entry in args.get("conf", []):
        parts = entry.split("|")
        if len(parts) != 2 or parts[1] != "ncaaf" or parts[0] not in ("ACC", "Big 12", "Big Ten", "CUSA", "SEC", "Pac-12", "AAC", "MAC", "Sun Belt", "MWC"):
            raise ValueError("Choose a valid conference.")
    for team in args.get("celebration_team", []) + ([args["celebration_preview"]] if args.get("celebration_preview") else []):
        league, separator, abbr = team.partition(":")
        if not separator or abbr not in celebration_catalog().get(league, []):
            raise ValueError("Choose a valid celebration team.")
    if args.get("celebration_preview_kind", "touchdown") not in (
        "touchdown", "field-goal-good", "field-goal-missed", "field-goal-blocked",
        "pat-good", "pat-missed", "pat-blocked", "interception", "fumble-recovery", "turnover-on-downs",
    ):
        raise ValueError("Choose a valid preview event.")
    try:
        duration = int(args.get("celebration_seconds", "30"))
        if not 1 <= duration <= 300:
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError("Celebration duration must be 1–300 seconds.")
    if mode == "countdown" and any(args.get(key) for key in ("team_abbr", "sport", "league")):
        validate_countdown_team(args.get("team_abbr", ""), args.get("sport", ""), args.get("league", ""),
                                args.get("team_id", ""))
    elif mode == "countdown":
        try:
            datetime(2000, int(args["month"]), int(args["day"]), int(args["hour"]), int(args["minute"]))
        except (KeyError, ValueError, TypeError):
            raise ValueError("Choose a valid countdown date and time.")


def stop_process():
    global process
    with process_lock:
        if process is None or process.poll() is not None:
            return
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                pass
            except PermissionError:
                subprocess.run(["sudo", "-n", "kill", f"-{sig.value}", "--", f"-{process.pid}"], check=True, timeout=5)
            try:
                process.wait(timeout=5)
                process = None
                return
            except subprocess.TimeoutExpired:
                if sig == signal.SIGKILL:
                    raise


atexit.register(stop_process)


process = None


def celebration_catalog():
    return {league: sorted({path.stem for path in (ROOT / "images" / league).glob("*.bmp")
                            if path.stem.isalnum() and path.stem.isupper()
                            and path.stem not in {"AFC", "NFC", "NFL", "NCAA"}})
            for league in ("nfl", "college-football")}


@app.route("/")
def index():
    return render_template_string(HTML, tv_leagues=tv_sports.LEAGUES, csrf_token=CSRF_TOKEN, celebration_catalog=celebration_catalog(),
                                  countdown_labels=COUNTDOWN_LABELS, countdown_leagues=COUNTDOWN_LEAGUES)


@app.route("/tv-games/<league>")
def tv_games(league):
    if league not in tv_sports.LEAGUES:
        return jsonify(error="Unknown league."), 400
    try:
        return jsonify([dict(id=e["id"], label=e["name"] + " - " + e["status"]["type"]["shortDetail"])
                        for e in tv_sports.games(league)])
    except (requests.RequestException, KeyError, TypeError, ValueError):
        return jsonify(error="Games unavailable. Try again later."), 502


@app.route("/countdown-teams/<league>")
def countdown_teams(league):
    if league not in COUNTDOWN_LEAGUES:
        return jsonify(error="Choose a valid countdown sport."), 400
    try:
        teams = fetch_countdown_teams(COUNTDOWN_LEAGUES[league], league)
        return jsonify(teams=sorted(teams, key=lambda team: (team["name"].casefold(), team["id"])))
    except requests.RequestException:
        return jsonify(error="Unable to load teams from ESPN. Try selecting the sport again."), 502


@app.route("/start", methods=["POST"])
@locked
def start_app():
    global process
    countdown_time = None
    args = request.get_json(silent=True)
    if not isinstance(args, dict):
        return jsonify(error="Expected a JSON object."), 400
    try:
        validate_start(args)
    except ValueError as error:
        return jsonify(error=str(error)), 400

    replace = request.headers.get("X-Replace-Display") == "1"
    if replace or not process or process.poll() is not None:
        mlb = "MLB" in args
        nba = "NBA" in args
        ncaaf = "NCAAF" in args
        ncaab = "NCAAB" in args
        ncaabs = "NCAABS" in args
        ncaaf_rankings = "NCAAFRankings" in args
        ncaab_rankings = "NCAABRankings" in args
        nfl = "NFL" in args

        mode = args.get("mode", "sports")
        cities = args.get("city", [])
        conferences = args.get("conf", [])

        cmd = ([] if sys.platform == "darwin" or os.geteuid() == 0 else ["sudo", "-n"]) + [str(ROOT / "RaspberryPI" / "espn_jsonc")]

        if mode == "sports":
            school = args.get("school_team", "").strip().upper()
            if args.get("scrolling") == "1":
                cmd.append("--scrolling")
            if args.get("live_only") == "1":
                cmd.append("--live-only")
            if school:
                cmd += ["--school-team", school]
                conferences = []
            else:
                cmd.extend(flag for enabled, flag in (
                    (mlb, "--mlb"), (nba, "--nba"), (ncaaf, "--ncaaf"),
                    (ncaab, "--ncaab"), (ncaabs, "--ncaabs"), (nfl, "--nfl"),
                    ("NCAAVB" in args, "--ncaavb"), ("NCAAMVB" in args, "--ncaamvb"),
                ) if enabled)
            if args.get("celebration_preview"):
                cmd += ["--celebration-preview", args["celebration_preview"],
                        "--celebration-preview-kind", args.get("celebration_preview_kind", "touchdown")]
            if args.get("celebration_team") or args.get("celebration_preview"):
                cmd += ["--celebration-seconds", args.get("celebration_seconds", "30")]
            for team in args.get("celebration_team", []):
                cmd += ["--celebration-team", team]

        if mode == "weather":
            cmd.append("--weather_display")
            default_city = args.get("default_city", "").strip()
            if default_city:
                cmd += ["--default-city", default_city]
            for city in cities:
                cmd += ["--city", city]

        elif mode == "apple-tv":
            if find_spec("pyatv") is None:
                return jsonify(error="Install pyatv in the controller's Python environment first."), 400
            credentials = STATE_DIR / "apple-tv.conf"
            if not credentials.is_file():
                return jsonify(error="Pair the Apple TV on the Pi before starting Now Playing."), 400
            cmd[-1:] = [sys.executable, str(ROOT / "scripts" / "apple_tv.py"), "--storage",
                        str(credentials), "--binary", cmd[-1], "--name", args.get("apple_tv_name", "").strip()]
            if args.get("tv_game"):
                cmd += ["--game", args["tv_game"]]
            conferences = []

        elif mode == "countdown":
            cmd.append("--countdown_display")

            event = args.get("event")
            month = args.get("month")
            day = args.get("day")
            hour = args.get("hour")
            minute = args.get("minute")
            sport = args.get("sport")
            league = args.get("league")
            team_abbr = args.get("team_abbr")

            if event:
                cmd += ["--event", event]

            if team_abbr:
                try:
                    team_id = args.get("team_id")
                    selection = {"team_id": team_id} if team_id else {}
                    match = find_next_game(team_abbr, sport, league, **selection)
                except requests.RequestException as error:
                    return jsonify(error="Unable to check the ESPN schedule."), 502
                except ValueError as error:
                    return jsonify(error=str(error)), 400
                if match is None:
                    return jsonify(error=f"No upcoming game found for {team_abbr}."), 404
                local_time, matchup = match
                cmd += ["--countdown-at", str(int(local_time.timestamp()))]
                countdown_time = local_time.isoformat(timespec="minutes")[:16]
                card = countdown_matchup_card(matchup, local_time, sport, league,
                                             sport == "football" and args.get("countdown_odds") == "1")
                if card:
                    cmd += ["--countdown-matchup", json.dumps(card, separators=(",", ":"), ensure_ascii=True)]
            elif month and day and hour and minute:
                cmd += [
                    "--month", month,
                    "--day", day,
                    "--hour", hour,
                    "--minute", minute
                ]

            if sport:
                cmd += ["--countdown_sport", sport]

            if league:
                cmd += ["--countdown_league", league]

            if team_abbr:
                cmd += ["--countdown_team", team_abbr]

        elif mode == "rankings":
            if ncaaf_rankings:
                cmd.append("--college-football-rankings")
            if ncaab_rankings:
                cmd.append("--mens-college-basketball-rankings")

        for conf_entry in conferences:
            if "|" in conf_entry:
                conf, sport = conf_entry.split("|", 1)
                cmd += ["--conference", conf, "--sport", sport]
            else:
                cmd += ["--conference", conf_entry]

        display_dir = ROOT / "RaspberryPI"
        print(f"Launching display mode {mode}", flush=True)

        try:
            # Resolve and validate the new display before stopping a working one.
            if replace:
                stop_process()
            process = subprocess.Popen(cmd, cwd=display_dir, start_new_session=True)
            process.display_mode = mode
            if mode == "sports":
                selected = [key for key in ("NFL", "NBA", "MLB", "NCAAF", "NCAAB",
                            "NCAABS", "NCAAVB", "NCAAMVB") if key in args]
                if school == "NEB":
                    process.display_mode = "nebraska"
                elif not school and len(selected) == 1 and not args.get("celebration_preview"):
                    process.display_mode = selected[0].lower()
            try:
                code = process.wait(timeout=0.3)
                return jsonify(running=False, error=f"Display exited at startup (code {code}). Check the controller log."), 500
            except subprocess.TimeoutExpired:
                pass
        except (OSError, subprocess.SubprocessError):
            return jsonify(running=False, error="Unable to start display. Check the service log."), 500
    return jsonify(running=True, countdown_time=countdown_time) if countdown_time else jsonify(running=True)


@app.route("/stop", methods=["POST"])
@locked
def stop_app():
    try:
        stop_process()
    except (OSError, subprocess.SubprocessError) as error:
        return jsonify(error="Unable to stop display. Check the service log."), 500
    return jsonify(running=False)


@app.route("/status")
@locked
def status():
    code = process.poll() if process else None
    running = process is not None and code is None
    return jsonify(running=running, mode=getattr(process, "display_mode", None) if running else None,
                   error=f"Display exited (code {code}). Check the controller log." if code else None)


@app.route("/settings", methods=["GET", "POST"])
@locked
def settings():
    if request.method == "GET":
        try:
            return jsonify(json.loads(SETTINGS_FILE.read_text()))
        except FileNotFoundError:
            return jsonify({})
        except (OSError, ValueError):
            return jsonify(error="Unable to read saved settings."), 500
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or not isinstance(data.get("fields"), dict)
            or not isinstance(data.get("cities"), list)
            or any(not isinstance(city, str) or len(city) > 100 for city in data["cities"])
            or len(data["cities"]) > 30
            or not isinstance(data.get("countdown"), list)
            or len(data["countdown"]) != 4
            or any(not isinstance(value, str) or len(value) > 100 for value in data["countdown"])
            or any(not isinstance(value, (str, bool)) for value in data["fields"].values())):
        return jsonify(error="Invalid settings."), 400
    try:
        with NamedTemporaryFile(mode="w", dir=SETTINGS_FILE.parent, delete=False) as handle:
            temporary = Path(handle.name)
            try:
                json.dump(data, handle)
                handle.close()
                temporary.replace(SETTINGS_FILE)
            finally:
                temporary.unlink(missing_ok=True)
    except OSError:
        return jsonify(error="Unable to save settings."), 500
    return jsonify(saved=True)


@app.route("/temperature")
def get_temperature():
    try:
        output = subprocess.check_output(
            ["vcgencmd", "measure_temp"], timeout=5
        ).decode()

        temp_str = (
            output.strip()
            .replace("temp=", "")
            .replace("'C", "")
        )

        temp_c = float(temp_str)
        temp_f = (temp_c * 9 / 5) + 32

        return jsonify({
            "temp_f": round(temp_f, 1)
        })

    except Exception as e:
        return jsonify({
            "temp_f": "N/A",
            "error": "Temperature unavailable."
        })


def countdown_matchup_card(event, start_time, sport, league, show_odds):
    competition = next(iter(event.get("competitions") or []), {})
    card = {"neutral": competition.get("neutralSite") is True, "odds": ""}

    def fill_teams(source):
        for competitor in source.get("competitors") or []:
            side = competitor.get("homeAway")
            team = competitor.get("team") or {}
            abbr = team.get("abbreviation", "")
            if side not in ("home", "away") or not isinstance(abbr, str) or not re.fullmatch(r"[A-Z0-9]{1,12}", abbr):
                continue
            if card.setdefault(side, abbr) != abbr:
                continue
            for key, suffix in (("color", "color"), ("alternateColor", "alt_color")):
                value = team.get(key)
                if isinstance(value, str) and re.fullmatch(r"#?[A-Fa-f0-9]{6}", value):
                    card.setdefault(f"{side}_{suffix}", value.lstrip("#"))
            rank = (competitor.get("curatedRank") or {}).get("current", competitor.get("rank"))
            if type(rank) is int and 0 < rank < 99:
                card.setdefault(f"{side}_rank", rank)
            records = competitor.get("records") or competitor.get("record") or []
            if isinstance(records, dict):
                records = records.get("items") or []
            for record in records:
                value = record.get("summary") or record.get("displayValue")
                if record.get("type") == "total" and isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}(?:-[0-9]{1,3}){1,2}", value):
                    card.setdefault(f"{side}_record", value)
                    break

    def tv_network(*sources):
        for source in sources:
            for key in ("broadcasts", "geoBroadcasts"):
                for broadcast in source.get(key) or []:
                    kind = (broadcast.get("type") or {}).get("shortName", "")
                    if kind and kind.upper() != "TV":
                        continue
                    media = (broadcast.get("media") or {}).get("shortName")
                    for name in [media, *(broadcast.get("names") or [])]:
                        if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9+ .&-]{1,16}", name):
                            return name
        return ""

    fill_teams(competition)
    if "away" not in card or "home" not in card:
        return None

    network = tv_network(competition)
    lines = competition.get("odds") or []
    event_id = str(event.get("id", ""))
    if event_id.isdecimal() and (
        not network or (show_odds and not lines)
        or any(f"{side}_{field}" not in card for side in ("away", "home")
               for field in ("record", "color", "alt_color"))
    ):
        try:
            response = requests.get(f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/summary",
                                    params={"event": event_id}, timeout=5)
            response.raise_for_status()
            summary = response.json()
            header = next(iter((summary.get("header") or {}).get("competitions") or []), {})
            fill_teams(header)
            network = network or tv_network(header, summary)
            lines = [*lines, *(summary.get("pickcenter") or [])]
        except (requests.RequestException, ValueError):
            pass
    start_text = start_time.strftime("%a ").upper() + start_time.strftime("%I:%M %p").lstrip("0") + " CT"
    card["kickoff"] = start_text + " | " + (network or "TV TBD")
    if not show_odds:
        return card
    card["odds"] = "ODDS TBD"
    for line in lines:
        total = line.get("overUnder")
        spread = line.get("details", "")
        parts = []
        if isinstance(spread, str) and re.fullmatch(r"(?:[A-Za-z0-9 .-]{1,12} [+-]\d{1,2}(?:\.\d+)?|PK)", spread):
            parts.append(spread)
        if isinstance(total, (int, float)) and not isinstance(total, bool) and 0 < total < 200:
            parts.append(f"O/U {total:g}")
        if parts:
            card["odds"] = " | ".join(parts)
            break
    return card


def validate_countdown_team(team_abbr, sport, league, team_id=""):
    if (league not in COUNTDOWN_LEAGUES or COUNTDOWN_LEAGUES[league] != sport
            or not re.fullmatch(r"[A-Za-z0-9]{1,12}", team_abbr)
            or (team_id and not re.fullmatch(r"[0-9]{1,12}", team_id))):
        raise ValueError("Choose a valid team and league for the countdown.")


def fetch_countdown_teams(sport, league):
    base = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/teams"
    index = requests.get(base, params={"limit": 1000}, timeout=10)
    index.raise_for_status()
    teams = {}
    for sport_entry in index.json().get("sports", []):
        for league_entry in sport_entry.get("leagues", []):
            for entry in league_entry.get("teams", []):
                team = entry.get("team") or {}
                abbr = str(team.get("abbreviation", "")).upper()
                team_id = str(team.get("id", ""))
                if abbr != "TBD" and re.fullmatch(r"[A-Z0-9]{1,12}", abbr) and re.fullmatch(r"[0-9]{1,12}", team_id):
                    name = team.get("displayName") or team.get("shortDisplayName") or abbr
                    teams.setdefault(team_id, {"id": team_id, "abbr": abbr, "name": name})
    return list(teams.values())


def find_next_game(team_abbr, sport, league, timezone_name="US/Central", *, team_id=""):
    """Find the earliest upcoming game for the team's league-specific ESPN ID."""
    validate_countdown_team(team_abbr, sport, league, team_id)
    now_utc = datetime.now(timezone.utc)
    local_timezone = pytz.timezone(timezone_name)
    teams = fetch_countdown_teams(sport, league)
    selected = next((team for team in teams if team["abbr"] == team_abbr.upper()
                     and (not team_id or team["id"] == team_id)), None)
    if selected is None:
        return None
    base = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/teams"

    def upcoming(schedule):
        candidates = []
        for event in schedule.get("events", []):
            game_time = event.get("date")
            competition = next(iter(event.get("competitions") or []), {})
            status = (competition.get("status") or event.get("status") or {}).get("type", {})
            if status.get("state") not in (None, "pre") or status.get("name") in ("STATUS_CANCELED", "STATUS_POSTPONED"):
                continue
            try:
                dt = datetime.fromisoformat((game_time or "").replace("Z", "+00:00"))
            except (AttributeError, ValueError):
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt > now_utc:
                candidates.append((dt, event, competition))
        return candidates

    url = f"{base}/{selected['id']}/schedule"
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    schedule = response.json()
    candidates = upcoming(schedule)
    if not candidates:
        current_season = (schedule.get("season") or {}).get("year")
        for season in (now_utc.year, now_utc.year + 1):
            if season == current_season:
                continue
            response = requests.get(url, params={"season": season}, timeout=10)
            if response.status_code in (400, 404):
                continue
            response.raise_for_status()
            candidates.extend(upcoming(response.json()))
    if not candidates:
        return None
    game_time, event, competition = min(candidates, key=lambda candidate: candidate[0])
    if event.get("timeValid") is False or competition.get("timeValid") is False:
        raise ValueError(f"The next game for {team_abbr.upper()} does not have a confirmed start time yet.")
    return game_time.astimezone(local_timezone), event


@app.route("/get_game_time", methods=["POST"])
def get_next_game_time():
    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(success=False, error="Expected a JSON object."), 400

        team_name = str(data.get("team", "")).strip()
        team_abbr = str(data.get("abbr", "")).strip()
        team_id = str(data.get("id", "")).strip()
        sport = str(data.get("sport", "")).strip()
        league = str(data.get("league", "")).strip()

        if not team_name:
            return jsonify({
                "success": False,
                "error": "Team name was not provided."
            }), 400

        if not team_abbr:
            return jsonify({
                "success": False,
                "error": "Team abbreviation was not provided."
            }), 400

        if not sport or not league:
            return jsonify({
                "success": False,
                "error": "Sport or league was not provided."
            }), 400

        result = find_next_game(
            team_abbr,
            sport,
            league,
            team_id=team_id,
        )

        if result is None:
            return jsonify({
                "success": False,
                "error": f"No upcoming game found for {team_name}."
            }), 404

        local_time, event = result

        return jsonify({
            "success": True,
            "year": local_time.year,
            "month": local_time.month,
            "day": local_time.day,
            "hour": local_time.hour,
            "minute": local_time.minute,
            "countdown_time": local_time.isoformat(timespec="minutes")[:16],
            "event_id": event.get("id"),
            "event_name": event.get("name", ""),
            "short_name": event.get("shortName", "")
        })

    except requests.RequestException as e:
        return jsonify({
            "success": False,
            "error": "Error contacting ESPN."
        }), 502
    except ValueError as e:
        return jsonify(success=False, error=str(e)), 400

    except Exception as e:
        return jsonify({
            "success": False,
            "error": "Error fetching game."
        }), 500


if __name__ == "__main__":
    def shutdown(signum, frame):
        stop_process()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    from waitress import serve
    serve(app, host=HOST, port=5001, threads=4,
          max_request_body_size=app.config["MAX_CONTENT_LENGTH"], max_request_header_size=16384)
