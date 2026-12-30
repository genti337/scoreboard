#include <algorithm>
#include <cmath>
#include <filesystem>
#include "../include/SportsDisplay.hh"
#include "../include/FootballField.hh"
#include <unistd.h>
#include <iostream>

using namespace rgb_matrix;
using namespace Magick;

auto last_index_update = std::chrono::steady_clock::now();

std::string SportsDisplay::teamLogoPath(const std::string& images_dir, const std::string& league, const Team& team) {
    const std::string base = images_dir + league + "/" + team.abbr;
    if (!team.team_id.empty()) {
        const std::string override_path = base + "-" + team.team_id + ".bmp";
        auto [entry, inserted] = team_logo_overrides.try_emplace(override_path, false);
        if (inserted) {
            std::error_code error;
            entry->second = std::filesystem::is_regular_file(override_path, error);
        }
        if (entry->second) return override_path;
    }
    return base + ".bmp";
}

SportsDisplay::SportsDisplay(int rows, int cols, int chain_length, const std::string& hardware_mapping, bool active, bool scrolling) : 
    Display(rows, cols, chain_length, hardware_mapping, active) {

    // Load Fonts specific to Sports Display
    abbr_font.LoadFont("../rpi-rgb-led-matrix/fonts/6x13B.bdf");
    score_font.LoadFont("../rpi-rgb-led-matrix/fonts/7x14B.bdf");
    game_font.LoadFont("../rpi-rgb-led-matrix/fonts/5x7.bdf");

    // Initial Rank and Competition Indexing
    competition_index[0] = 0;
    competition_index[1] = 1;
    competition_index[2] = 2;
    competition_index[3] = 3;
    rank_index[0] = 0;
    rank_index[1] = 1;
    rank_index[2] = 2;
    rank_index[3] = 3;
    leading_index = 3;

    // Initialize Game Display Widths
    competition_space = 20;
    rank_space = 12;
    game_display_width["baseball"] = 128;
    game_display_width["basketball"] = 196;

    // Initialize Display Offsets
    x_init[0] = cols * chain_length;
    x_init[1] = 128;
    x_init[2] = 128;
    x_init[3] = 128;

    // Scrolling
    scroll_display = scrolling;
}

SportsDisplay::~SportsDisplay() {
}

void SportsDisplay::set_sport(const std::string& ext_sport, const std::string& ext_league) {
    sport = ext_sport;
    league = ext_league;

    return;
}

// Functiont to Update the X-Offset
void SportsDisplay::update_x_offset(const std::vector<Competition>& competitions, int index) {
    // Find the X-Offset to Use as the Starting Point
    int x_offset_index = -1;
    int x_offset = -999;
    for (int i=0; i<4; i++) {
       if (i == index) continue;

       if (x_init[i] > x_offset) {
          x_offset = x_init[i];
          x_offset_index = i;
       }
    }

    x_init[index] = x_offset + competitions[competition_index[x_offset_index]].game_display_width + competition_space;
}

// Functiont to Update the X-Offset
void SportsDisplay::update_x_offset(const std::vector<Team>& rankings, int index) {
    // Find the X-Offset to Use as the Starting Point
    int x_offset_index = -1;
    int x_offset = -999;
    for (int i=0; i<4; i++) {
       if (i == index) continue;

       if (x_init[i] > x_offset) {
          x_offset = x_init[i];
          x_offset_index = i;
       }
    }

    x_init[index] = x_offset + rankings[rank_index[x_offset_index]].game_display_width + rank_space;
}

// Format the Quator
std::string SportsDisplay::format_quarter_time(const std::string& shortDetail) {
    if (shortDetail.find("Quarter") != std::string::npos) {
        size_t dash_pos = shortDetail.find(" - ");
        std::string quarter = shortDetail.substr(0, dash_pos);      // e.g., "3rd Quarter"
        std::string time = shortDetail.substr(dash_pos + 3);        // e.g., "2:15"

        // Convert "3rd Quarter" -> "Q3"
        std::string qnum = quarter.substr(0, 1);
        return "Q" + qnum + "-" + time;
    } else if (shortDetail == "Final") {
        return "Final";
    } else {
        return shortDetail;  // fallback (e.g., "Wed, 8:00 PM")
    }
}

bool SportsDisplay::determinePossessionDirection(int yardLine,
                                                 const std::string& possessionText,
                                                 const std::string& possessionTeamAbbrev)

{

    // Extract team abbreviation from possessionText.

    // Example: "JXST 23" -> "JXST"

    std::string fieldSideTeam;

    std::istringstream iss(possessionText);

    iss >> fieldSideTeam;

    // Is the ball on the possessing team's side of the field?
    bool ownTerritory = (fieldSideTeam == possessionTeamAbbrev);

    if (ownTerritory) {
        // Possessing team's own end zone is the nearest end.
        // If they're on the 0-49 half, they're driving right.
        // If they're on the 51-100 half, they're driving left.

        return yardLine < 50;
    }

    // Ball is on opponent's side.

    // If it's on the 51-100 half, offense is driving right.

    // If it's on the 0-49 half, offense is driving left.

    return yardLine > 50;
}

void SportsDisplay::draw_baseball(Competition& competition, int x_init, const std::string& images_dir) {
    constexpr int logo_gap = 4;
    // Reset the Maximum X
    max_display_x = -999;

    // Away Team Logo
    drawImage(teamLogoPath(images_dir, competition.league, competition.AwayTeam), x_init);

    auto draw_team = [&](const Team& team, int x) {
        draw_text(abbr_font, team.abbr, x, 9, brighterHex(team.color, team.alt_color));
        if (competition.state != "in")
            draw_text(small_font, team.record, x, 30, rgb_matrix::Color(255, 255, 255));
        if (competition.state != "pre") {
            const int width = std::max(max_display_x - x, getTextWidth(font, team.score));
            center_text(font, team.score, x, x + width, 20, 255, 255, 0);
        }
    };
    draw_team(competition.AwayTeam, max_display_x + logo_gap);
 
    // Pre Game Display
    if (competition.state == "pre") {
       printf("Text Width : %i\n", getTextWidth(font, competition.date));
       int min_x = max_display_x;
       int max_x = min_x 
                 + std::max({getTextWidth(small_font, competition.date),
                             getTextWidth(small_font, competition.time),
                             getTextWidth(small_font, competition.AwayTeam.record),
                             getTextWidth(small_font, competition.HomeTeam.record)});
       center_text(small_font, competition.date, min_x, max_x, 15);
       center_text(small_font, competition.time, min_x, max_x, 22);
    // Active Game Display
    } else if (competition.state == "in") {
        int min_x = max_display_x;
        int max_x = std::max(min_x+getTextWidth(small_font, competition.shortDetail), min_x+18);

        center_text(small_font, competition.shortDetail, min_x, max_x, 30);
 
        std::ostringstream oss3("");
        oss3 << images_dir << "no_outs.bmp";
        std::ostringstream oss4("");
        oss4 << images_dir << "outs.bmp";
        
        std::ostringstream oss5("");
        oss5 << images_dir << "base_loaded.bmp";
        std::ostringstream oss6("");
        oss6 << images_dir << "base_empty.bmp";
        
        const int start_x = min_x + (std::max(getTextWidth(small_font, competition.shortDetail), 18) - 18) / 2;
        drawImage(competition.on_first ? oss5.str() : oss6.str(), start_x+12, 8);
        drawImage(competition.on_second ? oss5.str() : oss6.str(), start_x+6, 2);
        drawImage(competition.on_third ? oss5.str() : oss6.str(), start_x, 8);

        if (competition.outs == "0") {
           drawImage(oss3.str(), start_x+1, 15);
           drawImage(oss3.str(), start_x+9, 15);
        } else if (competition.outs == "1") {
           drawImage(oss4.str(), start_x+1, 15);
           drawImage(oss3.str(), start_x+9, 15);
        } else if (competition.outs == "2") {
           drawImage(oss4.str(), start_x+1, 15);
           drawImage(oss4.str(), start_x+9, 15);
        }


    // Post Game Display
    } else if (competition.state == "post") {
       int min_x = max_display_x;
       int max_x = min_x + getTextWidth(small_font, competition.shortDetail);
       center_text(small_font, competition.shortDetail, min_x, max_x, 20);
    }

    draw_team(competition.HomeTeam, max_display_x);

    // Home Team Logo
    drawImage(teamLogoPath(images_dir, competition.league, competition.HomeTeam), max_display_x + logo_gap);

    // Calculate the Width of the Game Display
    competition.game_display_width = max_display_x - x_init;

    return;
}

