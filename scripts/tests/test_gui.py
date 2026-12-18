import importlib.util
import json
from datetime import datetime, timezone
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = tempfile.TemporaryDirectory()
        with patch.dict(os.environ, SCOREBOARD_HOST="127.0.0.1", SCOREBOARD_STATE_DIR=cls.state.name):
            spec = importlib.util.spec_from_file_location('controller', Path(__file__).resolve().parents[1] / 'gui.py')
            cls.gui = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.gui)
        cls.gui.app.config['TESTING'] = True

    @classmethod
    def tearDownClass(cls):
        cls.gui.process = None
        cls.state.cleanup()

    def setUp(self):
        self.gui.process = None
        self.client = self.gui.app.test_client()
        self.headers = {
            'X-CSRF-Token': self.gui.CSRF_TOKEN,
        }

    def post(self, path, data):
        return self.client.post(path, json=data, headers=self.headers)

    def test_replace_display(self):
        old = self.gui.process = Mock()
        old.poll.return_value = None
        new = Mock()
        new.poll.return_value = None
        new.wait.side_effect = subprocess.TimeoutExpired("display", 0.3)
        headers = {**self.headers, "X-Replace-Display": "1"}
        with patch.object(self.gui, "stop_process") as stop, patch.object(subprocess, "Popen", return_value=new):
            self.assertEqual(self.client.post("/start", json={"mode": "bad"}, headers=headers).status_code, 400)
            stop.assert_not_called()
            self.assertEqual(self.client.post("/start", json={"NFL": "1"}, headers=headers).status_code, 200)
            stop.assert_called_once()
            self.assertEqual(self.client.get("/status").json["mode"], "nfl")
            for flag in ("NCAAF", "NCAAB", "MLB", "NCAABS"):
                result = self.client.post("/start", json={flag: "1"}, headers=headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(self.client.get("/status").json["mode"], flag.lower())
                self.assertIn("--" + flag.lower(), subprocess.Popen.call_args.args[0])
        self.gui.process = None

    def test_local_boundary(self):
        self.assertEqual(self.client.get("/", headers={"Host": "untrusted.example"}).status_code, 400)
        self.assertEqual(self.client.get("/", environ_overrides={"REMOTE_ADDR": "192.0.2.1"}).status_code, 403)
        self.assertEqual(self.post("/start", {"NFL": "1", "city": ["bad\x00city"]}).status_code, 400)
        self.assertEqual(self.post("/get_game_time", ["bad"]).status_code, 400)

    def test_passwordless_lan(self):
        self.addCleanup(self.gui.configure_access, "127.0.0.1")
        with patch.object(self.gui.socket, "gethostname", return_value="raspberrypi"):
            self.gui.configure_access("10.0.0.78", "10.0.0.0/24")
        url = "http://raspberrypi.local:5001"
        lan = {"REMOTE_ADDR": "10.0.0.10"}
        self.assertEqual(self.client.get(url + "/", environ_overrides=lan).status_code, 200)
        self.assertEqual(self.client.post(url + "/stop", environ_overrides=lan).status_code, 403)
        self.assertEqual(self.client.get(url + "/status", environ_overrides={"REMOTE_ADDR": "10.0.1.3"},
                                         headers={"X-Forwarded-For": "10.0.0.10"}).status_code, 403)
        self.assertEqual(self.client.get("http://other.example/", environ_overrides=lan).status_code, 400)

    def test_network_login_and_csrf(self):
        self.addCleanup(self.gui.configure_access, "127.0.0.1")
        self.gui.configure_access("0.0.0.0")
        path = Path(self.state.name, "controller-password")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        auth = ("scoreboard", path.read_text().strip())
        self.gui.configure_access("0.0.0.0")
        for route in ("/", "/status", "/settings", "/temperature"):
            self.assertEqual(self.client.get(route).status_code, 401)
        self.assertEqual(self.client.get("/", auth=("scoreboard", "wrong")).status_code, 401)
        self.assertEqual(self.client.get("/", auth=auth).status_code, 200)
        self.assertEqual(self.post("/stop", {}).status_code, 401)
        self.assertEqual(self.client.post("/stop", auth=auth).status_code, 403)
        self.assertEqual(self.client.post("/stop", auth=auth, headers=self.headers).status_code, 200)

    def test_password_free_access_and_csrf_required(self):
        self.assertEqual(self.client.get('/').status_code, 200)
        self.assertEqual(self.client.get('/status').status_code, 200)
        self.assertEqual(self.client.post('/start', json={}, headers={}).status_code, 403)
        self.assertEqual(self.client.get('/start', headers=self.headers).status_code, 405)
        self.assertEqual(self.client.get('/stop', headers=self.headers).status_code, 405)

    def test_page_renders_csrf_and_safe_city_elements(self):
        response = self.client.get('/', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.gui.CSRF_TOKEN, response.text)
        self.assertIn('document.createTextNode(city', response.text)
        Path(self.state.name, 'rendered.html').write_text(response.text)

    def test_api_http_errors_return_json(self):
        response = self.client.get('/start')
        self.assertEqual(response.status_code, 405)
        self.assertIn('POST', response.headers['Allow'])
        self.assertIn('HTTP 405', response.json['error'])
        self.assertEqual(self.client.get('/missing').status_code, 404)
        self.assertIn('HTTP 404', self.client.get('/missing').json['error'])

    def test_api_unexpected_error_returns_json_and_logs_exception(self):
        self.gui.process = Mock()
        self.gui.process.poll.side_effect = RuntimeError('test error')
        with patch.dict(self.gui.app.config, PROPAGATE_EXCEPTIONS=False), self.assertLogs(self.gui.app.logger):
            response = self.client.get('/status')
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json, {'error': 'Internal Server Error (HTTP 500). Check the controller log.'})

    def test_settings_persist_and_validate(self):
        settings = {'fields': {'mlb': True, 'default-city': 'League City, TX'}, 'cities': ["O'Fallon"], 'countdown': ['', '', '', '']}
        self.assertEqual(self.post('/settings', settings).status_code, 200)
        self.assertEqual(self.client.get('/settings', headers=self.headers).json, settings)
        self.assertEqual(__import__('json').loads(self.gui.SETTINGS_FILE.read_text()), settings)
        self.assertEqual(self.post('/settings', {'fields': []}).status_code, 400)

    def test_validation_blocks_bad_commands(self):
        for args in ({}, {'mode': 'rankings'}, {'mode': 'invalid'},
                     {'mode': 'sports', 'MLB': '1', 'conf': ['ACC|--nfl']},
                     {'mode': 'countdown', 'month': '2', 'day': '31', 'hour': '0', 'minute': '0'}):
            with self.subTest(args=args):
                self.assertEqual(self.post('/start', args).status_code, 400)

    def test_celebrations_validate_and_launch(self):
        for bad in ({"celebration_team": ["nfl:BOGUS"]}, {"celebration_seconds": "0"},
                    {"celebration_seconds": "301"}, {"celebration_preview": "../bad"}, {"celebration_preview_kind": "invalid"}):
            self.assertEqual(self.post('/start', dict(mode="sports", NFL="1", **bad)).status_code, 400)
        child = Mock(pid=1234)
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired("display", .3)
        with patch.object(self.gui.subprocess, 'Popen', return_value=child) as launch:
            response = self.post('/start', {"mode":"sports", "NFL":"1", "celebration_team":["nfl:DAL"]})
            self.assertEqual(response.status_code, 200)
            command = launch.call_args.args[0]
            self.assertEqual(command[-4:], ["--celebration-seconds", "30", "--celebration-team", "nfl:DAL"])
        self.gui.process = None
        with patch.object(self.gui.subprocess, 'Popen', return_value=child) as launch:
            self.assertEqual(self.post('/start', {"mode":"sports", "NFL":"1", "celebration_preview":"nfl:DAL", "celebration_seconds":"45"}).status_code, 200)
            self.assertIn("--celebration-preview", launch.call_args.args[0])
            self.assertIn("45", launch.call_args.args[0])

    def test_start_status_and_no_duplicate_start(self):
        child = Mock(pid=1234)
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired('display', .3)
        with patch.object(self.gui.subprocess, 'Popen', return_value=child) as launch:
            response = self.post('/start', {'mode': 'sports', 'MLB': '1'})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json['running'])
            self.post('/start', {'mode': 'sports', 'MLB': '1'})
            launch.assert_called_once()
            args, kwargs = launch.call_args
            self.assertTrue(Path(args[0][-2]).is_absolute())
            self.assertEqual(args[0][-1], '--mlb')
            self.assertEqual(kwargs['cwd'], self.gui.ROOT / 'RaspberryPI')
            self.assertTrue(kwargs['start_new_session'])
        self.assertTrue(self.client.get('/status', headers=self.headers).json['running'])
        child.poll.return_value = 1
        self.assertFalse(self.client.get('/status', headers=self.headers).json['running'])

    def test_apple_tv_mode_uses_paired_now_playing_worker(self):
        child = Mock()
        child.wait.side_effect = subprocess.TimeoutExpired('display', .3)
        with tempfile.TemporaryDirectory() as directory, patch.object(self.gui, 'STATE_DIR', Path(directory)), \
             patch.object(self.gui, 'find_spec', return_value=object()), \
             patch.object(self.gui.subprocess, 'Popen', return_value=child) as launch:
            self.assertEqual(self.post('/start', {'mode': 'apple-tv'}).status_code, 400)
            launch.assert_not_called()
            credentials = Path(directory) / 'apple-tv.conf'
            credentials.touch()
            self.assertEqual(self.post('/start', {'mode': 'apple-tv', 'apple_tv_name': 'Living Room'}).status_code, 200)
            command = launch.call_args.args[0]
            self.assertEqual(command[command.index('--storage') + 1], str(credentials))
            self.assertEqual(command[-2:], ['--name', 'Living Room'])
            self.assertIn(str(self.gui.ROOT / 'scripts' / 'apple_tv.py'), command)

    def test_team_countdown_uses_fresh_absolute_game_time(self):
        child = Mock()
        child.wait.side_effect = subprocess.TimeoutExpired("display", .3)
        kickoff = datetime(2027, 1, 2, 1, 30, tzinfo=timezone.utc)
        with patch.object(self.gui, 'find_next_game', return_value=(kickoff, {})) as schedule, \
             patch.object(self.gui.subprocess, 'Popen', return_value=child) as launch:
            response = self.post('/start', {'mode': 'countdown', 'team_abbr': 'NEB',
                                 'sport': 'baseball', 'league': 'college-baseball', 'month': '11'})
            self.assertEqual(response.status_code, 200)
            schedule.assert_called_once_with('NEB', 'baseball', 'college-baseball')
            command = launch.call_args.args[0]
            self.assertEqual(command[command.index('--countdown-at') + 1], str(int(kickoff.timestamp())))
            self.assertNotIn('--month', command)

    def test_football_countdown_passes_matchup_and_optional_odds(self):
        game = {'id': '123', 'competitions': [{
            'neutralSite': True, 'broadcasts': [{'type': {'shortName': 'TV'}, 'media': {'shortName': 'CBS'}}],
            'competitors': [{'homeAway': 'away', 'team': {'abbreviation': 'NEB'}, 'curatedRank': {'current': 25}},
                            {'homeAway': 'home', 'team': {'abbreviation': 'IOWA'}}],
        }]}
        summary = {'header': {'competitions': [{'competitors': [
            {'homeAway': 'away', 'team': {'abbreviation': 'NEB', 'color': '#e31937', 'alternateColor': 'ffffff'},
             'record': [{'type': 'total', 'summary': '7-4'}]},
            {'homeAway': 'home', 'team': {'abbreviation': 'IOWA', 'color': 'bad', 'alternateColor': 'fcd116'}, 'rank': 13,
             'record': [{'type': 'total', 'summary': '9-2'}]},
        ]}]}, 'pickcenter': [{'details': 'IOWA -3.5', 'overUnder': 42.5}]}
        kickoff = self.gui.pytz.timezone('US/Central').localize(datetime(2027, 1, 2, 11))
        child = Mock()
        child.wait.side_effect = subprocess.TimeoutExpired('display', .3)
        with patch.object(self.gui, 'find_next_game', return_value=(kickoff, game)), \
             patch.object(self.gui.requests, 'get') as get, \
             patch.object(self.gui.subprocess, 'Popen', return_value=child) as launch:
            args = {'mode': 'countdown', 'team_abbr': 'NEB', 'sport': 'football', 'league': 'college-football'}
            get.return_value.json.return_value = summary
            self.assertEqual(self.post('/start', args).status_code, 200)
            get.assert_called_once()
            command = launch.call_args.args[0]
            card = json.loads(command[command.index('--countdown-matchup') + 1])
            self.assertEqual(card, {'away': 'NEB', 'home': 'IOWA', 'neutral': True,
                                    'kickoff': 'SAT 11:00 AM CT | CBS', 'odds': '',
                                    'away_rank': 25, 'home_rank': 13,
                                    'away_record': '7-4', 'home_record': '9-2',
                                    'away_color': 'e31937', 'away_alt_color': 'ffffff',
                                    'home_alt_color': 'fcd116'})
            self.gui.process = None
            self.assertEqual(self.post('/start', dict(args, countdown_odds='1')).status_code, 200)
            command = launch.call_args.args[0]
            card = json.loads(command[command.index('--countdown-matchup') + 1])
            self.assertEqual(card['odds'], 'IOWA -3.5 | O/U 42.5')

    def test_other_sports_launch_with_matchup_and_without_odds(self):
        kickoff = datetime(2027, 1, 2, 1, 30, tzinfo=timezone.utc)
        game = {'id': '123', 'competitions': [{
            'competitors': [{'homeAway': side, 'team': {'abbreviation': abbr}}
                            for side, abbr in [('away', 'NEB'), ('home', 'IOWA')]],
        }]}
        child = Mock()
        child.wait.side_effect = subprocess.TimeoutExpired('display', .3)
        with patch.object(self.gui, 'find_next_game', return_value=(kickoff, game)), \
             patch.object(self.gui.requests, 'get') as get, \
             patch.object(self.gui.subprocess, 'Popen', return_value=child) as launch:
            get.return_value.json.return_value = {'broadcasts': [{'names': ['ESPN+']}],
                                                'pickcenter': [{'overUnder': 145.5}]}
            for sport, league in [('baseball', 'college-baseball'), ('basketball', 'mens-college-basketball'),
                                  ('volleyball', 'womens-college-volleyball')]:
                with self.subTest(sport=sport):
                    self.gui.process = None
                    response = self.post('/start', {'mode': 'countdown', 'team_abbr': 'NEB',
                                         'sport': sport, 'league': league, 'countdown_odds': '1'})
                    self.assertEqual(response.status_code, 200)
                    command = launch.call_args.args[0]
                    card = json.loads(command[command.index('--countdown-matchup') + 1])
                    self.assertEqual((card['away'], card['home'], card['odds']), ('NEB', 'IOWA', ''))
                    self.assertIn('ESPN+', card['kickoff'])
                    self.assertTrue(get.call_args.args[0].endswith(f'/{sport}/{league}/summary'))

    def test_next_game_resolves_team_id_and_skips_inactive_games(self):
        def response(payload):
            return Mock(status_code=200, **{'json.return_value': payload})
        index = {'sports': [{'leagues': [{'teams': [{'team': {'id': '99', 'abbreviation': 'NEB'}}]}]}]}
        events = [
            {'id': 'later', 'date': '2027-02-17T01:00Z'},
            {'id': 'canceled', 'date': '2027-02-13T01:00Z',
             'status': {'type': {'state': 'pre', 'name': 'STATUS_CANCELED'}}},
            {'id': 'next', 'date': '2027-02-15T01:00Z'},
        ]
        with patch.object(self.gui, 'datetime', wraps=datetime) as clock, \
             patch.object(self.gui.requests, 'get', side_effect=[
                 response(index), response({'season': {'year': 2026}}), response({'events': events})
             ]) as get:
            clock.now.return_value = datetime(2026, 12, 31, tzinfo=timezone.utc)
            kickoff, event = self.gui.find_next_game('NEB', 'baseball', 'college-baseball')
        self.assertEqual(event['id'], 'next')
        self.assertEqual(kickoff.isoformat(), '2027-02-14T19:00:00-06:00')
        self.assertTrue(get.call_args.args[0].endswith('/teams/99/schedule'))
        self.assertEqual(get.call_args.kwargs['params'], {'season': 2027})

    def test_countdown_team_options_and_exact_team_schedule(self):
        entries = [{'id': '7', 'abbreviation': 'PAC', 'displayName': 'Pacific Lutheran Lutes'},
                   {'id': '8', 'abbreviation': 'PAC', 'displayName': 'Pacific Tigers'},
                   {'id': '99', 'abbreviation': 'NEB', 'displayName': 'Nebraska Cornhuskers'},
                   {'id': '100', 'abbreviation': 'TBD', 'displayName': 'TBD'}]
        index = {'sports': [{'leagues': [{'teams': [{'team': team} for team in entries]}]}]}
        with patch.object(self.gui.requests, 'get', return_value=Mock(**{'json.return_value': index})) as get:
            response = self.client.get('/countdown-teams/college-baseball')
            self.assertEqual(response.status_code, 200)
            self.assertEqual([team['id'] for team in response.json['teams']], ['99', '7', '8'])
            self.assertEqual(self.client.get('/countdown-teams/unknown').status_code, 400)
            get.assert_called_once()
        event = {'events': [{'id': 'next', 'date': '2027-02-15T01:00Z'}]}
        with patch.object(self.gui, 'datetime', wraps=datetime) as clock, \
             patch.object(self.gui.requests, 'get', side_effect=[
                 Mock(**{'json.return_value': index}), Mock(**{'json.return_value': event})
             ]) as get:
            clock.now.return_value = datetime(2026, 12, 31, tzinfo=timezone.utc)
            self.assertIsNotNone(self.gui.find_next_game('PAC', 'baseball', 'college-baseball', team_id='8'))
            self.assertTrue(get.call_args.args[0].endswith('/teams/8/schedule'))

    def test_modes_build_expected_arguments(self):
        cases = [
            ({'mode': 'sports', 'NFL': '1', 'live_only': '1'}, ['--live-only', '--nfl']),
            ({'mode': 'sports', 'NCAAVB': '1', 'scrolling': '1'}, ['--scrolling', '--ncaavb']),
            ({'mode': 'sports', 'NCAAMVB': '1', 'live_only': '1'}, ['--live-only', '--ncaamvb']),
            ({'mode': 'sports', 'school_team': ' neb '}, ['--school-team', 'NEB']),
            ({'mode': 'sports', 'school_team': 'NEB', 'NFL': '1', 'conf': ['ACC|ncaaf'], 'live_only': '1'},
             ['--live-only', '--school-team', 'NEB']),
            ({'mode': 'weather'}, ['--weather_display']),
            ({'mode': 'weather', 'default_city': 'League City, TX', 'city': ['Dallas, TX']},
             ['--weather_display', '--default-city', 'League City, TX', '--city', 'Dallas, TX']),
            ({'mode': 'weather', 'default_city': '   '}, ['--weather_display']),
            ({'mode': 'sports', 'MLB': '1', 'scrolling': '1'}, ['--scrolling', '--mlb']),
            ({'mode': 'sports', 'MLB': '1', 'scrolling': '0'}, ['--mlb']),
            ({'mode': 'weather', 'city': ["O'Fallon", 'Chicago']},
             ['--weather_display', '--city', "O'Fallon", '--city', 'Chicago']),
            ({'mode': 'rankings', 'NCAAFRankings': '1', 'NCAABRankings': '1'},
             ['--college-football-rankings', '--mens-college-basketball-rankings']),
            ({'mode': 'countdown', 'month': '12', 'day': '25', 'hour': '0', 'minute': '0', 'event': 'Christmas'},
             ['--countdown_display', '--event', 'Christmas', '--month', '12', '--day', '25', '--hour', '0', '--minute', '0']),
        ]
        for data, expected in cases:
            with self.subTest(mode=data['mode']):
                self.gui.process = None
                child = Mock()
                child.wait.side_effect = subprocess.TimeoutExpired('display', .3)
                with patch.object(self.gui.subprocess, 'Popen', return_value=child) as launch:
                    self.assertEqual(self.post('/start', data).status_code, 200)
                    command = launch.call_args.args[0]
                    executable = command.index(str(self.gui.ROOT / 'RaspberryPI' / 'espn_jsonc'))
                    self.assertEqual(command[executable + 1:], expected)

    def test_platform_launch_permissions(self):
        executable = str(self.gui.ROOT / 'RaspberryPI' / 'espn_jsonc')
        for platform, uid, prefix in [('darwin', 501, []), ('linux', 1000, ['sudo', '-n']), ('linux', 0, [])]:
            with self.subTest(platform=platform, uid=uid):
                self.gui.process = None
                child = Mock()
                child.wait.side_effect = subprocess.TimeoutExpired('display', .3)
                with patch.object(self.gui.sys, 'platform', platform), patch.object(self.gui.os, 'geteuid', return_value=uid), patch.object(self.gui.subprocess, 'Popen', return_value=child) as launch:
                    self.assertEqual(self.post('/start', {'NFL': '1'}).status_code, 200)
                    self.assertEqual(launch.call_args.args[0], prefix + [executable, '--nfl'])

    def test_start_errors_are_reported(self):
        with patch.object(self.gui.subprocess, 'Popen', side_effect=FileNotFoundError('missing')):
            self.assertEqual(self.post('/start', {'MLB': '1'}).status_code, 500)
        child = Mock()
        child.wait.return_value = 1
        with patch.object(self.gui.subprocess, 'Popen', return_value=child):
            self.assertEqual(self.post('/start', {'MLB': '1'}).status_code, 500)

    def test_stop_waits_and_escalates(self):
        child = Mock(pid=1234)
        child.poll.return_value = None
        child.wait.side_effect = [subprocess.TimeoutExpired('display', 5), 0]
        self.gui.process = child
        with patch.object(self.gui.os, 'killpg') as kill:
            self.assertEqual(self.post('/stop', {}).json, {'running': False})
            self.assertEqual(kill.call_args_list[0].args, (1234, signal.SIGTERM))
            self.assertEqual(kill.call_args_list[1].args, (1234, signal.SIGKILL))
        self.assertIsNone(self.gui.process)
        self.assertEqual(self.post('/stop', {}).json, {'running': False})


if __name__ == '__main__':
    unittest.main()
