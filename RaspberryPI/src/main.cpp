#include "../include/FetchData.hh"
#include "../include/ESPNParser.hh"
#include "../include/WeatherParser.hh"
#include "../include/SportsDisplay.hh"
#include "../include/WeatherDisplay.hh"
#include "../include/CountdownDisplay.hh"
#include "../include/ScrollClock.hh"
#include "../include/SportsPolling.hh"
#include "../include/ProcessLifetime.hh"
#include "../include/ScoringCelebrations.hh"
#include "../include/NowPlayingCelebrations.hh"

#include <iostream>
#include <vector>
#include <thread>
#include <atomic>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <ctime>
#include <chrono>
#include <limits>
#include <fstream>
#include "led-matrix.h"



#include "led-matrix.h"

using namespace rgb_matrix;
using namespace Magick;


int month = 1;
int day = 1;
int hour = 0;
int minute = 0;
std::string event_name = "";
std::time_t countdown_at = 0;
std::string apple_tv_status_path;

// C++17-safe alias for days
using days = std::chrono::duration<long long, std::ratio<86400>>;

bool getCoordinatesFromLocation(double& lat, double& lon) {
    FetchData geo("https://ipwho.is/?fields=success,latitude,longitude");
    auto j = json::parse(geo.fetch(), nullptr, false);
    if (!j.is_object() || j.value("success", false) != true ||
        !j.contains("latitude") || !j["latitude"].is_number() ||
        !j.contains("longitude") || !j["longitude"].is_number()) return false;
    lat = j["latitude"];
    lon = j["longitude"];
    return lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180;
}

bool getCoordinatesFromCity(const std::string& city, double& lat, double& lon) {
    CURL* curl = curl_easy_init();
    if (!curl) return false;
    char* escaped = curl_easy_escape(curl, city.c_str(), 0);
    if (!escaped) { curl_easy_cleanup(curl); return false; }
    std::string url = "https://nominatim.openstreetmap.org/search?format=json&limit=1&q=" + std::string(escaped);


    curl_free(escaped);
    curl_easy_cleanup(curl);

    FetchData fetcher(url);
    std::string result = fetcher.fetch();

    auto j = json::parse(result, nullptr, false);

    if (!j.is_array() || j.empty()) return false;

    lat = stod(j[0]["lat"].get<std::string>());
    lon = stod(j[0]["lon"].get<std::string>());

    return true;
}

struct DisplayData {
    std::mutex mutex;
    std::deque<ScoringCelebration> celebrations;
    std::shared_ptr<const std::vector<Competition>> competitions;
    std::shared_ptr<const std::vector<Weather>> weather;
};

struct LeagueTeams {
    std::map<std::string, std::string> id_by_abbr;
    std::map<std::string, json> team_by_id;
};

static LeagueTeams fetchLeagueTeams(const std::string& league_url) {
    FetchData fetcher(league_url + "/teams?limit=1000");
    const auto index = json::parse(fetcher.fetch());
    LeagueTeams teams;
    for (const auto& sport : index.at("sports")) {
        for (const auto& league : sport.at("leagues")) {
            for (const auto& entry : league.at("teams")) {
                const auto& team = entry.at("team");
                const auto team_id = team.find("id");
                if (team_id == team.end() || !team_id->is_string()) continue;
                const auto id = team_id->get<std::string>();
                if (const auto abbr = team.find("abbreviation"); abbr != team.end() && abbr->is_string())
                    teams.id_by_abbr.try_emplace(abbr->get<std::string>(), id);
                teams.team_by_id.try_emplace(id, team);
            }
        }
    }
    return teams;
}