void SportsDisplay::draw_volleyball(Competition& game, int x_init, const std::string& images_dir) {
    const auto white = rgb_matrix::Color(255, 255, 255);
    const auto label = rgb_matrix::Color(150, 190, 225);
    max_display_x = x_init;
    if (game.AwayTeam.rank > 0 && game.AwayTeam.rank < 99)
        draw_text(font, std::to_string(game.AwayTeam.rank), x_init, 8, white);
    drawImageCentered(teamLogoPath(images_dir, game.league, game.AwayTeam), max_display_x, 0, 31);
    center_text_vertically(font, "vs", max_display_x, max_display_x + 20, 0, 32, white);
    if (game.HomeTeam.rank > 0 && game.HomeTeam.rank < 99) {
        const auto rank = std::to_string(game.HomeTeam.rank);
        draw_text(font, rank, max_display_x - getTextWidth(font, rank), 8, white);
    }
    drawImageCentered(teamLogoPath(images_dir, game.league, game.HomeTeam), max_display_x, 0, 31);
    const int teams_x = max_display_x + 8;
    draw_text(abbr_font, game.AwayTeam.abbr, teams_x, 10, brighterHex(game.AwayTeam.color, game.AwayTeam.alt_color));
    draw_text(abbr_font, game.HomeTeam.abbr, teams_x, 26, brighterHex(game.HomeTeam.color, game.HomeTeam.alt_color));
    if (!game.AwayTeam.record.empty()) draw_text(small_font, game.AwayTeam.record, teams_x + 1, 16, white);
    if (!game.HomeTeam.record.empty()) draw_text(small_font, game.HomeTeam.record, teams_x + 1, 32, white);

    if (game.state != "pre") {
        constexpr int away_score_y = 14;
        constexpr int home_score_y = 30;
        const int sets_x = max_display_x + 6;
        draw_text(small_font, "SETS", sets_x, 6, label);
        draw_text(game_font, game.AwayTeam.score, sets_x, away_score_y, white);
        draw_text(game_font, game.HomeTeam.score, sets_x, home_score_y, white);
        if (game.state == "post") {
            bool away_won = false;
            bool home_won = false;
            if (!game.winner_team_id.empty()) {
                away_won = game.winner_team_id == game.AwayTeam.team_id;
                home_won = game.winner_team_id == game.HomeTeam.team_id;
            } else {
                const auto valid_sets = [](const std::string& score) {
                    return score.size() == 1 && score[0] >= '0' && score[0] <= '3';
                };
                if (valid_sets(game.AwayTeam.score) && valid_sets(game.HomeTeam.score)) {
                    away_won = game.AwayTeam.score > game.HomeTeam.score;
                    home_won = game.HomeTeam.score > game.AwayTeam.score;
                }
            }
            const auto arrow = images_dir + "arrow.bmp";
            const int arrow_x = max_display_x + 2;
            if (away_won || home_won)
                drawImage(arrow, arrow_x, (away_won ? away_score_y : home_score_y) - 7);
            else
                max_display_x = arrow_x + cachedImage(arrow).width;
        }
        for (size_t set = 0; set < game.home_set_points.size(); ++set) {
            const auto& away = game.away_set_points[set];
            const auto& home = game.home_set_points[set];
            if (away.empty() && home.empty()) continue;
            const int x = max_display_x + 6;
            draw_text(small_font, "S" + std::to_string(set + 1), x, 6, label);
            draw_text(game_font, away, x, away_score_y, white);
            draw_text(game_font, home, x, home_score_y, white);
        }
    }

    const int status_x = max_display_x + 10;
    if (game.state == "pre") {
        draw_text(game_font, game.day + " " + game.date, status_x, 12, label);
        draw_text(game_font, game.time, status_x, 25, white);
    } else {
        std::string status = game.shortDetail;
        if (game.state == "in" && !game.period.empty() && game.period != "0")
            status = "Set " + game.period;
        else if (status.empty())
            status = game.state == "post" ? "Final" : "In progress";
        draw_text(game_font, status, status_x, 20, label);
    }
    game.game_display_width = max_display_x - x_init;
}

void SportsDisplay::draw_basketball(Competition& competition, int x_init, const std::string& images_dir) {
    // Local varibales for x_offset
    int x_offset = 0;

    // Reset the Maximum X
    max_display_x = -999;

    // Team Logos and Ranks
    if (competition.AwayTeam.rank < 99) {
        draw_text(font, std::to_string(competition.AwayTeam.rank), x_init, 8, rgb_matrix::Color(255, 255, 255));
    }

    drawImageCentered(teamLogoPath(images_dir, competition.league, competition.AwayTeam), std::max(max_display_x, x_init), 0, 32);
    center_text_vertically(font, "vs", max_display_x, max_display_x+20, 0, 32, rgb_matrix::Color(255, 255, 255));

    if (competition.HomeTeam.rank < 99) {
        x_offset = max_display_x - getTextWidth(font, std::to_string(competition.HomeTeam.rank));
        draw_text(font, std::to_string(competition.HomeTeam.rank), x_offset, 8, rgb_matrix::Color(255, 255, 255));
    }

    drawImageCentered(teamLogoPath(images_dir, competition.league, competition.HomeTeam), max_display_x, 0, 32);

    // Team Abbreviations and Records
    x_offset = max_display_x + 8;
    draw_text(abbr_font, competition.AwayTeam.abbr, x_offset, 10, brighterHex(competition.AwayTeam.color, competition.AwayTeam.alt_color));
    draw_text(small_font, competition.AwayTeam.record, x_offset+1, 16, rgb_matrix::Color(255, 255, 255));
    draw_text(abbr_font, competition.HomeTeam.abbr, x_offset, 26, brighterHex(competition.HomeTeam.color, competition.HomeTeam.alt_color));
    draw_text(small_font, competition.HomeTeam.record, x_offset+1, 32, rgb_matrix::Color(255, 255, 255));

    // Current X-Offset
    x_offset = max_display_x + 8;

    // Pre Game Display
    if (competition.state == "pre") {
       draw_text(font, competition.day, x_offset, 8, rgb_matrix::Color(255, 255, 255));
       draw_text(font, competition.date, x_offset, 20, rgb_matrix::Color(255, 255, 255));
       draw_text(font, competition.time, x_offset, 32, rgb_matrix::Color(255, 255, 255));
    // Active Game Display
    } else if (competition.state == "in") {
       draw_text(score_font, competition.AwayTeam.score, x_offset, 10, rgb_matrix::Color(255, 255, 0));
       draw_text(score_font, competition.HomeTeam.score, x_offset, 22, rgb_matrix::Color(255, 255, 0));

       draw_text(font, format_quarter_time(competition.shortDetail), x_offset, 32, rgb_matrix::Color(255, 255, 255));
    // Post Game Display
    } else if (competition.state == "post") {
       draw_text(score_font, competition.AwayTeam.score, x_offset, 10, rgb_matrix::Color(255, 255, 0));
       draw_text(score_font, competition.HomeTeam.score, x_offset, 22, rgb_matrix::Color(255, 255, 0));

       std::ostringstream oss3("");
       oss3 << images_dir << "arrow.bmp";
       if (std::stoi(competition.AwayTeam.score) > std::stoi(competition.HomeTeam.score)) {
          drawImage(oss3.str(), max_display_x+2, 0);
       } else if (std::stoi(competition.AwayTeam.score) < std::stoi(competition.HomeTeam.score)) {
          drawImage(oss3.str(), max_display_x+2, 12);
       }

       draw_text(font, "Final", x_offset, 32, rgb_matrix::Color(255, 255, 255));
    }

    // Calculate the Width of the Game Display
    competition.game_display_width = max_display_x - x_init;

    return;
}

