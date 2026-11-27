#include "../include/CountdownDisplay.hh"
#include <algorithm>
#include <iomanip>
#include <unistd.h>
#include <iostream>

using namespace rgb_matrix;
using namespace Magick;

CountdownDisplay::CountdownDisplay(int rows, int cols, int chain_length, const std::string& hardware_mapping, bool active) :
    Display(rows, cols, chain_length, hardware_mapping, active) {

    // Load Countdown Timer Specific Font
    countdown_font.LoadFont("../rpi-rgb-led-matrix/fonts/7x14B.bdf");
    small_font.LoadFont("../rpi-rgb-led-matrix/fonts/5x7.bdf");

    // Images Map
    images_map["CampingLeft"] = "../images/tent.bmp";
    images_map["CampingRight"] = "../images/camp_fire.bmp";
    images_map["HalloweenLeft"] = "../images/pumpkin.bmp";
    images_map["HalloweenRight"] = "../images/headstone.bmp";
    images_map["ChristmasLeft"] = "../images/christmas_tree.bmp";
    images_map["ChristmasRight"] = "../images/christmas_stocking.bmp";
    images_map["EasterLeft"] = "../images/easter_rabbit.bmp";
    images_map["EasterRight"] = "../images/easter_egg.bmp";
}

CountdownDisplay::~CountdownDisplay() {
}

void CountdownDisplay::set_matchup(CountdownMatchup details) {
    matchup = std::move(details);
    matchup_started = std::chrono::steady_clock::now();
}

void CountdownDisplay::set_sport(std::string ext_sport, std::string ext_league, std::string ext_team) {
    sport = ext_sport;
    league = ext_league;
    team = ext_team;

    return;
}

Countdown CountdownDisplay::time_until(int month, int day, int hour, int minute) {
    // Get current time
    std::time_t now_time = std::time(nullptr);
    std::tm* now_tm = std::localtime(&now_time);

    // Build target time struct
    std::tm target_tm = *now_tm;
    target_tm.tm_mon  = month - 1;  // tm_mon is 0-based
    target_tm.tm_mday = day;
    target_tm.tm_hour = hour;
    target_tm.tm_min  = minute;
    target_tm.tm_sec  = 0;
    target_tm.tm_isdst = -1;

    return time_until(std::mktime(&target_tm), now_time);
}

Countdown CountdownDisplay::time_until(std::time_t target_time, std::time_t now_time) {
    auto delta = static_cast<long long>(std::difftime(target_time, now_time));
    if (delta < 0) {
        return {0, 0, 0, 0};  // Already passed
    }

    Countdown countdown;
    countdown.days    = delta / 86400;
    delta %= 86400;
    countdown.hours   = delta / 3600;
    delta %= 3600;
    countdown.minutes = delta / 60;
    countdown.seconds = delta % 60;

    return countdown;
}

