#pragma once
#include "ScoringCelebrations.hh"
#include <chrono>

// The single-event scoreboard contains cumulative scores and only the last
// play. Never replay earlier scores when joining a game or changing channels.
class NowPlayingCelebrations {
    using Clock = std::chrono::steady_clock;
    std::string key;
    int home = 0, away = 0;
    bool initialized = false;
    std::string awaiting_try;
    ScoringCelebrations tracker;
    Clock::time_point started{};
    std::set<std::pair<int, int>> seen_scores;

public:
    static constexpr int duration_ms = 30000;

    void reset() { *this = NowPlayingCelebrations{}; }

    void update(const Competition& game, const nlohmann::json& drive) {
        if ((game.league != "nfl" && game.league != "college-football") || game.event_id.empty()) {
            reset();
            return;
        }
        const auto next = game.league + ":" + game.event_id;
        if (next != key) {
            reset();
            key = next;
        }
        int h = 0, a = 0;
        if (game.state != "pre") {
            try { h = std::stoi(game.HomeTeam.score); a = std::stoi(game.AwayTeam.score); }
            catch (const std::exception&) { return; }
        }
        const int dh = h - home, da = a - away;
        home = h;
        away = a;
        const bool fresh = seen_scores.emplace(h, a).second;
        if (initialized && fresh && ((dh > 0 && da == 0) || (da > 0 && dh == 0))) {
            const auto& team = dh > 0 ? game.HomeTeam : game.AwayTeam;
            const int points = dh + da;
            const bool after_touchdown = !awaiting_try.empty() && awaiting_try == team.team_id;
            awaiting_try = points == 6 ? team.team_id : "";
            auto emit = [&](const char* label, int value, int remaining = 0) {
                tracker.pending.push_back({team, game.league, label,
                    game.AwayTeam.abbr + " " + std::to_string(a - (da ? remaining : 0)) +
                    " - " + game.HomeTeam.abbr + " " + std::to_string(h - (dh ? remaining : 0)),
                    celebrationScoreDetail(team.abbr, value)});
            };
            if (points >= 6 && points <= 8) {
                emit("TOUCHDOWN!", 6, points - 6);
                if (points == 7) emit("EXTRA POINT GOOD", 1);
                if (points == 8) emit("2-POINT GOOD", 2);
            } else if (points == 3) emit("FIELD GOAL GOOD", 3);
            else if (points == 1) emit("EXTRA POINT GOOD", 1);
            else if (points == 2) {
                const auto type = drive.value("last_type", std::string{});
                const bool conversion = type.find("two-point") != std::string::npos ||
                    type.find("two point") != std::string::npos || type.find("2pt") != std::string::npos ||
                    type.find("conversion") != std::string::npos ||
                    (after_touchdown && type.find("safety") == std::string::npos);
                emit(conversion ? "2-POINT GOOD" : "SAFETY!", 2);
            }
        }
        if (drive.value("last_type", std::string{}).find("kickoff") != std::string::npos)
            awaiting_try.clear();
        // Reuse the sports display's turnover and missed/blocked kick rules.
        const nlohmann::json summary = {{"drives", {{"current", drive}}}};
        tracker.ingest(game, summary, {game.league + ":" + game.HomeTeam.abbr,
                                      game.league + ":" + game.AwayTeam.abbr});
        initialized = true;
    }

    const ScoringCelebration* current(Clock::time_point now, long long& elapsed) {
        if (tracker.pending.empty()) return nullptr;
        if (started == Clock::time_point{}) started = now;
        elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(now - started).count();
        if (elapsed >= duration_ms) {
            tracker.pending.pop_front();
            started = {};
            if (tracker.pending.empty()) return nullptr;
            started = now;
            elapsed = 0;
        }
        return &tracker.pending.front();
    }
};