void SportsDisplay::draw_football(Competition& competition, int x_init, const std::string& images_dir) {
    // Local varibales for x_offset
    int x_offset = 0;

    // Reset the Maximum X
    max_display_x = -999;

    // Team Logos and Ranks
    if (competition.AwayTeam.rank < 99) {
        draw_text(font, std::to_string(competition.AwayTeam.rank), x_init, 8, rgb_matrix::Color(255, 255, 255));
    }

    drawImageCentered(teamLogoPath(images_dir, competition.league, competition.AwayTeam), std::max(max_display_x, x_init), 0, 32);
    center_text_vertically(font, "vs", max_display_x, max_display_x+20, 0, 32, rgb_matrix::Color(255, 255, 255));

    if (competition.HomeTeam.rank < 99) {
        x_offset = max_display_x - getTextWidth(font, std::to_string(competition.HomeTeam.rank));
        draw_text(font, std::to_string(competition.HomeTeam.rank), x_offset, 8, rgb_matrix::Color(255, 255, 255));
    }

    drawImageCentered(teamLogoPath(images_dir, competition.league, competition.HomeTeam), max_display_x, 0, 32);

    // Team Abbreviations and Records
    x_offset = max_display_x + 8;
    draw_text(abbr_font, competition.AwayTeam.abbr, x_offset, 10, brighterHex(competition.AwayTeam.color, competition.AwayTeam.alt_color));
    draw_text(small_font, competition.AwayTeam.record, x_offset+1, 16, rgb_matrix::Color(255, 255, 255));
    draw_text(abbr_font, competition.HomeTeam.abbr, x_offset, 26, brighterHex(competition.HomeTeam.color, competition.HomeTeam.alt_color));
    draw_text(small_font, competition.HomeTeam.record, x_offset+1, 32, rgb_matrix::Color(255, 255, 255));

    // Current X-Offset
    x_offset = max_display_x + 8;

    // Pre Game Display
    if (competition.state == "pre") {
       draw_text(font, competition.day, x_offset, 8, rgb_matrix::Color(255, 255, 255));
       draw_text(font, competition.date, x_offset, 20, rgb_matrix::Color(255, 255, 255));
       draw_text(font, competition.time, x_offset, 32, rgb_matrix::Color(255, 255, 255));
    // Active Game Display
    } else if (competition.state == "in") {
       draw_text(score_font, competition.AwayTeam.score, x_offset, 10, rgb_matrix::Color(255, 255, 0));
       draw_text(score_font, competition.HomeTeam.score, x_offset, 22, rgb_matrix::Color(255, 255, 0));

       if (competition.clock == "Half" || competition.down_dist == "Half" || competition.shortDetail == "Halftime") {
           const int left = max_display_x + 16;
           const int right = left + getTextWidth(game_font, "Halftime");
           center_text_vertically(game_font, "Halftime", left, right, 0, 32,
                                  rgb_matrix::Color(255, 255, 255));
           competition.game_display_width = max_display_x - x_init;
           return;
       }

       std::ostringstream oss3("");
       oss3 << images_dir << "possession_football.bmp";
       x_offset = max_display_x + 4;
       if (competition.AwayTeam.team_id == competition.possession_id) {
          drawImage(oss3.str(), x_offset, -3);
       } else {
          drawImage(oss3.str(), x_offset, 10);
       }

       x_offset = max_display_x + 16;
       const int text_width = std::max({
           getTextWidth(game_font, "Q" + competition.period),
           getTextWidth(game_font, competition.clock),
           getTextWidth(game_font, competition.down_dist),
           getTextWidth(game_font, competition.possession_text)});
       center_text(game_font, "Q" + competition.period, x_offset, x_offset+text_width, 8, rgb_matrix::Color(255, 255, 255));
       center_text(game_font, competition.clock, x_offset, x_offset+text_width, 16, rgb_matrix::Color(255, 255, 255));
       center_text(game_font, competition.down_dist, x_offset, x_offset+text_width, 24, rgb_matrix::Color(255, 255, 255));
       center_text(game_font, competition.possession_text, x_offset, x_offset+text_width, 32, rgb_matrix::Color(255, 255, 255));
    // Post Game Display
    } else if (competition.state == "post") {
       draw_text(score_font, competition.AwayTeam.score, x_offset, 10, rgb_matrix::Color(255, 255, 0));
       draw_text(score_font, competition.HomeTeam.score, x_offset, 22, rgb_matrix::Color(255, 255, 0));

       std::ostringstream oss3("");
       oss3 << images_dir << "arrow.bmp";
       if (std::stoi(competition.AwayTeam.score) > std::stoi(competition.HomeTeam.score)) {
          drawImage(oss3.str(), max_display_x+2, 0);
       } else if (std::stoi(competition.AwayTeam.score) < std::stoi(competition.HomeTeam.score)) {
          drawImage(oss3.str(), max_display_x+2, 12);
       }

       draw_text(font, "Final", x_offset, 32, rgb_matrix::Color(255, 255, 255));
    }

    // Calculate the Width of the Game Display
    competition.game_display_width = max_display_x - x_init;

    return;
}

void SportsDisplay::drawLogoSlot(const Bitmap& logo, int slot, int width) {
    if (logo.width > 0 && logo.height > 0) {
        const double scale = std::min({1.0, double(width) / logo.width, 32.0 / logo.height});
        const int w = std::max(1, int(std::round(scale * logo.width)));
        const int h = std::max(1, int(std::round(scale * logo.height)));
        for (int row = 0; row < h; ++row) {
            const int sy = (2 * row + 1) * logo.height / (2 * h);
            for (int col = 0; col < w; ++col) {
                const int sx = (2 * col + 1) * logo.width / (2 * w);
                const auto& pixel = logo.pixels[sy * logo.width + sx];
                canvas->SetPixel(slot + (width - w) / 2 + col, (32 - h) / 2 + row,
                                 pixel.r, pixel.g, pixel.b);
            }
        }
    }
}

void SportsDisplay::draw_football2(Competition& competition, int x_init, const std::string& images_dir) {
    drawFootballLayout(competition, x_init, images_dir, canvas->width());
}

void SportsDisplay::drawFootballLayout(Competition& competition, int x_init,
                                       const std::string& images_dir, int logo_limit) {
    auto logo = [&](const Team& team, int x) {
        const auto path = teamLogoPath(images_dir, competition.league, team);
        const auto& image = cachedImage(path);
        if (image.width <= logo_limit) {
            drawImageCentered(path, x, 0, 31);
        } else {
            drawLogoSlot(image, x, logo_limit);
            max_display_x = x + logo_limit;
        }
    };
    int x_offset = 0;
    // Reset the Maximum X
    max_display_x = -999;

    // Team Logos and Ranks
    if (competition.AwayTeam.rank < 99) {
        draw_text(font, std::to_string(competition.AwayTeam.rank), x_init, 8, rgb_matrix::Color(255, 255, 255));
    }

    logo(competition.AwayTeam, std::max(max_display_x, x_init));
    center_text_vertically(font, "vs", max_display_x, max_display_x+20, 0, 32, rgb_matrix::Color(255, 255, 255));

    if (competition.HomeTeam.rank < 99) {
        x_offset = max_display_x - getTextWidth(font, std::to_string(competition.HomeTeam.rank));
        draw_text(font, std::to_string(competition.HomeTeam.rank), x_offset, 8, rgb_matrix::Color(255, 255, 255));
    }

    logo(competition.HomeTeam, max_display_x);

    // Team Abbreviations and Records
    x_offset = max_display_x + 8;
    draw_text(abbr_font, competition.AwayTeam.abbr, x_offset, 10, brighterHex(competition.AwayTeam.color, competition.AwayTeam.alt_color));
    draw_text(small_font, competition.AwayTeam.record, x_offset+1, 16, rgb_matrix::Color(255, 255, 255));
    draw_text(abbr_font, competition.HomeTeam.abbr, x_offset, 26, brighterHex(competition.HomeTeam.color, competition.HomeTeam.alt_color));
    draw_text(small_font, competition.HomeTeam.record, x_offset+1, 32, rgb_matrix::Color(255, 255, 255));

    // Current X-Offset
    x_offset = max_display_x + 8;



    // Pre Game Display
    if (competition.state == "pre") {
       draw_text(font, competition.day, x_offset, 8, rgb_matrix::Color(255, 255, 255));
       draw_text(font, competition.date, x_offset, 20, rgb_matrix::Color(255, 255, 255));
       draw_text(font, competition.time, x_offset, 32, rgb_matrix::Color(255, 255, 255));
    // Active Game Display
    } else if (competition.state == "in") {
       // Team Scores
       draw_text(score_font, competition.AwayTeam.score, x_offset, 10, rgb_matrix::Color(255, 255, 0));
       draw_text(score_font, competition.HomeTeam.score, x_offset, 22, rgb_matrix::Color(255, 255, 0));

       if (competition.clock == "Half" || competition.down_dist == "Half" || competition.shortDetail == "Halftime") {
           const int left = max_display_x + 16;
           const int right = left + getTextWidth(game_font, "Halftime");
           center_text_vertically(game_font, "Halftime", left, right, 0, 32,
                                  rgb_matrix::Color(255, 255, 255));
           competition.game_display_width = max_display_x - x_init;
           return;
       }

       // Keep layout stable even if possession is temporarily unavailable.
       const int possession_x = max_display_x + 4;
       const auto& possession_icon = cachedImage(images_dir + "possession_football.bmp");
       const bool away_has_ball = !competition.possession_id.empty() && competition.possession_id == competition.AwayTeam.team_id;
       const bool home_has_ball = !competition.possession_id.empty() && competition.possession_id == competition.HomeTeam.team_id;
       if (away_has_ball != home_has_ball)
           drawImage(images_dir + "possession_football.bmp", possession_x, away_has_ball ? -3 : 10);
       max_display_x = std::max(max_display_x, possession_x + possession_icon.width);

       x_offset = max_display_x + 8;
       drawFootballField(competition, x_offset, images_dir);

    // Post Game Display
    } else if (competition.state == "post") {
       draw_text(score_font, competition.AwayTeam.score, x_offset, 10, rgb_matrix::Color(255, 255, 0));
       draw_text(score_font, competition.HomeTeam.score, x_offset, 22, rgb_matrix::Color(255, 255, 0));

       std::ostringstream oss3("");
       oss3 << images_dir << "arrow.bmp";
       if (std::stoi(competition.AwayTeam.score) > std::stoi(competition.HomeTeam.score)) {
          drawImage(oss3.str(), max_display_x+2, 0);
       } else if (std::stoi(competition.AwayTeam.score) < std::stoi(competition.HomeTeam.score)) {
          drawImage(oss3.str(), max_display_x+2, 12);
       }

       draw_text(font, "Final", x_offset, 32, rgb_matrix::Color(255, 255, 255));
    }

    competition.game_display_width = max_display_x - x_init;
    return;
}


