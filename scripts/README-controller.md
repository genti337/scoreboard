# iPhone scoreboard controller

Manual runs listen on the same computer only. The supplied Pi service enables network access with a separate randomly generated password. **HTTP sends this password without encryption.** Use direct HTTP only on a trusted private network. Never forward port 5001. For encrypted access, keep the Pi bound to `127.0.0.1` and use SSH port forwarding from your Mac (`ssh -N -L 5001:127.0.0.1:5001 username@raspberrypi.local`, then open `http://127.0.0.1:5001`). Loopback access trusts local processes, including SSH clients allowed to forward ports. Do not put an unauthenticated reverse proxy in front of it.

## Install on the Pi

From the repository root, after building `RaspberryPI/espn_jsonc`:

```sh
python3 -m venv .venv-controller
.venv-controller/bin/pip install -r scripts/requirements-controller.txt
```

For a manual run:

```sh
.venv-controller/bin/python scripts/gui.py
```

On macOS, the controller launches the emulator directly without `sudo`. Run the controller from Terminal and open `http://localhost:5001` on the same Mac. On the Pi, the display command uses `sudo -n` when the controller is not root. It fails visibly if passwordless permission is unavailable. Use the boot service below for unattended hardware access instead of granting broad passwordless sudo access.

For iPhone access, use the boot service below or explicitly set `SCOREBOARD_HOST` to the Pi’s LAN IP before launching. On the same Wi-Fi, open `http://<pi-local-ip>:5001` in Safari. Sign in as **scoreboard**. Read the generated password privately on the Pi with `sudo cat /var/lib/scoreboard-controller/controller-password` (manual runs use `.controller/controller-password`). To rotate it, stop the service, remove only that password file and restart the service. Keep the file private with mode 0600. CSRF protection still applies after login.

For optional password-free home access, set both `Environment=SCOREBOARD_HOST=10.0.0.78` and `Environment=SCOREBOARD_PASSWORDLESS_LAN=10.0.0.0/24` in a systemd service override, substituting the Pi’s private address and subnet. Restart after reloading systemd. Any device on that subnet can control the display. Use the Pi’s IP, hostname or hostname.local directly. Remove the passwordless setting to restore login.

**Upgrading an existing service** requires setting `Environment=SCOREBOARD_HOST=0.0.0.0` or the desired LAN IP under `[Service]` to retain iPhone access. Without it the controller defaults to loopback. Preserve your checkout paths and any local overrides. Reload systemd and restart the service after updating. Restarting stops an active display.

In Sports mode, enable **Scroll scores** for scrolling instead of the static layout. The selection is saved with the other settings and applies the next time you start the display. Rankings scroll automatically. Enable **Only show live games** to hide upcoming and finished games in Sports mode (static or scrolling). If none of the selected games are live, the board displays “No live games” and keeps checking the full schedule for upcoming starts. Stop and Start to apply changes. Direct launches can use `--live-only`, for example `./espn_jsonc --nfl --scrolling --live-only`.

In Sports mode, select **Women's college volleyball** or **Men's college volleyball** and enable **Scroll scores** for the volleyball ticker. Match cards show sets won and points by set, or the start time for upcoming matches. Direct launches can use `./espn_jsonc --ncaavb --scrolling` or `./espn_jsonc --ncaamvb --scrolling`.

## Team logo updates

From the repo root, generate team BMPs for NFL, college football, NBA, men's college basketball, MLB, college baseball, and women's and men's college volleyball. The generator writes to `images/<league>/<ABBR>.bmp`. When multiple ESPN teams with artwork share an abbreviation, additional BMPs carry the ESPN team ID so the scoreboard can distinguish them.

```bash
.venv-controller/bin/python -m pip install Pillow
.venv-controller/bin/python scripts/get_team_logos2.py --missing-only
```

Omit `--missing-only` to refresh existing logos. ESPN's dark-background artwork is preferred by default. To refresh one league or team, use `--league mens-college-basketball` or `--league mens-college-basketball --teams NEB,BTLR`. A refresh leaves files for teams outside its selection in place. The generated team folders are Git-ignored. Run the generator on the Pi or copy the generated league folders into the Pi checkout's `images/` directory. Reload the controller page and stop and start the display so it reloads the BMPs.

## Follow a school

