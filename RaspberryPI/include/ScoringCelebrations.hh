#pragma once
#include "Competition.hh"
#include "nlohmann/json.hpp"
#include <map>
#include <set>
#include <deque>
#include <algorithm>
#include <cctype>

struct ScoringCelebration {
    Team team;
    std::string league, label, score;
    std::string score_detail;
};

inline constexpr char interception_label[] = "INTERCEPTION!";
inline constexpr char fumble_recovery_label[] = "FUMBLE RECOVERY!";
inline constexpr char turnover_on_downs_label[] = "TURNOVER ON DOWNS!";

inline std::string celebrationScoreDetail(const std::string& scoring_team, int points) {
    return points > 0 ? scoring_team + " +" + std::to_string(points) : "NO CHANGE";
}

inline ScoringCelebration previewCelebration(const std::string& league,
                                            const std::string& abbreviation,
                                            const nlohmann::json& metadata,
                                            const std::string& kind = "touchdown") {
    const auto& source = metadata.at("team");
    auto readColor = [&](const char* key) {
        const auto value = source.at(key).get<std::string>();
        if (value.size() != 6 || !std::all_of(value.begin(), value.end(),
            [](unsigned char c) { return std::isxdigit(c); }))
            throw std::invalid_argument("Invalid preview team color");
        return value;
    };
    Team team;
    team.abbr = abbreviation;
    team.color = readColor("color");
    team.alt_color = readColor("alternateColor");
    static const std::map<std::string, std::string> labels = {
        {"touchdown", "TOUCHDOWN!"}, {"field-goal-good", "FIELD GOAL GOOD"},
        {"pat-good", "EXTRA POINT GOOD"},
        {"field-goal-missed", "FIELD GOAL MISSED"},
        {"field-goal-blocked", "FIELD GOAL BLOCKED"}, {"pat-missed", "PAT MISSED"},
        {"pat-blocked", "PAT BLOCKED"}, {"interception", interception_label},
        {"fumble-recovery", fumble_recovery_label}, {"turnover-on-downs", turnover_on_downs_label}};
    const int points = kind == "touchdown" ? 6 : kind == "field-goal-good" ? 3 : kind == "pat-good" ? 1 : 0;
    return {team, league, labels.at(kind), abbreviation + " 23 - OPP 20",
            celebrationScoreDetail(abbreviation, points)};
}