void fetch_loop(std::atomic<bool>& running, 
                ESPNParser& parser, 
                WeatherParser& weather_parser, 
                DisplayData& shared_data,
                std::vector<std::string>& sports,
                std::vector<std::string>& conferences,
                std::vector<std::string>& leagues,
                std::vector<std::string>& cities,
                std::string active_display,
                std::string default_city,
                std::string school_team,
                std::set<std::string> celebration_teams,
                std::string celebration_preview, std::string celebration_preview_kind) {
    std::map<std::string, Weather> last_weather;
    std::map<std::string, std::pair<double, double>> weather_coordinates;
    ScoringCelebrations scoring;
    std::map<std::string, LeagueTeams> league_teams;
    std::map<std::string, std::string> basketball_records;
    auto next_standings_refresh = std::chrono::steady_clock::time_point::min();
    std::string err;

    if (!celebration_preview.empty()) {
        try {
            const auto colon = celebration_preview.find(':');
            if (colon == std::string::npos) throw std::invalid_argument("Expected league:team for preview");
            const auto league = celebration_preview.substr(0, colon);
            const auto abbreviation = celebration_preview.substr(colon + 1);
            FetchData fetcher("https://site.api.espn.com/apis/site/v2/sports/football/" +
                              league + "/teams/" + abbreviation);
            auto preview = previewCelebration(league, abbreviation, json::parse(fetcher.fetch()), celebration_preview_kind);
            std::lock_guard<std::mutex> lock(shared_data.mutex);
            shared_data.celebrations.push_back(std::move(preview));
        } catch (const std::exception& error) {
            std::cerr << "Unable to load preview team colors: " << error.what() << std::endl;
        }
    }

    while (running) {
        printf("Fetching Data!\n");

        std::cout << "Active Display : " << active_display << std::endl;
        //std::cout << "Cities : " << cities[0] << std::endl;

        if (active_display == "weather") {
            auto next_weather = std::make_shared<std::vector<Weather>>();
            bool complete = true;
            // A blank default uses the Pi's automatically detected location.
            std::vector<std::string> locations{default_city};
            locations.insert(locations.end(), cities.begin(), cities.end());
            for (const auto& city : locations) {
                try {
                    double lat, lon;
                    const auto cached = weather_coordinates.find(city);
                    if (cached != weather_coordinates.end()) {
                        lat = cached->second.first; lon = cached->second.second;
                    } else {
                        if (!(city.empty() ? getCoordinatesFromLocation(lat, lon) : getCoordinatesFromCity(city, lat, lon)))
                            throw std::runtime_error("Unable to find city coordinates");
                        weather_coordinates[city] = {lat, lon};
                    }
                    std::ostringstream url;
                    url << "https://api.weather.gov/points/" << std::fixed
                        << std::setprecision(4) << lat << "," << lon;
                    FetchData fetcher(url.str());
                    Weather forecast;
                    weather_parser.parseWeather(fetcher.fetch(), forecast);
                    if (forecast.hourlyForecast.empty()) {
                        throw std::runtime_error("No hourly forecast returned");
                    }
                    if (!city.empty()) {
                        forecast.city = city;
                        forecast.state.clear();
                    }
                    last_weather[city] = forecast;
                    next_weather->push_back(std::move(forecast));
                } catch (const std::exception& error) {
                    complete = false;
                    const auto previous = last_weather.find(city);
                    if (previous != last_weather.end()) next_weather->push_back(previous->second);
                    std::cerr << "Weather fetch failed for " << (city.empty() ? "current location" : city) << ": " << error.what() << std::endl;
                }
            }
            if (!next_weather->empty()) {
                std::lock_guard<std::mutex> lock(shared_data.mutex);
                shared_data.weather = std::move(next_weather);
            }
            std::cout << "Finished fetching weather data!" << std::endl;
            for (int second = 0; second < (complete ? 300 : 30) && running; ++second)
                std::this_thread::sleep_for(std::chrono::seconds(1));

        } else if (active_display == "sports") {

            auto next_competitions = std::make_shared<std::vector<Competition>>();
            bool complete = true;
            std::cout << "Fetching Sports Data: ";

            // Loop through Sports
            for (int i=0; i<int(sports.size()); i++) {
               const auto league_url = "https://site.api.espn.com/apis/site/v2/sports/" + sports[i] + "/" + leagues[i];
               std::ostringstream url;

               url << league_url << "/scoreboard";
               if (leagues[i] == "college-football") {
                   // Read the season and week together. The season year can
                   // differ from the calendar year during January bowl games.
                   FetchData current_season(url.str());
                   const auto metadata = json::parse(current_season.fetch(), nullptr, false);
                   if (metadata.is_object() && metadata.contains("season") && metadata["season"].is_object()
                       && metadata.contains("week") && metadata["week"].is_object()) {
                       const auto& season = metadata["season"];
                       const auto& week = metadata["week"];
                       if (season.contains("type") && season["type"] == 2
                           && season.contains("year") && season["year"].is_number_integer()
                           && week.contains("number") && week["number"].is_number_integer()
                           && season["year"] > 0 && season["year"] <= 9999
                           && week["number"] > 0 && week["number"] <= 100) {
                           url << "?year=" << season["year"].get<int>()
                               << "&week=" << week["number"].get<int>()
                               << "&seasontype=2&groups=80&limit=500";
                       }
                   }
                   // Postseason or unavailable metadata uses the current feed
                   // without forcing a regular-season year or week.
               } else if (!school_team.empty() || sports[i] == "volleyball") {
                   url << (leagues[i] == "mens-college-basketball" ? "?groups=50&limit=500" : "?limit=500");
               }

	       std::cout << url.str() << std::endl;
               FetchData fetcher(url.str());
               std::string data = fetcher.fetch();

               printf("Fetched data for %s %s\n", sports[i].c_str(), leagues[i].c_str());
	       std::cout << "URL: " << url.str() << std::endl;
   
               const auto previous_size = next_competitions->size();
               const bool parsed = !data.empty() &&
                   parser.parseESPNScoreboard(data, *next_competitions, sports[i], leagues[i], conferences, &err, school_team);
               if (!parsed) {
                   complete = false;
                   std::cerr << "Scoreboard unavailable for " << leagues[i] << ": "
                             << (data.empty() ? "No data received" : err) << '\n';
               }
               if (!parsed) continue;
               try {
                   auto load_teams = [&]() -> const LeagueTeams& {
                       const auto found = league_teams.find(league_url);
                       if (found != league_teams.end()) return found->second;
                       return league_teams.emplace(league_url, fetchLeagueTeams(league_url)).first->second;
                   };
                   if (!school_team.empty() && next_competitions->size() == previous_size) {
                       const auto& teams = load_teams();
                       const auto id = teams.id_by_abbr.find(school_team);
                       if (id == teams.id_by_abbr.end()) continue;
                       FetchData schedule_fetcher(league_url + "/teams/" + id->second + "/schedule");
                       std::vector<Competition> schedule;
                       if (parser.parseESPNScoreboard(schedule_fetcher.fetch(), schedule, sports[i], leagues[i], {}, &err, school_team))
                           appendSchoolScheduleGame(schedule, *next_competitions);
                       else
                           std::cerr << "Schedule unavailable for " << leagues[i] << ": " << err << '\n';
                   }
                   for (size_t j = previous_size; j < next_competitions->size(); ++j) {
                       auto& game = (*next_competitions)[j];
                       if (game.sports_logo_comp) continue;
                       for (auto* team : {&game.HomeTeam, &game.AwayTeam}) {
                           if (!team->color.empty() && !team->alt_color.empty()) continue;
                           const auto& teams = load_teams().team_by_id;
                           const auto metadata = teams.find(team->team_id);
                           if (metadata != teams.end()) ESPNParser::fillTeamColors(*team, metadata->second);
                       }
                   }
               } catch (const std::exception& error) {
                   std::cerr << "Team data lookup failed for " << leagues[i] << ": " << error.what() << '\n';
               }
               if (leagues[i] == "mens-college-basketball") {
                   std::vector<Team*> missing_records;
                   for (size_t j = previous_size; j < next_competitions->size(); ++j) {
                       auto& game = (*next_competitions)[j];
                       if (game.sports_logo_comp) continue;
                       for (auto* team : {&game.HomeTeam, &game.AwayTeam})
                           if (team->record.empty() && !team->team_id.empty()) missing_records.push_back(team);
                   }
                   const auto now = std::chrono::steady_clock::now();
                   if (!missing_records.empty() && now >= next_standings_refresh) {
                       next_standings_refresh = now + std::chrono::minutes(1);
                       try {
                           FetchData standings("https://site.api.espn.com/apis/v2/sports/basketball/mens-college-basketball/standings");
                           auto records = ESPNParser::parseOverallStandings(json::parse(standings.fetch()));
                           if (!records.empty()) {
                               basketball_records = std::move(records);
                               next_standings_refresh = now + std::chrono::minutes(15);
                           }
                       } catch (const std::exception& error) {
                           std::cerr << "Basketball standings unavailable: " << error.what() << '\n';
                       }
                   }
                   for (auto* team : missing_records) {
                       const auto record = basketball_records.find(team->team_id);
                       if (record != basketball_records.end()) team->record = record->second;
                   }
               }
            }
            if (complete && !celebration_teams.empty()) {
                for (const auto& game : *next_competitions) {
                    if (game.sports_logo_comp || game.sport != "football" || game.event_id.empty()
                        || game.state == "pre" ||
                        (!celebration_teams.count(game.league + ":" + game.HomeTeam.abbr) &&
                         !celebration_teams.count(game.league + ":" + game.AwayTeam.abbr))) continue;
                    try {
                        FetchData summary("https://site.api.espn.com/apis/site/v2/sports/football/" +
                            game.league + "/summary?event=" + game.event_id);
                        scoring.ingest(game, json::parse(summary.fetch()), celebration_teams);
                    } catch (const std::exception& error) {
                        std::cerr << "Scoring update unavailable: " << error.what() << std::endl;
                    }
                }
                std::lock_guard<std::mutex> lock(shared_data.mutex);
                while (!scoring.pending.empty()) {
                    shared_data.celebrations.push_back(std::move(scoring.pending.front()));
                    scoring.pending.pop_front();
                }
            }
            const int poll_seconds = sportsPollSeconds(*next_competitions, std::time(nullptr), complete);
            if (complete) {
                std::lock_guard<std::mutex> lock(shared_data.mutex);
                shared_data.competitions = std::move(next_competitions);
            }

            std::cout << "Next sports update in " << poll_seconds << " seconds" << std::endl;
            for (int second = 0; second < poll_seconds && running; ++second)
                std::this_thread::sleep_for(std::chrono::seconds(1));
        } else {
            return;
        }

        printf("Finished fetching data!\n");
    }

    return;
}