void SportsDisplay::drawCelebration(const ScoringCelebration& event, const std::string& images_dir,
                                    long long elapsed_ms, long long duration_ms) {
    canvas->Clear();
    const auto color = brighterHex(event.team.color, event.team.alt_color);
    const auto tick = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
    const float glow = 0.6f + 0.4f * std::sin(tick / 600.0);
    DrawRectangleBorder(0, 0, display_width, 32, 1,
        rgb_matrix::Color(color.r * glow, color.g * glow, color.b * glow));
    const std::string logo = teamLogoPath(images_dir, event.league, event.team);
    const int logo_width = cachedImage(logo).width;
    const bool field_goal_good = event.label == "FIELD GOAL GOOD";
    const bool turnover = event.label == interception_label || event.label == fumble_recovery_label ||
                          event.label == turnover_on_downs_label;
    const auto kick_duration = std::min(1500LL, duration_ms / 2);
    const bool show_kick = field_goal_good && elapsed_ms < kick_duration;
    if (!show_kick && (event.label == "TOUCHDOWN!" || field_goal_good ||
        event.label == "EXTRA POINT GOOD" || turnover)) {
        // Deterministic particles move with elapsed time, independent of frame rate.
        const auto alternate = event.team.alt_color.empty() ? color : colorFromHex(event.team.alt_color);
        const int text_left = logo_width + 28;
        const int text_right = display_width - logo_width - 28;
        for (int i = 0; i < display_width / 5; ++i) {
            const int y = 1 + (i * 11 + elapsed_ms / (65 + i % 5 * 13)) % 30;
            const int x = 1 + (i * 37 + elapsed_ms / (180 + i % 7 * 17)) % (display_width - 2);
            // Protect the logo, officials, and both text lines from confetti.
            if (x < logo_width + 8 || x >= display_width - logo_width - 8 ||
                (y >= 4 && y <= 29 && (x < text_left || x >= text_right)) ||
                (x >= text_left && x < text_right &&
                 ((y >= 2 && y <= 14) || (y >= 16 && y <= 30)))) continue;
            const auto particle = i % 3 == 0 ? rgb_matrix::Color(255,255,255) : i % 2 ? color : alternate;
            canvas->SetPixel(x, y, particle.r, particle.g, particle.b);
        }
    }
    drawImageCentered(logo, 4, 1, 31);
    drawImageCentered(logo, display_width - logo_width - 4, 1, 31);
    int left = logo_width + 10;
    int right = display_width - logo_width - 10;
    const auto heading = event.team.abbr + "  " + event.label;
    if (show_kick) {
        const int goal_x = display_width / 2;
        const int launch_x = std::max(left + 4, goal_x - 52);
        const auto gold = rgb_matrix::Color(255, 210, 35);
        // The uprights and crossbar frame the opening above the support.
        for (int y = 3; y <= 23; ++y) {
            canvas->SetPixel(goal_x - 15, y, gold.r, gold.g, gold.b);
            canvas->SetPixel(goal_x - 14, y, gold.r, gold.g, gold.b);
            canvas->SetPixel(goal_x + 14, y, gold.r, gold.g, gold.b);
            canvas->SetPixel(goal_x + 15, y, gold.r, gold.g, gold.b);
        }
        for (int x = goal_x - 15; x <= goal_x + 15; ++x) {
            canvas->SetPixel(x, 22, gold.r, gold.g, gold.b);
            canvas->SetPixel(x, 23, gold.r, gold.g, gold.b);
        }
        for (int y = 24; y <= 30; ++y) {
            canvas->SetPixel(goal_x, y, gold.r, gold.g, gold.b);
            canvas->SetPixel(goal_x + 1, y, gold.r, gold.g, gold.b);
        }

        // Arc into the opening, then shrink as the ball travels beyond the posts.
        const double kick_elapsed = elapsed_ms * 1500.0 / kick_duration;
        if (kick_elapsed < 1100) {
            const double flight = std::clamp((kick_elapsed - 100) / 1000.0, 0.0, 1.0);
            const int ball_x = std::lround(launch_x + (goal_x + 6 - launch_x) * flight);
            const int ball_y = std::lround(26 - 14 * flight - 18 * flight * (1 - flight));
            const int half_width = flight < 0.8 ? 4 : 2;
            for (int dx = -half_width; dx <= half_width; ++dx)
                canvas->SetPixel(ball_x + dx, ball_y, 235, 115, 45);
            for (int dx = 1 - half_width; dx < half_width; ++dx) {
                canvas->SetPixel(ball_x + dx, ball_y - 1, 235, 115, 45);
                canvas->SetPixel(ball_x + dx, ball_y + 1, 170, 70, 25);
            }
            canvas->SetPixel(ball_x, ball_y - 1, 255, 255, 255);
        }
        canvas = matrix->SwapOnVSync(canvas);
        return;
    }
    const bool no_good = event.label.find("MISSED") != std::string::npos ||
                         event.label.find("BLOCKED") != std::string::npos ||
                         event.label.find("NO GOOD") != std::string::npos;
    if (turnover) {
        // Slide two possession arrows inward without moving the event text.
        const int advance = 1 + (elapsed_ms / 120) % 5;
        for (int x = 0; x < 12; ++x) {
            const int half_height = x < 6 ? 1 : 11 - x;
            for (int y = 16 - half_height; y <= 16 + half_height; ++y) {
                canvas->SetPixel(left + advance + x, y, 255, 255, 255);
                canvas->SetPixel(right - 1 - advance - x, y, 255, 255, 255);
            }
        }
        left += 18;
        right -= 18;
    }
    if (event.label == "TOUCHDOWN!" || field_goal_good ||
        event.label == "EXTRA POINT GOOD" || no_good) {
        // 13 x 25 pixel official: raised arms, white cap, striped shirt,
        // dark trousers. Draw directly so no extra bitmap assets are needed.
        static const char* referee[] = {
            "ss.........ss",
            "ss.........ss",
            "ww...www...ww",
            "ww..wwwww..ww",
            "ww...sss...ww",
            "ww...sss...ww",
            "ww...sss...ww",
            "ww....s....ww",
            ".ww.wbwbw.ww.",
            "..wwbwbwbww..",
            "...wbwbwbw...",
            "....bwbwb....",
            "....bwbwb....",
            "....bwbwb....",
            "....bwbwb....",
            "....bwbwb....",
            "....bbbbb....",
            "....bbbbb....",
            "....bb.bb....",
            "....bb.bb....",
            "....bb.bb....",
            "....bb.bb....",
            "....bb.bb....",
            "...www.www...",
            "...www.www..."
        };
        auto draw_referee = [&](int x) {
            for (int y = 0; y < 25; ++y) {
                for (int dx = 0; dx < 13; ++dx) {
                    // Body stays fixed while the arms move through three poses.
                    if (dx < 4 || dx > 8) {
                        if (y < 23) continue;
                    }
                    const char pixel = referee[y][dx];
                    if (pixel == 'w') canvas->SetPixel(x + dx, y + 4, 255, 255, 255);
                    else if (pixel == 's') canvas->SetPixel(x + dx, y + 4, 235, 177, 128);
                    else if (pixel == 'b') canvas->SetPixel(x + dx, y + 4, 65, 65, 75);
                }
            }
            const int phase = elapsed_ms % 4000;
            const int pose = phase < 300 ? 0 : phase < 600 ? 1 : 2;
            auto segment = [&](int ax, int ay, int bx, int by, bool hand) {
                const int steps = std::max(std::abs(bx - ax), std::abs(by - ay));
                for (int step = 0; step <= steps; ++step) {
                    const int px = ax + (bx - ax) * step / std::max(1, steps);
                    const int py = ay + (by - ay) * step / std::max(1, steps);
                    for (int width = 0; width < 2; ++width)
                        canvas->SetPixel(x + px + width, py + 4,
                            hand ? 235 : 255, hand ? 177 : 255, hand ? 128 : 255);
                }
            };
            for (int side = 0; side < 2; ++side) {
                const bool sweep_out = (elapsed_ms / 350) % 2 == 0;
                const int elbow_x = no_good ? (sweep_out ? 1 : 4) : pose == 0 ? 2 : 0;
                const int elbow_y = no_good ? 10 : pose == 0 ? 12 : pose == 1 ? 8 : 6;
                const int hand_y = no_good ? 9 : pose == 0 ? 16 : pose == 1 ? 4 : 0;
                const auto mirror = [&](int px) { return side ? 11 - px : px; };
                segment(mirror(4), 9, mirror(elbow_x), elbow_y, false);
                if (no_good) {
                    const int hand_x = sweep_out ? -2 : 6;
                    segment(mirror(elbow_x), elbow_y, mirror(hand_x), hand_y, false);
                    segment(mirror(hand_x), hand_y, mirror(hand_x), hand_y + 1, true);
                } else {
                    segment(mirror(elbow_x), elbow_y, mirror(elbow_x), hand_y + 2, false);
                    segment(mirror(elbow_x), hand_y + 2, mirror(elbow_x), hand_y, true);
                }
            }
        };
        draw_referee(left);
        draw_referee(right - 13);
        left += 18;
        right -= 18;
    }
    const auto& heading_font = getTextWidth(abbr_font, heading) <= right - left ? abbr_font : game_font;
    center_text(heading_font, heading, left, right, 14, color);
    center_text(game_font, event.score, left, right, 27, rgb_matrix::Color(255,255,255));
    canvas = matrix->SwapOnVSync(canvas);
}