In Sports mode, enter an ESPN team abbreviation such as `NEB` in **Follow a school across sports**. This uses the school's games from the college football, men's college basketball, college baseball, and women's and men's college volleyball scoreboards. The school selection takes precedence over the league and conference checkboxes. Clear it to use those checkboxes again. Scroll scores and Only show live games also work with a school selected. Direct launches can use `./espn_jsonc --school-team NEB --scrolling`.

When a league scoreboard has no game for the selected school, the display checks the school's schedule for a live game, its next matchup, or its latest result if no matchup is scheduled.

## Team countdown

In Countdown mode, choose a **Sport**, then search by team name or abbreviation to narrow the **Team** dropdown. The display shows both team logos, the matchup, and each team's rank and overall record when ESPN provides them. The timer stays visible above the scheduled start and TV network. For football, enable **Show football spread and over/under** to alternate the bottom row between kickoff details and the betting line every eight seconds.

## Football scoring celebrations

In Sports mode, enable **Scoring celebrations**, then use the NFL/College filter and abbreviation search to add teams. Selected teams appear as removable chips; up to 30 teams can be selected. Existing saved selections are preserved. Each celebration takes over the full board for **30 seconds by default**; change the duration to any value from 1–300 seconds. The team logos, event, score, and pulsing team-color border appear before the normal display resumes. Celebrations show the event and score without a separate bottom score-change line. Combined touchdown/PAT updates show the six-point score first, followed by the conversion score. Touchdowns include referees raising their arms every four seconds and falling team-colored confetti around the steady text. Choices persist with your other settings. Stop and Start to apply changes.

Enable the corresponding football league above. Conference filters still determine which games are monitored. Touchdowns, successful PATs, two-point conversions, field goals, and safeties are supported; missed or blocked field goals and PATs get a no-good announcement with referees waving their arms horizontally. These alerts follow the selected kicking team, use the same duration, and do not show confetti. Attempts explicitly marked no play or nullified are ignored. ESPN can combine a touchdown and conversion into one entry; they are queued separately, each for the configured duration. Initial game data establishes a baseline without celebrating earlier scores. Live games poll every 10 seconds. With no live games, the controller waits until one minute before the next scheduled start, refreshing the schedule at least every 15 minutes. Missing start times, delayed starts, and fetch failures retry every 60 seconds. Detection follows ESPN updates and can be delayed by the feed or network.

Interceptions, fumble recoveries that change possession, and turnovers on downs celebrate the selected team that gains possession. The board shows moving possession arrows, team colors, and the score. Turnovers returned for touchdowns use the touchdown celebration.

With the display stopped, select a team and choose an event and press **Preview celebration** to start a sample celebration. Afterward, normal scores appear; Stop and Start again to use your regular selections. The preview fetches the selected team's colors from ESPN and uses the same text and border colors as live celebrations. Allow a moment for the team lookup; if it fails, the controller log reports the error.

For direct launches:

```sh
cd RaspberryPI
./espn_jsonc --nfl --celebration-team nfl:DAL --celebration-seconds 30
# College example: --ncaaf --celebration-team college-football:NEB
```

Rebuild the C++ executable and restart the controller service after installing this update.

## Apple TV Now Playing

This mode shows the title, artist or app, and playback state reported by a paired Apple TV on the same network as the Pi. Titles wider than the matrix scroll. Some apps provide only partial playback information.

