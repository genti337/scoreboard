#ifndef COUNTDOWN_DISPLAY_H
#define COUNTDOWN_DISPLAY_H

// Keep assert.h declarations global before ImageMagick 6 includes its headers.
#include <cassert>
#include <string>
#include <sstream>
#include <map>
#include <iostream>
#include <chrono>
#include <ctime>

#include "led-matrix.h"
#include "graphics.h"
#include <Magick++.h>

#include "Display.hh"

struct Countdown {
    int days;
    int hours;
    int minutes;
    int seconds;
};

struct FootballCountdownMatchup {
    std::string away, home, kickoff, odds;
    bool neutral = false;
    int away_rank = 0, home_rank = 0;
    std::string away_record, home_record;
    std::string away_color, away_alt_color, home_color, home_alt_color;
};

class CountdownDisplay : public Display {
public:
    CountdownDisplay(int rows, int cols, int chain_length, const std::string& hardware_mapping, bool active);
    ~CountdownDisplay();

    void DrawCanvas(rgb_matrix::FrameCanvas* src, rgb_matrix::FrameCanvas* dst, int offset_x, int offset_y);
    Countdown time_until(int month, int day, int hour, int minute);
    static Countdown time_until(std::time_t target_time, std::time_t now_time);
    void render(int month, int day, int hour, int minute, std::string event, std::time_t target_time = 0);
    void set_sport(std::string ext_sport, std::string ext_league, std::string ext_team);
    void set_matchup(FootballCountdownMatchup details);

private:
    void draw_matchup(std::time_t now, std::time_t target_time);
    rgb_matrix::Font countdown_font;
    rgb_matrix::Font small_font;

    int max_display_x;

    Countdown time_until_event;

    std::map<std::string, std::string> images_map;
    std::string sport;
    std::string league;
    std::string team;
    FootballCountdownMatchup matchup;
    std::chrono::steady_clock::time_point matchup_started;
};

#endif