void display_loop(std::atomic<bool>& running,
                  SportsDisplay& display,
                  WeatherDisplay& weather_display,
                  CountdownDisplay& countdown_display,
                  DisplayData& shared_data,
                  int& weather_index,
                  std::vector<Team>& rankings,
                  std::vector<std::string>& cities,
                  std::string active_display,
                  double scroll_speed, int celebration_seconds, bool live_only, const std::string& school_team) {
    printf("Updating Display!\n");

#ifdef MAC_STUB_MATRIX
    RGBMatrix::Options options;
    options.rows = 32;
    options.cols = 64;
    options.chain_length = 5;
    options.parallel = 1;
//    options.hardware_mapping = hardware_mapping.c_str();
    options.pwm_bits = 11; //8;
    options.pwm_lsb_nanoseconds = 200; //180; //130;  // ✅ Fine for Pi 4 or Zero 2 W
    options.brightness = 90; //75; //50;  // ✅ Fine for Pi 4 or Zero 2 W
    
    RuntimeOptions runtime_opt;
    runtime_opt.gpio_slowdown = 5;

    RGBMatrix* matrix = CreateMatrixFromOptions(options, runtime_opt);
    FrameCanvas* canvas = matrix->CreateFrameCanvas();

    // Attach Matrix and Canvas
    display.attach(matrix, canvas);
    weather_display.attach(matrix, canvas);
#endif

    auto next_frame = std::chrono::steady_clock::now();
    auto next_weather_frame = next_frame;
    auto next_media_read = next_frame;
    auto title_started = next_frame;
    std::string media_title = "Connecting to Apple TV", media_detail, media_state, media_app;
    int media_volume = -1;
    Competition matchup;
    ESPNParser media_parser;
    json previous_game;
    NowPlayingCelebrations media_celebrations;
    bool matchup_changed = false;
    int displayed_volume = -1;
    bool is_game = false;
    SportsDisplay::Music music;
    bool is_music = false;
    auto volume_until = next_frame;
    auto position_at = next_frame;
    double media_progress = -1;
    int media_remaining = -1;
    auto remaining_at = title_started;
    ScrollClock scroll_clock(scroll_speed, next_frame);
    std::shared_ptr<const std::vector<Competition>> previous_competitions;
    std::shared_ptr<const std::vector<Weather>> previous_weather;
    std::vector<Competition> competitions;
    std::vector<Weather> weather_data;
    std::deque<ScoringCelebration> celebrations;
    auto celebration_end = next_frame;
    bool celebrating = false;
    while (running) {
#ifdef MAC_STUB_MATRIX
	display.setCanvas(canvas);

#endif

        std::shared_ptr<const std::vector<Competition>> scores;
        std::shared_ptr<const std::vector<Weather>> forecast;
        {
            std::lock_guard<std::mutex> lock(shared_data.mutex);
            scores = shared_data.competitions;
            forecast = shared_data.weather;
            while (!shared_data.celebrations.empty()) {
                celebrations.push_back(std::move(shared_data.celebrations.front()));
                shared_data.celebrations.pop_front();
            }
        }
        if (scores != previous_competitions) {
            auto next = scores ? (live_only ? liveCompetitions(*scores) : *scores) : std::vector<Competition>{};
            bool reset_layout = !previous_competitions || competitions.size() != next.size();
            if (!reset_layout) {
                for (size_t i = 0; i < next.size(); ++i)
                    if (next[i].event_id != competitions[i].event_id || next[i].league != competitions[i].league)
                        reset_layout = true;
            }
            competitions = std::move(next);
            previous_competitions = scores;
            display.invalidateCards(reset_layout);
        }
        const bool weather_changed = forecast != previous_weather;
        if (weather_changed) {
            weather_data = forecast ? *forecast : std::vector<Weather>{};
            previous_weather = forecast;
        }
        const int scroll_pixels = scroll_clock.advance();
        if (active_display == "weather") {
            if (!weather_data.empty() &&
                (weather_changed || std::chrono::steady_clock::now() >= next_weather_frame)) {
                if (weather_index >= static_cast<int>(weather_data.size())) weather_index = 0;
                const auto& location = weather_data[weather_index];
                const std::string label = location.city + (location.state.empty() ? "" : ", " + location.state);
                weather_index = weather_display.draw(label, weather_data, weather_index, "../images/");
                next_weather_frame = std::chrono::steady_clock::now() + std::chrono::seconds(5);
            } else if (weather_data.empty()) {
                weather_display.draw_weather_text("Fetching Weather Data!");
            }
        } else if (active_display == "countdown") {
            countdown_display.render(month, day, hour, minute, event_name, countdown_at);
//            std::this_thread::sleep_for(std::chrono::seconds(1));  // Update every second
        } else if (active_display == "apple-tv") {
            const auto now = std::chrono::steady_clock::now();
            if (now >= next_media_read) {
                next_media_read = now + std::chrono::milliseconds(100);
                std::ifstream file(apple_tv_status_path);
                const auto status = json::parse(file, nullptr, false);
                if (!file.is_open()) {
                    is_game = false;
                    is_music = false;
                    media_title = "Apple TV status unreadable";
                    media_detail.clear();
                    media_state.clear();
                    media_volume = -1;
                    media_progress = -1;
                } else if (status.is_object()) {
                    const auto title = status.value("title", std::string{});
                    const bool was_game = is_game;
                    const auto game = status.find("game");
                    is_game = game != status.end() && game->is_object();
                    if (is_game && (!was_game || *game != previous_game)) {
                        previous_game = *game;
                        matchup_changed = true;
                        auto read = [&](const char* key) { return game->value(key, std::string{}); };
                        matchup.event_id = read("event_id");
                        matchup.league = read("league");
                        matchup.sport = read("label");
                        matchup.shortDetail = read("clock");
                        matchup.state = read("state");
                        matchup.down_dist = read("extra");
                        matchup.possession_id = read("possession");
                        auto team = [&](Team& out, const std::string& prefix) {
                            out.abbr = read((prefix + "_abbr").c_str());
                            out.score = read((prefix + "_score").c_str());
                            out.team_id = read((prefix + "_id").c_str());
                            out.color = read((prefix + "_color").c_str());
                            out.alt_color.clear();
                        };
                        team(matchup.AwayTeam, "away");
                        team(matchup.HomeTeam, "home");
                        if (game->contains("football") && (matchup.league == "nfl" || matchup.league == "college-football")) {
                            const json board = {{"events", json::array({game->at("football")})}};
                            std::vector<Competition> parsed;
                            if (media_parser.parseESPNScoreboard(board.dump(), parsed, "football",
                                    matchup.league, {}, nullptr) && parsed.size() == 2)
                                matchup = parsed.back();
                        }
                        media_celebrations.update(matchup, game->value("drive", json{{"plays", json::array()}}));
                    }
                    const auto track = status.find("music");
                    const bool was_music = is_music;
                    is_music = track != status.end() && track->is_object();
                    if (is_music) {
                        const auto artist = track->value("artist", std::string{});
                        const auto album = track->value("album", std::string{});
                        const int position = track->value("position", -1);
                        const bool changed = !was_music || title != media_title ||
                            artist != music.artist || album != music.album;
                        if (changed) title_started = now;
                        if (changed || position != music.position || media_state != status.value("state", std::string{}))
                            position_at = now;
                        music = {artist, album, track->value("cover", std::string{}),
                                 position, track->value("duration", -1)};
                    } else if (title != media_title || was_music) title_started = now;
                    const int remaining = status.value("remaining", -1);
                    if (remaining != media_remaining || title != media_title ||
                        media_state != status.value("state", std::string{}))
                        remaining_at = now;
                    media_remaining = remaining;
                    media_title = title;
                    media_app = status.value("app", std::string{});
                    media_detail = status.value("detail", std::string{});
                    media_state = status.value("state", std::string{});
                    const auto volume = status.find("volume");
                    const int old_volume = media_volume;
                    media_volume = volume != status.end() && volume->is_number_integer() ? volume->get<int>() : -1;
                    if (((is_music && was_music) || (is_game && was_game)) && old_volume >= 0 && media_volume != old_volume)
                        volume_until = now + std::chrono::seconds(3);
                    const auto progress = status.find("progress");
                    media_progress = progress != status.end() && progress->is_number() ? progress->get<double>() : -1;
                }
            }
            if (!is_game && !previous_game.is_null()) {
                previous_game = nullptr;
                media_celebrations.reset();
            }
            const auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(now - title_started).count();
            if (is_game) {
                const int volume = now < volume_until ? media_volume : -1;
                long long animation_ms = 0;
                const auto* event = volume < 0 ? media_celebrations.current(now, animation_ms) : nullptr;
                if (event) {
                    display.drawCelebration(*event, "../images/", animation_ms, NowPlayingCelebrations::duration_ms);
                    matchup_changed = true;
                    displayed_volume = -1;
                } else if (matchup_changed || volume != displayed_volume) {
                    display.drawMatchup(matchup, "../images/", volume,
                        previous_game.value("away_timeouts", -1), previous_game.value("home_timeouts", -1));
                    matchup_changed = false;
                    displayed_volume = volume;
                }
            } else if (is_music) {
                auto current = music;
                if (media_state == "PLAYING" && music.position >= 0)
                    current.position += std::min<long long>(3, std::chrono::duration_cast<std::chrono::seconds>(now - position_at).count());
                display.drawMusic(current, media_title, media_state, now < volume_until ? media_volume : -1, elapsed);
            } else {
                int left = media_remaining;
                if (left >= 0 && media_state == "PLAYING") {
                    const auto seconds = std::chrono::duration_cast<std::chrono::seconds>(now - remaining_at).count();
                    left = std::max(0, left - static_cast<int>(std::min<long long>(3, seconds)));
                }
                display.drawNowPlaying(media_title, media_detail, media_state, media_volume, media_progress, elapsed, media_app, left);
            }
        } else if (active_display == "rankings") {
            display.render_rankings(rankings, "../images/", scroll_pixels);
//            std::this_thread::sleep_for(std::chrono::milliseconds(50));  // Fast update
        } else if (active_display == "sports_news") {
            //TODO
        } else {

            const auto now = std::chrono::steady_clock::now();
            if (celebrating && now >= celebration_end) {
                celebrations.pop_front();
                celebrating = false;
            }
            if (!celebrating && !celebrations.empty()) {
                celebration_end = now + std::chrono::seconds(celebration_seconds);
                celebrating = true;
            }
            if (!celebrations.empty()) display.drawCelebration(celebrations.front(), "../images/",
                std::chrono::duration_cast<std::chrono::milliseconds>(now - celebration_end +
                    std::chrono::seconds(celebration_seconds)).count(), celebration_seconds * 1000LL);
            else if (!competitions.empty()) display.draw(competitions, "../images/", scroll_pixels);
            else if (live_only) display.drawMessage(scores ? "No live games" : "Fetching scores...");
            else if (!school_team.empty()) display.drawMessage(scores ? "No games for " + school_team : "Fetching scores...");
            else if (active_display == "sports") display.drawMessage(scores ? "No games" : "Fetching scores...");
        }

        // Rendering and VSync waiting count toward the 25 ms frame budget.
        next_frame += std::chrono::milliseconds(25);
        const auto now = std::chrono::steady_clock::now();
        if (next_frame < now) next_frame = now;
        std::this_thread::sleep_until(next_frame);

    }

    return;
}