void CountdownDisplay::draw_matchup(std::time_t now, std::time_t target_time) {
    const auto white = rgb_matrix::Color(255, 255, 255);
    const auto blue = rgb_matrix::Color(155, 205, 255);
    const std::string base = "../images/" + league + "/";
    const auto away_logo = base + matchup.away + ".bmp";
    const auto home_logo = base + matchup.home + ".bmp";
    const int away_width = cachedImage(away_logo).width;
    const int home_width = cachedImage(home_logo).width;
    const int footer_left = away_width + 10;
    const int footer_right = canvas->width() - home_width - 10;
    drawImageCentered(away_logo, 4, 0, 31);
    drawImageCentered(home_logo, canvas->width() - home_width - 4, 0, 31);

    auto draw_team_details = [&](int rank, const std::string& record, int edge, bool align_right) {
        const auto rank_text = rank > 0 && rank < 99 ? "#" + std::to_string(rank) : std::string{};
        const int width = std::max(getTextWidth(small_font, rank_text), getTextWidth(small_font, record));
        if (!width) return 0;
        const int x = align_right ? edge - width : edge;
        if (!rank_text.empty()) center_text(small_font, rank_text, x, x + width, 12, blue);
        if (!record.empty()) center_text(small_font, record, x, x + width, rank_text.empty() ? 18 : 23, white);
        return width + 4;
    };
    const int left = footer_left + draw_team_details(matchup.away_rank, matchup.away_record, footer_left, false);
    const int right = footer_right - draw_team_details(matchup.home_rank, matchup.home_record, footer_right, true);
    const std::string separator = matchup.neutral ? " vs " : " @ ";
    const auto title = matchup.away + separator + matchup.home;
    const auto& title_font = getTextWidth(font, title) <= right - left ? font : small_font;
    const int title_x = left + (right - left - getTextWidth(title_font, title)) / 2;
    const int separator_x = title_x + getTextWidth(title_font, matchup.away);
    auto team_text_color = [&](const std::string& primary, const std::string& alternate) {
        const auto black = rgb_matrix::Color(0, 0, 0);
        const auto first = primary.empty() ? black : colorFromHex(primary);
        const auto second = alternate.empty() ? black : colorFromHex(alternate);
        const auto visible_color = [&](const rgb_matrix::Color& color) {
            return getBrightness(color) >= 25 &&
                std::max({color.r, color.g, color.b}) - std::min({color.r, color.g, color.b}) >= 24;
        };
        // Keep a readable team hue when the other option is white or gray.
        const bool first_has_hue = visible_color(first);
        const bool second_has_hue = visible_color(second);
        if (first_has_hue != second_has_hue) return first_has_hue ? first : second;
        const auto brighter = getBrightness(second) > getBrightness(first) ? second : first;
        return getBrightness(brighter) >= 25 ? brighter : white;
    };
    draw_text(title_font, matchup.away, title_x, 10, team_text_color(matchup.away_color, matchup.away_alt_color));
    draw_text(title_font, separator, separator_x, 10, white);
    draw_text(title_font, matchup.home, separator_x + getTextWidth(title_font, separator), 10,
              team_text_color(matchup.home_color, matchup.home_alt_color));
    if (now >= target_time) {
        const auto label = sport == "football" ? "KICKOFF" : sport == "basketball" ? "TIPOFF" :
                           sport == "baseball" ? "FIRST PITCH" : sport == "volleyball" ? "FIRST SERVE" : "GAME TIME";
        center_text(countdown_font, label, left, right, 24, blue);
    } else {
        const auto countdown = time_until(target_time, now);
        std::ostringstream timer;
        if (countdown.days) timer << countdown.days << "d ";
        timer << std::setfill('0') << std::setw(2) << countdown.hours << "h "
              << std::setw(2) << countdown.minutes << "m "
              << std::setw(2) << countdown.seconds << "s";
        const auto text = timer.str();
        const auto& timer_font = getTextWidth(countdown_font, text) <= right - left ? countdown_font : font;
        center_text(timer_font, text, left, right, 24, white);
    }

    const auto elapsed = std::chrono::duration_cast<std::chrono::seconds>(
        std::chrono::steady_clock::now() - matchup_started).count();
    const auto& detail = !matchup.odds.empty() && (elapsed / 8) % 2 ? matchup.odds : matchup.kickoff;
    const auto& detail_font = getTextWidth(small_font, detail) <= footer_right - footer_left ? small_font : Display::small_font;
    center_text(detail_font, detail, footer_left, footer_right, 32, blue);
}

void CountdownDisplay::render(int month, int day, int hour, int minute, std::string event, std::time_t target_time) {
    // Rest Maximum Display X
    max_display_x = 0;

    // Clear the Canvas for Update
    canvas->Clear();

    if (target_time && !matchup.away.empty() && !matchup.home.empty()) {
        draw_matchup(std::time(nullptr), target_time);
        canvas = matrix->SwapOnVSync(canvas);
        return;
    }

    //FIXME center_text(temp_font, text, 0, 5*64, 16);

    // Retrieve the Time Until the Event
    time_until_event = target_time ? time_until(target_time, std::time(nullptr)) : time_until(month, day, hour, minute);

    // Add Images
    if (images_map.find(event + "Left") != images_map.end()) {
        drawImage(images_map[event + "Left"], 0, 0);
    } else if (!sport.empty()) {
        drawImage("../images/" + sport + ".bmp", 0, 0);
    }

    if (images_map.find(event + "Right") != images_map.end()) {
        drawImage(images_map[event + "Right"], 288, 0);
    } else if (!sport.empty()) {
        drawImage("../images/" + league + "/" + team + ".bmp", 288, 0);
    }

    std::ostringstream oss("");
    oss << time_until_event.days << " Days "
        << time_until_event.hours << " Hrs "
        << time_until_event.minutes << " Min "
        << time_until_event.seconds << " Sec";
    std::ostringstream oss2("");
    oss2 << " until " << event << "!";

    //center_text(countdown_font, oss.str(), 0, canvas->width(), 16, rgb_matrix::Color(255, 255, 255));
    center_text(countdown_font, oss.str(), 32, 288, 12, rgb_matrix::Color(255, 255, 255));
    center_text(countdown_font, oss2.str(), 32, 288, 28, rgb_matrix::Color(255, 255, 255));

    // Update the Canvas
    canvas = matrix->SwapOnVSync(canvas);


    return;
}