void SportsDisplay::draw_ranking(Team& ranking, int x_init, const std::string& images_dir) {
    // Local var
    int x_offset = 0;

    // Reset the Maximum X
    max_display_x = -999;

    // Draw the Ranking Border
    //rgb_matrix::Color white(255, 255, 255);
    //DrawRectangleBorder(x_init, 0, 64, 32, 2, white);

    // Team Rank
    rgb_matrix::Color white(255, 255, 255);
    draw_text(score_font, "#" + std::to_string(ranking.rank), x_init, 20, white);

    // Team Logos
    drawImageCentered(teamLogoPath(images_dir, ranking.league, ranking), max_display_x+4, 0, 32);

    // Team Nick Name
    x_offset = max_display_x + 4;
    draw_text(score_font, ranking.nick_name, x_offset, 10, brighterHex(ranking.color, ranking.alt_color));

    // Team Record
    center_text(score_font, ranking.record, x_offset, max_display_x, 24, white);


    // Calculate the Width of the Game Display
    ranking.game_display_width = max_display_x - x_init;
}

void SportsDisplay::drawMessage(const std::string& message) {
    canvas->Clear();
    center_text_vertically(font, message, 0, display_width, 0, canvas->height(), rgb_matrix::Color(255, 255, 255));
    canvas = matrix->SwapOnVSync(canvas);
}

namespace {
constexpr int footballWidth = 130;
constexpr int yardX(int yards) { return 12 + (yards * 105 + 50) / 100; }
}

void SportsDisplay::drawFootballField(const Competition& game, int x_offset, const std::string& images_dir) {
    using rgb_matrix::Color;
    const auto position = footballFieldPosition(game);
    const Color white(235, 248, 255), gold(255, 204, 35), blue(39, 156, 255);
    const auto pixel = [&](int x, int y, Color color) {
        canvas->SetPixel(x_offset + x, y, color.r, color.g, color.b);
    };
    const auto stripe = [&](int x, Color color) {
        for (int y = 12; y <= 30; ++y) pixel(x, y, color);
    };

    // Reserve one row for the clock, down and distance, and field position.
    const auto clock = "Q" + game.period + " " + game.clock;
    const auto down = game.down_dist.substr(0, game.down_dist.find(" at "));
    std::string spot;
    if (position.valid) {
        const int yards = position.yards_from_left;
        const auto& side = yards < 50 ? game.AwayTeam : game.HomeTeam;
        spot = yards == 50 ? "50" : side.abbr.substr(0, 4) + " " + std::to_string(std::min(yards, 100 - yards));
    }
    center_text(game_font, clock.substr(0, 9), x_offset, x_offset + 45, 8, white);
    center_text(game_font, down.substr(0, 10), x_offset + 45, x_offset + 95, 8, gold);
    center_text(game_font, spot, x_offset + 95, x_offset + footballWidth, 8, white);

    const auto left = brighterHex(game.AwayTeam.color, game.AwayTeam.alt_color);
    const auto right = brighterHex(game.HomeTeam.color, game.HomeTeam.alt_color);
    for (int x = 1; x < footballWidth - 1; ++x) {
        const bool light = ((x - yardX(0)) * 10 / 105) % 2 == 0;
        const Color turf = light ? Color(6, 88, 47) : Color(3, 65, 38);
        stripe(x, x < yardX(0) ? left : x > yardX(100) ? right : turf);
        pixel(x, 11, Color(124, 174, 151));
        pixel(x, 31, Color(124, 174, 151));
    }
    for (int yard = 0; yard <= 100; yard += 5) {
        const int x = yardX(yard);
        if (yard % 10 == 0)
            stripe(x, yard % 50 == 0 ? Color(190, 218, 206) : Color(64, 137, 100));
        for (int y : {12, 17, 26, 30}) pixel(x, y, Color(159, 207, 176));
    }
    if (position.valid) {
        const int direction = position.away_possession ? 1 : -1;
        const int ball = yardX(position.yards_from_left);
        stripe(ball, blue);
        const auto amp = down.find('&');
        if (amp != std::string::npos) {
            std::istringstream distance(down.substr(amp + 1));
            int yards = 0;
            if (distance >> yards && yards > 0 && yards <= 100) {
                const int target = position.yards_from_left + direction * yards;
                if (target > 0 && target < 100) stripe(yardX(target), gold);
            }
        }
        const auto& icon = cachedImage(images_dir + "football_small.bmp");
        const int bx = ball - icon.width / 2;
        for (int y = 0; y < icon.height; ++y)
            for (int x = 0; x < icon.width; ++x) {
                const auto& p = icon.pixels[y * icon.width + x];
                if (p.r || p.g || p.b)
                    pixel(bx + x, 19 + y, Color(255, y == 2 ? 180 : 107, 38));
            }
        for (int dx = -2; dx <= 1; ++dx) pixel(ball + dx, 21, white);
        for (int dy = -2; dy <= 2; ++dy)
            pixel(ball + direction * (9 - std::abs(dy)), 21 + dy, white);
    }
    max_display_x = std::max(max_display_x, x_offset + footballWidth);
}

void SportsDisplay::drawCenteredFootball(Competition& game, const std::string& images_dir) {
    draw_football2(game, 0, images_dir);
    int limit = canvas->width();
    const int overflow = game.game_display_width - canvas->width();
    if (overflow > 0) {
        const int away = cachedImage(teamLogoPath(images_dir, game.league, game.AwayTeam)).width;
        const int home = cachedImage(teamLogoPath(images_dir, game.league, game.HomeTeam)).width;
        const int budget = away + home - overflow;
        limit = std::max(1, std::max(budget / 2, budget - std::min(away, home)));
    }
    const int centered_x = std::max(0, -overflow / 2);
    canvas->Clear();
    drawFootballLayout(game, centered_x, images_dir, limit);
}