From the repo root on the Pi, install the optional dependency and run the [pyatv pairing wizard](https://pyatv.dev/documentation/atvremote/#set-up-a-device-with-wizard). Wake the Apple TV, select it in the wizard, and enter the PIN it displays.

```sh
.venv-controller/bin/python -m pip install 'pyatv>=0.14,<1' 'srptools==1.0.1'
sudo .venv-controller/bin/python -c 'import asyncio; from pyatv.scripts.atvremote import main; loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop); raise SystemExit(main())' --storage-filename /var/lib/scoreboard-controller/apple-tv.conf wizard
```

The `srptools` pin avoids a pairing API incompatibility with pyatv 0.18.0. If the wizard reports an `SRPClientSession` argument error, rerun the install command and start the wizard again with the new PIN.

These commands assume the systemd controller service is installed. For a manually run controller, pair without `sudo` and use its state directory, such as `.controller/apple-tv.conf`. Keep the pairing file in that state directory.

Rebuild with `make -C RaspberryPI` and restart with `./restart-gui.sh`. Select **Apple TV Now Playing** in the controller and click **Start Display**. If multiple paired devices are on the network, enter the Apple TV's device name.

### Bose Smart Ultra soundbar volume

On the Pi, wake the soundbar and run these commands from the repo root. The setup discovers the soundbar by IP, signs in to your Bose account, and verifies its volume. It saves tokens in the controller state directory. Enter the password at the prompt.

```sh
.venv-controller/bin/python -m pip install 'pybose==2026.12.4'
sudo .venv-controller/bin/python scripts/bose_volume.py --storage /var/lib/scoreboard-controller/bose-volume.json
```

Stop and start **Apple TV Now Playing** after setup. The display reads volume and mute from the soundbar over the local network. The optional [pybose library](https://pypi.org/project/pybose/2026.12.4/) uses Bose sign-in to obtain and refresh its access token. If sign-in expires or the soundbar's IP changes, run setup again. For a manually run controller, use its state directory instead.

For an account that uses **Continue with Google**, add `--local` to the setup command. This tests whether the soundbar accepts a local volume read without account sign-in. Setup saves the connection only after it verifies a volume response.

## Start at boot

Edit every `/home/pi/scoreboard` path in `scripts/systemd/scoreboard-controller.service` to match the Pi's checkout, then run:

```sh
sudo cp scripts/systemd/scoreboard-controller.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now scoreboard-controller
```

Only trusted administrators should be able to write to the checkout, virtual environment and parent directories. The service runs as root because the LED matrix requires hardware access. It uses a read-only filesystem except its private state directory and temporary files. Restrict access to your trusted LAN. Stop any manually launched controller/display before starting it. Run one controller instance; status tracks only the display process it launched, not unrelated displays started from a terminal.

Settings live in `/var/lib/scoreboard-controller` with the service, or `.controller` for manual runs. Copy `settings.json` between those directories if migrating saved selections. Settings persist across browser refreshes and controller restarts. A stopped display stays stopped; saved selections are applied when you press Start. The service restarts the controller after failures and starts it at boot; it does not automatically turn on the display.

```sh
sudo systemctl status scoreboard-controller
sudo journalctl -u scoreboard-controller -f
./restart-gui.sh
```

Run `./restart-gui.sh` from the repo root to restart the GUI and check that its service is active. From elsewhere, run the script using the checkout's full path.

The controller launches the binary with `RaspberryPI` as its working directory so fonts/images resolve. Start and stop are serialized, shutdown waits for termination and escalates to kill if needed, and systemd cleans up the whole process group on service shutdown. Use Stop before changing display modes, then Start. An iPhone Home Screen bookmark gives quick access.

## Verification

```sh
.venv-controller/bin/python -m unittest discover -s scripts/tests -v
```

Tests mock the hardware executable and use temporary state. Physical LED rendering, privileged process behavior, and the systemd unit must also be checked on the Pi.

## Display exits immediately under systemd

If the journal shows a successful data fetch followed by `All threads stopped.`, rebuild the scoreboard with the updated `main.cpp`. Earlier versions treated closed standard input as a request to stop. Service launches now wait for SIGTERM/SIGINT; terminal launches still support Enter to stop.

From the repository root on the Pi:

```sh
make -C RaspberryPI
sudo systemctl restart scoreboard-controller
```

Refresh Safari and press Start again. Updating only `gui.py` does not replace the compiled scoreboard executable.

## Default weather location

In Weather mode, enter a **Default location**, such as `League City, TX`, to use that city instead of IP detection. This field is saved automatically with your other selections. Leave it blank to estimate the location from the Pi's public IP address. Stop and start the display to apply changes.

Additional cities entered in the controller or with repeated `--city` arguments join the rotation after the default location. Location lookup failures are logged; successfully fetched cities can still display.

From `RaspberryPI`:

```sh
# Automatic IP-based location via HTTPS to ipwho.is (receives your public IP)
sudo ./espn_jsonc --weather_display

# League City as the default, with Dallas as an additional city
sudo ./espn_jsonc --weather_display --default-city "League City, TX" --city "Dallas, TX"
```

Rebuild with `make` after updating the C++ source, then restart the controller service and refresh Safari.

## Weather sources and display

The large temperature prefers a **nearby NWS station observation**. `OBS 15m` shows the reading’s age; an alternating label identifies the station and approximate distance in miles. The code tries the three nearest stations within 50 km (31 miles), accepting valid temperatures no more than 90 minutes old and rejecting explicitly questionable/erroneous/missing quality flags. If no usable reading is available, it falls back to the **NWS hourly forecast**; `FCST 1PM` identifies that forecast hour in the selected location’s local time; temperatures use Fahrenheit. The first card shows the observation (or forecast fallback) and today’s forecast calendar-day H/L. An observation icon is used when provided; a missing observation icon is left blank rather than substituting a forecast icon. The next cards show upcoming hours; daily cards show daytime forecasts with the following overnight low. Every five seconds the smaller cards rotate through rain probability, temperature/overnight low (`L`), and daytime high (`H`). A city stays on screen for all three pages.

- **Hourly and daytime/overnight forecasts:** [National Weather Service](https://www.weather.gov/documentation/services-web-api), using the forecast grid returned for your coordinates.
- **Today’s calendar-day high/low:** [Open-Meteo](https://open-meteo.com/en/docs), requested in Fahrenheit for one local day. These are model forecasts and may differ from NWS. They are not the range across the coming week or observed temperatures.
- **Location:** an explicitly configured city is preferable to public-IP location, which can resolve to the ISP’s location. Include city and state for an unambiguous match. Coordinates are cached for the process lifetime; restart after changing network location when using automatic detection.

Forecasts refresh every five minutes. Failed refreshes retry after 30 seconds and retain each location’s last successful forecast. `OLD` means that location has not refreshed successfully for more than 30 minutes; it describes fetch age, not the meteorological model’s issue time. Unknown temperatures/rain chances display `--`. An unavailable daily high/low source does not discard the NWS hourly forecast. Network requests have connection and overall timeouts.

The review corrected a weekly-extremes bug in the old “today” H/L calculation, null precipitation handling, night/day pairing, clipped layouts, and ambiguous temperature labeling. A forecast provider change by itself does not demonstrate better accuracy. Nearby observations are optional and refresh with the forecast cycle. A missing station response does not discard the forecasts. Station readings can differ from conditions at your exact address, and NWS notes that quality-control processing can delay observations by about 20 minutes. Cached observations automatically stop displaying when they exceed the 90-minute age limit. Comparing stored forecasts against local observations over several weeks would be the useful way to judge provider accuracy for your location.

Run the weather parser and headless layout checks on the Mac with `make -C RaspberryPI test-weather`.

## Optional Siri and HomePod control

The HomeKit bridge runs as a normal Pi user and talks to the controller through its existing LAN interface. It requires the password-free LAN configuration above, a reserved Pi IPv4 address and the updated controller. Keep the existing CSRF check enabled. Use only on a trusted LAN. Do not forward ports 5001 or 51826.

From the Pi checkout at `~/apps/scoreboard`, replace the example address with the controller's LAN address.

```sh
python3 -m venv .venv-siri
.venv-siri/bin/pip install -r scripts/requirements-siri.txt
mkdir -p ~/.config
echo SCOREBOARD_HOST=192.0.2.1 > ~/.config/scoreboard-siri.env
systemctl --user link "$PWD/scripts/systemd/scoreboard-siri.service"
systemctl --user daemon-reload
systemctl --user enable --now scoreboard-siri
sudo loginctl enable-linger "$USER"
```

On the Pi, privately read the current setup code with `cat ~/.local/state/scoreboard-siri/pairing-code`. In Apple Home choose Add Accessory, More Options and Scoreboard Bridge, then enter the code. This DIY bridge may show an uncertified accessory warning. Keep the state directory private. The code may change when an unpaired service restarts.

Scoreboard starts the saved web selections and stops any display. NFL Scores, Nebraska Scores, College Football Scores, College Basketball Scores (men’s), MLB Scores and College Baseball Scores use saved scrolling, live-only and celebration preferences. Each league switch selects just that league, ignoring saved school and conference filters. Weather Board, Now Playing Board and Game Day use saved cities, Apple TV and countdown selections. Configure a valid countdown first. Starting a preset replaces the running display without saving the preset to the GUI. Turning off an inactive preset leaves other modes running. Home checks the actual display every three seconds. If a command fails, try the selection in the GUI to see validation errors.

Use `systemctl --user status scoreboard-siri` to check it or `systemctl --user disable --now scoreboard-siri` to stop it. Leave lingering enabled if another service needs it.