int main(int argc, char* argv[]) {
    std::unordered_map<std::string, std::pair<std::string, std::string>> sport_args = {
       {"--nba", {"basketball", "nba"}},
       {"--ncaab", {"basketball", "mens-college-basketball"}},
       {"--ncaabs", {"baseball", "college-baseball"}},
       {"--mlb", {"baseball", "mlb"}},
       {"--ncaaf", {"football", "college-football"}},
       {"--nfl", {"football", "nfl"}},
       {"--ncaavb", {"volleyball", "womens-college-volleyball"}},
       {"--ncaamvb", {"volleyball", "mens-college-volleyball"}},
    };
    std::vector<std::string> cities;
    std::string default_city;
    std::string school_team;
    std::vector<std::string> conferences;

    std::string active_display = "";
    std::vector<std::string> sports;
    std::vector<std::string> leagues;
    std::string countdown_sport = "";
    std::string countdown_league = "";
    std::string countdown_team = "";
    CountdownMatchup countdown_matchup;

    std::set<std::string> celebration_teams;
    int celebration_seconds = 30;
    std::string celebration_preview;
    std::string celebration_preview_kind = "touchdown";
    bool live_only = false;
    bool scrolling = false;
    double scroll_speed = 20.0;

    // Parse Input Arguments
    for (int i=1; i<argc; i++) {
       std::string arg = argv[i];

       std::cout << arg << std::endl;

       if (arg == "--celebration-team" || arg == "--celebration-seconds" || arg == "--celebration-preview" || arg == "--celebration-preview-kind") {
           if (i + 1 >= argc) { std::cerr << arg << " requires a value\n"; return 1; }
           const std::string value = argv[++i];
           if (arg == "--celebration-team") celebration_teams.insert(value);
           else if (arg == "--celebration-preview") celebration_preview = value;
           else if (arg == "--celebration-preview-kind") celebration_preview_kind = value;
           else {
               try {
                   size_t used = 0;
                   celebration_seconds = std::stoi(value, &used);
                   if (used != value.size() || celebration_seconds < 1 || celebration_seconds > 300)
                       throw std::invalid_argument("duration");
               } catch (...) { std::cerr << "Celebration duration must be 1–300 seconds\n"; return 1; }
           }
       } else if (arg == "--weather_display") {
           active_display = "weather";
       } else if (arg == "--apple-tv") {
           if (i + 1 >= argc) {
               std::cerr << "--apple-tv requires a playback status file\n";
               return 1;
           }
           apple_tv_status_path = argv[++i];
           active_display = "apple-tv";
       } else if (arg == "--countdown_display") {
           active_display = "countdown";
       } else if (arg == "--countdown_sport") {
           countdown_sport = argv[++i];
       } else if (arg == "--countdown_league") {
           countdown_league = argv[++i];
       } else if (arg == "--countdown_team") {
           countdown_team = argv[++i];
       } else if (arg == "--countdown-matchup") {
           try {
               if (i + 1 >= argc) throw std::invalid_argument("missing matchup");
               const auto details = json::parse(argv[++i]);
               countdown_matchup.away = details.at("away").get<std::string>();
               countdown_matchup.home = details.at("home").get<std::string>();
               countdown_matchup.neutral = details.value("neutral", false);
               countdown_matchup.kickoff = details.value("kickoff", "");
               countdown_matchup.odds = details.value("odds", "");
               countdown_matchup.away_rank = details.value("away_rank", 0);
               countdown_matchup.home_rank = details.value("home_rank", 0);
               countdown_matchup.away_record = details.value("away_record", "");
               countdown_matchup.home_record = details.value("home_record", "");
               auto read_color = [&](const char* key) {
                   const auto value = details.value(key, "");
                   return value.size() == 6 && value.find_first_not_of("0123456789ABCDEFabcdef") == std::string::npos
                       ? value : std::string{};
               };
               countdown_matchup.away_color = read_color("away_color");
               countdown_matchup.away_alt_color = read_color("away_alt_color");
               countdown_matchup.home_color = read_color("home_color");
               countdown_matchup.home_alt_color = read_color("home_alt_color");
               for (const auto& abbr : {countdown_matchup.away, countdown_matchup.home}) {
                   if (abbr.empty() || abbr.size() > 12 || abbr.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") != std::string::npos)
                       throw std::invalid_argument("invalid team abbreviation");
               }
           } catch (const std::exception&) {
               std::cerr << "--countdown-matchup requires valid matchup details\n";
               return 1;
           }
       } else if (arg == "--countdown-at") {
           try {
               if (i + 1 >= argc) throw std::invalid_argument("missing timestamp");
               const std::string value = argv[++i];
               size_t parsed = 0;
               const auto timestamp = std::stoll(value, &parsed);
               if (parsed != value.size() || timestamp <= 0 || timestamp > 253402300799LL ||
                   timestamp > std::numeric_limits<std::time_t>::max())
                   throw std::invalid_argument("invalid timestamp");
               countdown_at = static_cast<std::time_t>(timestamp);
           } catch (const std::exception&) {
               std::cerr << "--countdown-at requires a Unix timestamp in seconds\n";
               return 1;
           }
       } else if (arg == "--month") {
           month = std::stoi(argv[++i]);
       } else if (arg == "--day") {
           day = std::stoi(argv[++i]);
       } else if (arg == "--hour") {
           hour = std::stoi(argv[++i]);
       } else if (arg == "--minute") {
           minute = std::stoi(argv[++i]);
       } else if (arg == "--event") {
           event_name = argv[++i];
       } else if (arg == "--default-city") {
           if (i + 1 >= argc || std::string(argv[i + 1]).rfind("--", 0) == 0) {
               std::cerr << "--default-city requires a city name\n";
               return 1;
           }
           default_city = argv[++i];
       } else if (arg == "--city") {
           cities.push_back(argv[++i]);
       } else if (arg == "--school-team") {
           if (i + 1 < argc) school_team = argv[++i];
           if (school_team.empty() || school_team.size() > 12 ||
               school_team.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789") != std::string::npos) {
               std::cerr << "--school-team requires a school abbreviation, such as NEB\n";
               return 1;
           }
           for (char& ch : school_team)
               if (ch >= 'a' && ch <= 'z') ch = ch - 'a' + 'A';
           active_display = "sports";
       } else if (arg == "--conference") {
           conferences.push_back(argv[++i]);
       } else if (arg == "--college-football-rankings") {
           sports.push_back("football");
           leagues.push_back("college-football");
           active_display = "rankings";
       } else if (arg == "--mens-college-basketball-rankings") {
           sports.push_back("basketball");
           leagues.push_back("mens-college-basketball");
           active_display = "rankings";
       } else if (sport_args.find(arg) != sport_args.end()) {
           std::string flag(arg);
           sports.push_back(sport_args[flag].first);
           leagues.push_back(sport_args[flag].second);
           active_display = "sports";
       } else if (arg == "--scroll-speed") {
           if (i + 1 >= argc) {
               std::cerr << "--scroll-speed requires a number in pixels/second\n";
               return 1;
           }
           try {
               const std::string value = argv[++i];
               size_t consumed = 0;
               scroll_speed = std::stod(value, &consumed);
               if (consumed != value.size()) throw std::invalid_argument("trailing characters");
               ScrollClock validate(scroll_speed);
           } catch (const std::exception&) {
               std::cerr << "--scroll-speed must be greater than 0 and at most 1000 pixels/second\n";
               return 1;
           }
       } else if (arg == "--live-only") {
          live_only = true;
       } else if (arg == "--scrolling") {
          scrolling = true;
       }
    }

    if (active_display == "sports" && !school_team.empty()) {
        sports = {"football", "basketball", "baseball", "volleyball", "volleyball"};
        leagues = {"college-football", "mens-college-basketball", "college-baseball",
                   "womens-college-volleyball", "mens-college-volleyball"};
    } else {
        school_team.clear();
    }

    for (int i=0; i<int(cities.size()); i++) {
       std::cout << cities[i] << std::endl;
    }

    ESPNParser parser;   // ESPN Parser Class
    WeatherParser weather_parser;   // Parser Class
#ifdef MAC_STUB_MATRIX
    SportsDisplay display(32, 64, 4, "adafruit-hat", active_display == "sports" || active_display == "rankings" || active_display == "apple-tv", scrolling);
#else
    SportsDisplay display(32, 64, 5, "adafruit-hat", active_display == "sports" || active_display == "rankings" || active_display == "apple-tv", scrolling);
#endif
    WeatherDisplay weather_display(32, 64, 5, "adafruit-hat", active_display == "weather");
    CountdownDisplay countdown_display(32, 64, 5, "adafruit-hat", active_display == "countdown");
    countdown_display.set_sport(countdown_sport, countdown_league, countdown_team);
    countdown_display.set_matchup(std::move(countdown_matchup));
    DisplayData shared_data;
    int weather_index = 0;
    std::vector<Team> rankings;


    std::atomic<bool> running(true);

    // Initialize Sport
    if (sports.size() > 0) {
       display.set_sport(std::ref(sports[0]), std::ref(leagues[0]));
    }

    // Fetch Rankings
    if (active_display == "rankings") {
        std::ostringstream url;
        url << "https://site.api.espn.com/apis/site/v2/sports/" << sports[0] << "/" << leagues[0] << "/rankings";
        FetchData fetcher(url.str());
        std::string data = fetcher.fetch();
        for (int i=0; i<int(sports.size()); i++) {
            parser.parseESPNRankings(data, std::ref(rankings), sports[i], leagues[i], std::ref(conferences));
        }
    }

//    // Fetch ESPN RSS Feed
//    std::ostringstream url;
//    url << "https://www.espn.com/espn/rss/ncf/news";
//    FetchData fetcher(url.str());
//    std::string data = fetcher.fetch();
//    parser.parseRSSFeed(data);

    // Display Loop Thread
    std::thread displayThread(display_loop,
                              std::ref(running),
                              std::ref(display),
                              std::ref(weather_display),
                              std::ref(countdown_display),
                              std::ref(shared_data),
                              std::ref(weather_index),
                              std::ref(rankings),
                              std::ref(cities),
                              active_display,
                              scroll_speed, celebration_seconds, live_only, std::cref(school_team));

    // Data Loop Thread
    std::thread fetchThread(fetch_loop,
                            std::ref(running),
                            std::ref(parser),
                            std::ref(weather_parser),
                            std::ref(shared_data),
                            std::ref(sports), 
                            std::ref(conferences), 
                            std::ref(leagues),
                            std::ref(cities),
                            active_display,
                            default_city, school_team, celebration_teams, celebration_preview, celebration_preview_kind);

#ifdef MAC_STUB_MATRIX
    std::cout << "Close emulator window or press Esc to stop..." << std::endl;

    while (running) {
        rgb_matrix::EmulatorMainThreadTick();
    
        if (rgb_matrix::EmulatorQuitRequested()) {
            running = false;
            break;
        }
    
        SDL_Delay(16);
    }

    if (displayThread.joinable()) {
        displayThread.join();
    }

    if (fetchThread.joinable()) {
        fetchThread.detach();
    }
    
    // Shutdown SDL last
    rgb_matrix::EmulatorShutdown();

#else
    scoreboard::wait_for_shutdown();
    running = false;
    displayThread.join();
    fetchThread.join();
#endif

    std::cout << "All threads stopped." << std::endl;

    return 0;
}