void SportsDisplay::drawMatchup(Competition& game, const std::string& images_dir, int volume,
                                int away_timeouts, int home_timeouts) {
    const int width = canvas->width();
    if (volume >= 0 && volume <= 100) {
        canvas->Clear();
        center_text(score_font, "VOLUME " + std::to_string(volume) + "%", 0, width, 14, 255, 255, 255);
        const int margin = width / 8;
        const int length = width - 2 * margin;
        const int fill = (length * volume + 50) / 100;
        for (int x = 0; x < length; ++x) {
            if (x % 5 == 4) continue;
            const auto color = x < fill ? rgb_matrix::Color(70, 218, 255) : rgb_matrix::Color(27, 42, 62);
            for (int y = 20; y < 28; ++y)
                canvas->SetPixel(margin + x, y, color.r, color.g, color.b);
        }
        canvas = matrix->SwapOnVSync(canvas);
        return;
    }
    if (width < 224)
        return drawNowPlaying(game.AwayTeam.abbr + " " + game.AwayTeam.score + " - " +
            game.HomeTeam.score + " " + game.HomeTeam.abbr, game.shortDetail, game.state, volume, -1, 0);
    canvas->Clear();
    const rgb_matrix::Color white(255,255,255), muted(160,183,210);
    const rgb_matrix::Color highlight = game.state == "in" ? rgb_matrix::Color(80,249,161) : muted;
    const bool football = game.sport == "football" && game.state == "in";
    const int field_width = football ? footballWidth : 0;
    const int field_left = (width - field_width) / 2;
    const int side_width = football ? field_left : 86;
    const int logo_width = std::min(32, side_width - 32);
    auto side = [&](const Team& team, bool home) {
        const int x = home ? width - side_width : logo_width;
        const int right = home ? width - logo_width : side_width;
        const auto path = teamLogoPath(images_dir, game.league, team);
        const auto& logo = cachedImage(path);
        drawLogoSlot(logo, home ? width - logo_width : 0, logo_width);
        auto color = team.color.size() == 6 ? colorFromHex(team.color) : muted;
        color.r = std::max<int>(70, color.r);
        color.g = std::max<int>(70, color.g);
        color.b = std::max<int>(70, color.b);
        const auto abbr = team.abbr.substr(0, (right - x) / 6);
        const bool ranked = football && game.league == "college-football" && team.rank > 0 && team.rank <= 25;
        const std::string rank = ranked ? "#" + std::to_string(team.rank) : "";
        const int available = right - x - 2;
        const int rank_width = ranked ? getTextWidth(game_font, rank) + 3 : 0;
        const int room = available - rank_width;
        const bool compact_record = getTextWidth(game_font, abbr + team.record) + 3 > room;
        const auto& record_font = compact_record ? small_font : game_font;
        int record_width = football && !team.record.empty() ? getTextWidth(record_font, team.record) + 3 : 0;
        if (getTextWidth(game_font, abbr) + record_width > room) record_width = 0;
        const bool compact_name = getTextWidth(abbr_font, abbr) + record_width > room;
        const auto& name_font = compact_name ? game_font : abbr_font;
        const int label_width = rank_width + getTextWidth(name_font, abbr) + record_width;
        if ((!ranked && !record_width) || label_width > available) {
            center_text(abbr_font, abbr, x, right, 11, white);
        } else {
            const int start = x + (right - x - label_width) / 2;
            if (ranked) draw_text(game_font, rank, start, 10, rgb_matrix::Color(255, 204, 35));
            draw_text(name_font, abbr, start + rank_width, compact_name ? 10 : 11, white);
            if (record_width)
                draw_text(record_font, team.record, start + label_width - record_width + 3, 10, muted);
        }
        center_text(score_font, team.score.substr(0,6), x, right, 28, white);
        const int mid = (x + right) / 2;
        const int timeouts = home ? home_timeouts : away_timeouts;
        if (football && timeouts >= 0 && timeouts <= 3) {
            // Keep team colors on the edges and use equal brightness for both teams' indicators.
            for (int i = x + 5; i < right - 5; ++i)
                if (std::abs(i - mid) >= 14) canvas->SetPixel(i, 14, color.r, color.g, color.b);
            for (int n = 0; n < 3; ++n) {
                const auto bar = n < timeouts ? white : rgb_matrix::Color(33, 41, 53);
                for (int dx = -3; dx <= 3; ++dx)
                    for (int y = 13; y <= 15; ++y)
                        canvas->SetPixel(mid + (n - 1) * 9 + dx, y, bar.r, bar.g, bar.b);
            }
        } else {
            for (int i = x+5; i < right-5; ++i) canvas->SetPixel(i, 14, color.r, color.g, color.b);
        }
        if (!game.possession_id.empty() && game.possession_id == team.team_id) {
            for (int i = mid-8; i < mid+8; ++i) canvas->SetPixel(i, 31, 255, 200, 40);
        }
    };
    side(game.AwayTeam, false);
    side(game.HomeTeam, true);
    if (football) {
        if (game.clock == "Half" || game.down_dist == "Half" || game.shortDetail == "Halftime")
            center_text_vertically(abbr_font, "Halftime", field_left, width - field_left, 0, 32, white);
        else
            drawFootballField(game, field_left, images_dir);
        canvas = matrix->SwapOnVSync(canvas);
        return;
    }
    const int chars = (width - 174) / 5;
    center_text(game_font, game.sport.substr(0,chars), 86, width-86, 8, highlight);
    if (getTextWidth(abbr_font, game.shortDetail) <= width - 174)
        center_text(abbr_font, game.shortDetail, 86, width-86, 21, white);
    else
        center_text(small_font, game.shortDetail.substr(0,(width-174)/4), 86, width-86, 19, white);
    center_text(game_font, game.down_dist.substr(0,chars), 86, width-86, 31, muted);
    canvas = matrix->SwapOnVSync(canvas);
}

void SportsDisplay::drawMusic(const Music& music, const std::string& title,
                              const std::string& state, int volume, long long elapsed_ms) {
    const int width = canvas->width();
    if (width < 128 || canvas->height() < 32)
        return drawNowPlaying(title, music.artist, state, volume, -1, elapsed_ms);
    canvas->Clear();
    const rgb_matrix::Color white(255, 255, 255);
    if (last_cover != music.cover) {
        last_cover = music.cover;
        cover_pixels.clear();
        music_accent = {255, 78, 112};
        if (last_cover.size() == 32 * 32 * 6 &&
            last_cover.find_first_not_of("0123456789abcdef") == std::string::npos) {
            auto digit = [](char c) { return c <= '9' ? c - '0' : c - 'a' + 10; };
            auto channel = [&](int i) -> uint8_t {
                return digit(last_cover[i]) * 16 + digit(last_cover[i+1]);
            };
            // Favor saturated pixels and lift dark colors for legibility.
            int red = 0, green = 0, blue = 0;
            for (int i = 0; i < 32 * 32 * 6; i += 6) {
                Display::Pixel pixel{channel(i), channel(i+2), channel(i+4)};
                cover_pixels.push_back(pixel);
                const int weight = std::max({pixel.r, pixel.g, pixel.b}) -
                                   std::min({pixel.r, pixel.g, pixel.b});
                red += weight * pixel.r;
                green += weight * pixel.g;
                blue += weight * pixel.b;
            }
            const double peak = std::max({red, green, blue});
            if (peak > 0) music_accent = rgb_matrix::Color(
                85 + 170.0 * red / peak, 85 + 170.0 * green / peak, 85 + 170.0 * blue / peak);
        }
    }
    const auto accent = music_accent;
    auto line = [&](auto& face, const std::string& text, int y, rgb_matrix::Color color) {
        const int length = getTextWidth(face, text);
        const int cycle = length + 24;
        const bool scroll = length > width - 38;
        const int shift = scroll ? std::max(0LL, elapsed_ms - 1300) / 50 % cycle : 0;
        draw_text(face, text, 37 - shift, y, color);
        if (scroll) draw_text(face, text, 37 + cycle - shift, y, color);
    };
    line(abbr_font, title, 10, white);
    std::string detail = music.artist;
    if (!music.album.empty()) detail += (detail.empty() ? "" : "  /  ") + music.album;
    line(game_font, detail.empty() ? "Apple Music" : detail, 21, accent);

    // Paint the tile last to mask scrolling text at the left edge.
    for (int y = 0; y < 32; ++y) {
        for (int x = 0; x < 37; ++x) {
            Display::Pixel p{0, 0, 0};
            if (x < 32 && !cover_pixels.empty()) p = cover_pixels[y*32+x];
            else if (x < 32) {
                const int top = 9 - (x - 11) / 4;
                const bool note = (x >= 11 && x <= 23 && y >= top &&
                    (y < top + 4 || (x <= 12 && y <= 23) || (x >= 22 && y <= 20))) ||
                    (x-9)*(x-9) + (y-23)*(y-23) <= 10 ||
                    (x-20)*(x-20) + (y-20)*(y-20) <= 10;
                p = note ? Display::Pixel{255,255,255} : Display::Pixel{245, uint8_t(86-2*y), uint8_t(125-y)};
            }
            canvas->SetPixel(x, y, p.r, p.g, p.b);
        }
    }
    for (int i = 0; i < 4; ++i) {
        const int height = state == "PLAYING" ?
            2 + int(5 * std::abs(std::sin(elapsed_ms / 240.0 + i * 2))) : (i % 2 ? 0 : 7);
        for (int y = 0; y < height; ++y)
            for (int x = 37 + 3*i; x < 39 + 3*i; ++x)
                canvas->SetPixel(x, 30-y, accent.r, accent.g, accent.b);
    }
    auto clock_text = [](int seconds) {
        return std::to_string(seconds / 60) + (seconds % 60 < 10 ? ":0" : ":") +
               std::to_string(seconds % 60);
    };
    const bool show_volume = volume >= 0 && volume <= 100;
    if (show_volume || (music.duration > 0 && music.position >= 0)) {
        const int pos = std::min(music.position, music.duration);
        const auto left = show_volume ? "VOL " + std::to_string(volume) + "%" : clock_text(pos);
        const auto right = show_volume ? "" : "-" + clock_text(music.duration - pos);
        const int end = width - 2 - getTextWidth(game_font, right);
        draw_text(game_font, left, 52, 31, white);
        draw_text(game_font, right, end, 31, white);
        const int start = 56 + getTextWidth(game_font, left);
        const double fraction = show_volume ? volume / 100.0 : double(pos) / music.duration;
        const int marker = start + std::lround((end - 5 - start) * fraction);
        for (int x = start; x < end - 4; ++x) {
            const auto color = x == marker ? white : x < marker ? accent : rgb_matrix::Color(45,45,55);
            for (int y = 27; y <= 28; ++y)
                canvas->SetPixel(x, y, color.r, color.g, color.b);
        }
    } else draw_text(game_font, "APPLE MUSIC  /  " + state, 52, 31, white);
    canvas = matrix->SwapOnVSync(canvas);
}