class ScoringCelebrations {
    std::map<std::string, std::set<std::string>> seen;
    std::map<std::string, std::set<std::string>> seen_drive_plays;
    void ingestDrivePlays(const Competition& game, const nlohmann::json& summary,
                        const std::set<std::string>& selected) {
        if (!summary.contains("drives") || !summary["drives"].is_object()) return;
        const auto& drives = summary["drives"];
        const bool has_previous = drives.contains("previous") && drives["previous"].is_array();
        const bool has_current = drives.contains("current") && drives["current"].is_object() &&
            drives["current"].contains("plays") && drives["current"]["plays"].is_array();
        if (!has_previous && !has_current) return;
        const auto key = game.league + ":" + game.event_id;
        const bool baseline = !seen_drive_plays.count(key);
        auto& ids = seen_drive_plays[key];
        const auto team_id = [](const nlohmann::json& source) -> std::string {
            if (!source.is_object() || !source.contains("team") || !source["team"].is_object()) return {};
            const auto& team = source["team"];
            return team.contains("id") && team["id"].is_string() ? team["id"].get<std::string>() : std::string{};
        };
        auto readDrive = [&](const nlohmann::json& drive) {
            if (!drive.is_object() || !drive.contains("plays") || !drive["plays"].is_array()) return;
            for (const auto& play : drive["plays"]) {
                if (!play.is_object() || !play.contains("id") || !play["id"].is_string()) continue;
                std::string text = play.value("text", std::string{});
                const auto type = play.value("type", nlohmann::json::object());
                std::string description = type.is_object() ? type.value("text", std::string{}) : std::string{};
                std::transform(description.begin(), description.end(), description.begin(),
                    [](unsigned char c) { return std::tolower(c); });
                // A touchdown description can mention its PAT too. The kick's
                // own play is the authoritative source for a failed attempt.
                if (description.find("touchdown") != std::string::npos &&
                    description.find("field goal") == std::string::npos &&
                    description.find("extra point") == std::string::npos) continue;
                text += " " + description;
                std::transform(text.begin(), text.end(), text.begin(),
                    [](unsigned char c) { return std::tolower(c); });
                const bool field_goal = text.find("field goal") != std::string::npos;
                const bool pat = text.find("extra point") != std::string::npos ||
                                 text.find("pat ") != std::string::npos;
                const bool blocked = text.find("blocked") != std::string::npos;
                const bool missed = text.find("missed") != std::string::npos ||
                                    text.find("no good") != std::string::npos ||
                                    text.find("failed") != std::string::npos;
                if (text.find("no play") != std::string::npos ||
                    text.find("nullified") != std::string::npos) continue;
                const auto start = play.value("start", nlohmann::json::object());
                const auto offense = team_id(start);
                const auto receiving = team_id(play.value("end", nlohmann::json::object()));
                std::string credited_id;
                std::string label;
                const bool possession_changed =
                    (!offense.empty() && !receiving.empty() && game.HomeTeam.team_id != game.AwayTeam.team_id) &&
                    ((offense == game.HomeTeam.team_id && receiving == game.AwayTeam.team_id) ||
                     (offense == game.AwayTeam.team_id && receiving == game.HomeTeam.team_id));
                // A return touchdown already has its own scoring celebration.
                if (possession_changed && play.value("scoringPlay", nlohmann::json(false)) != true &&
                    text.find("touchdown") == std::string::npos && text.find("overturned") == std::string::npos) {
                    if (description.find("interception") != std::string::npos)
                        label = interception_label;
                    else if (description.find("fumble recovery") != std::string::npos ||
                             (text.find("fumble") != std::string::npos && text.find("recovered by") != std::string::npos))
                        label = fumble_recovery_label;
                    else if (drive.value("result", std::string{}) == "DOWNS" &&
                             start.is_object() && start.value("down", nlohmann::json{}) == 4)
                        label = turnover_on_downs_label;
                    if (!label.empty()) credited_id = receiving;
                }
                if (label.empty() && (field_goal || pat) && (blocked || missed)) {
                    credited_id = offense;
                    if (credited_id.empty()) credited_id = team_id(drive);
                    if (credited_id.empty()) credited_id = team_id(play);
                    label = std::string(field_goal ? "FIELD GOAL " : "PAT ") +
                            (blocked ? "BLOCKED" : "MISSED");
                }
                if (credited_id.empty()) continue;
                const Team* credited_team = credited_id == game.HomeTeam.team_id ? &game.HomeTeam :
                                            credited_id == game.AwayTeam.team_id ? &game.AwayTeam : nullptr;
                if (!ids.insert(play["id"].get<std::string>()).second || baseline || !credited_team ||
                    !selected.count(game.league + ":" + credited_team->abbr)) continue;
                int home = 0, away = 0;
                try { home = std::stoi(game.HomeTeam.score); away = std::stoi(game.AwayTeam.score); }
                catch (const std::exception&) { continue; }
                if (play.contains("homeScore") && play["homeScore"].is_number_integer()) home = play["homeScore"].get<int>();
                if (play.contains("awayScore") && play["awayScore"].is_number_integer()) away = play["awayScore"].get<int>();
                pending.push_back({*credited_team, game.league, label,
                    game.AwayTeam.abbr + " " + std::to_string(away) + " - " +
                    game.HomeTeam.abbr + " " + std::to_string(home),
                    celebrationScoreDetail(credited_team->abbr, 0)});
            }
        };
        if (has_previous) for (const auto& drive : drives["previous"]) readDrive(drive);
        if (drives.contains("current")) readDrive(drives["current"]);
    }
public:
    std::deque<ScoringCelebration> pending;
    // Failed responses leave the baseline untouched. Track touchdown and try
    // separately: ESPN can revise a touchdown row after the conversion.
    void ingest(const Competition& game, const nlohmann::json& summary,
                const std::set<std::string>& selected) {
        if (!summary.is_object()) return;
        if (!summary.contains("scoringPlays") || !summary["scoringPlays"].is_array()) {
            ingestDrivePlays(game, summary, selected);
            return;
        }
        const auto key = game.league + ":" + game.event_id;
        const bool baseline = seen.count(key) == 0;
        auto& ids = seen[key];
        int previous_home = 0, previous_away = 0;
        for (const auto& play : summary["scoringPlays"]) {
            if (!play.is_object() || !play.contains("id") || !play["id"].is_string()
                || !play.contains("team") || !play["team"].is_object()
                || !play.contains("homeScore") || !play["homeScore"].is_number_integer()
                || !play.contains("awayScore") || !play["awayScore"].is_number_integer()) continue;
            const auto id = play["id"].get<std::string>();
            const int home = play["homeScore"].get<int>(), away = play["awayScore"].get<int>();
            const auto team_id = play["team"].value("id", std::string{});
            const Team* team = team_id == game.HomeTeam.team_id ? &game.HomeTeam :
                               team_id == game.AwayTeam.team_id ? &game.AwayTeam : nullptr;
            const int increase = team == &game.HomeTeam ? home - previous_home : away - previous_away;
            previous_home = home; previous_away = away;
            const auto type = play.value("scoringType", nlohmann::json::object());
            const auto kind = type.is_object() ? type.value("name", std::string{}) : std::string{};
            auto emit = [&](const std::string& component, const std::string& label, int points) {
                if (ids.insert(id + component).second && !baseline && team &&
                    selected.count(game.league + ":" + team->abbr)) {
                    // ESPN combines the conversion with the touchdown. Show
                    // the six-point intermediate score before the queued try.
                    const int conversion = kind == "touchdown" && points == 6 &&
                        (increase == 7 || increase == 8) ? increase - 6 : 0;
                    const int event_home = home - (team == &game.HomeTeam ? conversion : 0);
                    const int event_away = away - (team == &game.AwayTeam ? conversion : 0);
                    pending.push_back({*team, game.league, label,
                        game.AwayTeam.abbr + " " + std::to_string(event_away) + " - " +
                        game.HomeTeam.abbr + " " + std::to_string(event_home),
                        celebrationScoreDetail(team->abbr, points)});
                }
            };
            if (kind == "touchdown") {
                emit(":score", "TOUCHDOWN!", 6);
                if (increase == 7) emit(":try", "EXTRA POINT GOOD", 1);
                else if (increase == 8) emit(":try", "2-POINT GOOD", 2);

            } else if (kind == "field-goal") emit(":score", "FIELD GOAL GOOD", 3);
            else if (kind == "safety") emit(":score", "SAFETY!", 2);
            else if (kind == "extra-point") emit(":score", "EXTRA POINT GOOD", 1);
            else if (kind == "two-point-conversion") emit(":score", "2-POINT GOOD", 2);
        }
        ingestDrivePlays(game, summary, selected);
    }
};