void SportsDisplay::drawNowPlaying(const std::string& title, const std::string& detail,
                                   const std::string& state, int volume, double progress, long long elapsed_ms, const std::string& app_name, int remaining) {
    canvas->Clear();
    const int width = canvas->width();
    using rgb_matrix::Color;
    const Color white(255,255,255), secondary(159,199,240);
    const bool paused = state == "PAUSED";
    const Color accent = paused ? Color(255,166,42) : Color(48,225,189);
    auto pixel = [&](int x, int y, Color c) {
        canvas->SetPixel(x, y, c.r, c.g, c.b);
    };
    std::string status = state.empty() ? "READY" : state;
    std::string countdown;
    if (remaining >= 0 && progress >= 0 && progress <= 1) {
        auto two = [](int n) { return std::to_string(100 + n).substr(1); };
        countdown = "-";
        if (remaining >= 3600) countdown += std::to_string(remaining / 3600) + ":";
        countdown += two(remaining / 60 % 60) + ":" + two(remaining % 60);
    }
    const int sx = (width - getTextWidth(small_font, status)) / 2;
    const int timer_x = width - 4 - 7 * static_cast<int>(countdown.size());
    const int footer_width = countdown.empty() ? width : timer_x - 4;
    const auto limit = static_cast<size_t>(std::max(1, (sx - 18) / 4));
    auto source = app_name.empty() ? std::string("APPLE TV") : app_name;
    if (source.size() > limit) source = source.substr(0, limit - 1) + "~";
    const bool large_source = getTextWidth(font, source) <= sx - 18;
    draw_text(large_source ? font : small_font, source, 4, large_source ? 7 : 6, secondary);
    draw_text(small_font, status, sx, 6, accent);
    for (int y = -2; y <= 2; ++y) {
        for (int x = 0; x < 5; ++x) {
            if (paused ? x != 2 : state == "PLAYING" ? x <= 4 - 2 * std::abs(y) : true)
                pixel(sx - 9 + x, 4 + y, accent);
        }
    }
    if (volume >= 0 && volume <= 100) {
        const auto label = "VOL " + std::to_string(volume) + "%";
        draw_text(small_font, label, width - 43 - getTextWidth(small_font, label), 6, secondary);
        for (int i = 0; i < 12; ++i)
            for (int y = 3; y <= 6; ++y)
                for (int dx = 0; dx < 2; ++dx)
                    pixel(width - 39 + i * 3 + dx, y, i * 100 < volume * 12 ? secondary : Color(28,46,69));
    }

    // Hold the beginning and end of long lines so both are easy to read.
    auto line = [&](const rgb_matrix::Font& face, const std::string& text, int baseline, Color color, int span) {
        const int text_width = getTextWidth(face, text);
        const int overflow = text_width - (span - 8);
        if (overflow <= 0) {
            // Align both lines to the panel center, shifting only to clear the timer.
            const int x = std::min((width - text_width + 1) / 2, span - 4 - text_width);
            draw_text(face, text, x, baseline, color);
            return;
        }
        const auto phase = elapsed_ms % (3000LL + overflow * 60LL);
        const int offset = std::clamp<long long>((phase - 1600) / 60, 0, overflow);
        draw_text(face, text, 4 - offset, baseline, color);
    };
    const bool timeline = progress >= 0 && progress <= 1;
    const int title_y = countdown.empty() ? (detail.empty() ? 23 : 20) : 18;
    line(abbr_font, title, title_y, white, width);
    if (!detail.empty()) {
        const int centered_width = 2 * (footer_width - 4) - width;
        const auto& face = getTextWidth(game_font, detail) > centered_width ? small_font : game_font;
        line(face, detail, timeline ? 28 : 29, secondary, footer_width);
    }
    if (timeline) {
        if (!countdown.empty()) {
            // Mask the scrolling detail before painting the fixed countdown.
            for (int y = 20; y < 30; ++y)
                for (int x = footer_width; x < width; ++x)
                    pixel(x, y, Color(0, 0, 0));
            int x = timer_x;
            for (char digit : countdown) {
                draw_text(abbr_font, std::string(1, digit), x, 29, white);
                x += 7;
            }
        }
        const int end = width - 1;
        const int head = std::lround(end * progress);
        for (int x = 0; x <= end; ++x) {
            pixel(x, 30, x <= head ? accent : Color(32,48,68));
            pixel(x, 31, x <= head ? accent : Color(32,48,68));
        }
        for (int y = 30; y <= 31; ++y)
            for (int x = std::max(0, head - 1); x <= std::min(end, head + 1); ++x) pixel(x, y, white);
    }
    canvas = matrix->SwapOnVSync(canvas);
}

void SportsDisplay::invalidateCards(bool reset_layout) {
    competition_cards.clear();
    data_changed = true;
    if (reset_layout) {
        first_pass = true;
        leading_index = 3;
        for (int i = 0; i < 4; ++i) {
            competition_index[i] = i;
            x_init[i] = display_width;
        }
    }
}

namespace {
// Grow by columns so layouts have no fixed offscreen width limit.
class CardCanvas : public rgb_matrix::Canvas {
public:
    explicit CardCanvas(int height) : height_(height) {}
    int width() const override { return 1000000; }
    int height() const override { return height_; }
    void Clear() override { pixels.clear(); }
    void Fill(uint8_t r, uint8_t g, uint8_t b) override {
        std::fill(pixels.begin(), pixels.end(), Display::Pixel{r, g, b});
    }
    void SetPixel(int x, int y, uint8_t r, uint8_t g, uint8_t b) override {
        if (x < 0 || x >= width() || y < 0 || y >= height_) return;
        if (pixels.size() < static_cast<size_t>((x + 1) * height_))
            pixels.resize((x + 1) * height_, Display::Pixel{0, 0, 0});
        pixels[x * height_ + y] = {r, g, b};
    }
    std::vector<Display::Pixel> pixels;
private:
    int height_;
};
}

void SportsDisplay::drawCard(const Card& card, int x) {
    const int height = canvas->height();
    for (int col = std::max(0, -x); col < std::min(static_cast<int>(card.pixels.size()) / height, canvas->width() - x); ++col) {
        for (int y = 0; y < height; ++y) {
            const auto& p = card.pixels[col * height + y];
            canvas->SetPixel(x + col, y, p.r, p.g, p.b);
        }
    }
}

const SportsDisplay::Card& SportsDisplay::competitionCard(std::vector<Competition>& competitions, int index, const std::string& images_dir) {
    auto found = competition_cards.find(index);
    if (found == competition_cards.end()) {
        CardCanvas raster(canvas->height());
        render_target = &raster;
        if (competitions[index].sports_logo_comp) {
           static const std::map<std::string, std::string> league_labels{
               {"nfl", "NFL"}, {"college-football", "FB"},
               {"nba", "NBA"}, {"mens-college-basketball", "MBB"},
               {"mlb", "MLB"}, {"college-baseball", "BASE"},
               {"womens-college-volleyball", "W-VB"}, {"mens-college-volleyball", "M-VB"}
           };
           const auto& competition = competitions[index];
           const auto label = league_labels.find(competition.league);
           const auto& text = label == league_labels.end() ? competition.sport : label->second;
           const bool pro_league = competition.league == "nfl" || competition.league == "nba" || competition.league == "mlb";
           max_display_x = 0;
           if (label != league_labels.end()) {
               const auto logo = pro_league ? competition.league : "sport-dividers/" + competition.league;
               drawImageCentered(images_dir + logo + ".bmp", 0, 0, 31);
           }
           if (max_display_x == 0)
               draw_text(game_font, text, 0, 19, rgb_matrix::Color(188, 220, 250));
           competitions[index].game_display_width = max_display_x;
        } else if (competitions[index].sport == "baseball") {
           draw_baseball(competitions[index], 0, images_dir);
        } else if (competitions[index].sport == "basketball") {
           draw_basketball(competitions[index], 0, images_dir);
        } else if (competitions[index].sport == "volleyball") {
           draw_volleyball(competitions[index], 0, images_dir);
        } else if (competitions[index].sport == "football") {
           draw_football(competitions[index], 0, images_dir);
        }

        render_target = nullptr;
        Card card;
        card.width = std::max({1, competitions[index].game_display_width,
                               static_cast<int>(raster.pixels.size()) / canvas->height()});
        raster.pixels.resize(std::max(raster.pixels.size(), static_cast<size_t>(card.width * canvas->height())), Display::Pixel{0, 0, 0});
        card.pixels = std::move(raster.pixels);
        found = competition_cards.emplace(index, std::move(card)).first;
    }
    competitions[index].game_display_width = found->second.width;
    return found->second;
}

const SportsDisplay::Card& SportsDisplay::rankingCard(std::vector<Team>& rankings, int index, const std::string& images_dir) {
    auto found = ranking_cards.find(index);
    if (found == ranking_cards.end()) {
        CardCanvas raster(canvas->height());
        render_target = &raster;
        if (rankings[index].sports_logo_rank) {
           max_display_x = -999;
           std::ostringstream oss1("");
           oss1 << images_dir << rankings[index].league << ".bmp";
           drawImageCentered(oss1.str(), 0, 0, 32);
           rankings[index].game_display_width = max_display_x;
        } else {
           draw_ranking(rankings[index], 0, images_dir);
        }

        render_target = nullptr;
        Card card;
        card.width = std::max(1, rankings[index].game_display_width);
        raster.pixels.resize(std::max(raster.pixels.size(), static_cast<size_t>(card.width * canvas->height())), Display::Pixel{0, 0, 0});
        card.pixels = std::move(raster.pixels);
        found = ranking_cards.emplace(index, std::move(card)).first;
    }
    rankings[index].game_display_width = found->second.width;
    return found->second;
}

void SportsDisplay::draw(std::vector<Competition>& competitions, const std::string& images_dir, int scroll_pixels) {

    if (competitions.empty()) return;
    for (int& index : competition_index) index %= competitions.size();

    // Number of Competitions to Draw
    num_comp_display = std::min(int(competitions.size()), 4);

//    // Draw Touchdown
//    draw_touchdown(images_dir);

    if (scroll_display) {
        // Clear the Canvas for Update
        canvas->Clear();

        // Rebuild every visible slot before laying them out: live updates can
        // widen scores or situation text while the ticker is already moving.
        for (int i = 0; i < 4; ++i) {
            if (first_pass) competition_index[i] %= num_comp_display;
            competitionCard(competitions, competition_index[i], images_dir);
        }
        if (first_pass) {
            for (int i = 1; i < 4; ++i)
                x_init[i] = x_init[i - 1] + competitions[competition_index[i - 1]].game_display_width + competition_space;
        } else if (data_changed) {
            // Slot numbers rotate after wrapping. Preserve the leftmost card's
            // position and reflow its successors in their actual screen order.
            std::vector<int> order{0, 1, 2, 3};
            std::sort(order.begin(), order.end(), [&](int a, int b) { return x_init[a] < x_init[b]; });
            for (size_t i = 1; i < order.size(); ++i) {
                const int previous = order[i - 1], current = order[i];
                x_init[current] = x_init[previous] + competitions[competition_index[previous]].game_display_width + competition_space;
            }
        }
        for (int i = 0; i < 4; ++i)
            drawCard(competitionCard(competitions, competition_index[i], images_dir), x_init[i]);

        // Advance all slots together. Handle every wrap even when a slow frame
        // requires multiple pixels, without presenting intermediate frames.
        for (int step = 0; step < scroll_pixels; ++step) {
            for (int& x : x_init) --x;
            for (int i = 0; i < 4; ++i) {
                if (x_init[i] <= -competitions[competition_index[i]].game_display_width) {
                    competition_index[i] = (competition_index[leading_index] + 1) % competitions.size();
                    leading_index = i;
                    competitionCard(competitions, competition_index[i], images_dir);
                    update_x_offset(competitions, i);
                }
            }
        }

        canvas = matrix->SwapOnVSync(canvas);
    } else {

        auto now = std::chrono::steady_clock::now();
        const bool rotate = first_pass || now - last_index_update >= std::chrono::seconds(10);
        if (rotate || data_changed) {
           if (rotate) {
               last_index_update = now;
               competition_index[1] = (competition_index[1] + 1) % competitions.size();
           }
           canvas->Clear();
           for (size_t skipped = 0; skipped < competitions.size() && competitions[competition_index[1]].sports_logo_comp; ++skipped)
               competition_index[1] = (competition_index[1] + 1) % competitions.size();

           const auto& selected = competitions[competition_index[1]];
           if (selected.sport == "volleyball" && !selected.sports_logo_comp) {
              const auto& card = competitionCard(competitions, competition_index[1], images_dir);
              drawCard(card, std::max(0, (canvas->width() - card.width) / 2));
           } else if (selected.sport == "baseball" && !selected.sports_logo_comp) {
              draw_baseball(competitions[competition_index[1]], 0, images_dir);
           } else if (selected.sport == "football" && !selected.sports_logo_comp) {
              drawCenteredFootball(competitions[competition_index[1]], images_dir);
           }

           canvas = matrix->SwapOnVSync(canvas);
        }
    }

    // Reset the First Pass Flag
    first_pass = false;
    data_changed = false;
}


void SportsDisplay::render_rankings(std::vector<Team>& rankings, const std::string& images_dir, int scroll_pixels) {
    if (rankings.empty()) return;
    for (int& index : rank_index) index %= rankings.size();
    // Number of Ranks to Draw
    num_rank_display = std::min(int(rankings.size()), 4);

    // Clear the Canvas for Update
    canvas->Clear();

    // Draw the Rankings
    for (int i=0; i<4; i++) {
       // Initialize Competition Indices
       if (first_pass) {
           rank_index[i] = (rank_index[i]) % num_rank_display;
       }

       if (first_pass && i > 0)
           x_init[i] = x_init[i-1] + rankings[rank_index[i-1]].game_display_width + rank_space;
       const auto& card = rankingCard(rankings, rank_index[i], images_dir);
       drawCard(card, x_init[i]);

    }
    for (int step = 0; step < scroll_pixels; ++step) {
        for (int& x : x_init) --x;
        for (int i = 0; i < 4; ++i) {
            if (x_init[i] <= -rankings[rank_index[i]].game_display_width) {
                rank_index[i] = (rank_index[leading_index] + 1) % rankings.size();
                leading_index = i;
                rankingCard(rankings, rank_index[i], images_dir);
                update_x_offset(rankings, i);
            }
        }
    }

    canvas = matrix->SwapOnVSync(canvas);

    // Reset the First Pass Flag
    first_pass = false;
}
