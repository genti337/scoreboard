#ifndef SPORTS_DISPLAY_H
#define SPORTS_DISPLAY_H

#include <string>
#include <sstream>
#include <map>
#include <chrono>

#include "led-matrix.h"
#include "graphics.h"
#include "../include/Display.hh"
#include "../include/Competition.hh"
#include "ScoringCelebrations.hh"
#include <Magick++.h>

class SportsDisplay : public Display {
public:
    SportsDisplay(int rows, int cols, int chain_length, const std::string& hardware_mapping, bool active, bool scrolling);
    ~SportsDisplay();

    void set_sport(const std::string& ext_sport, const std::string& ext_league);
    void update_x_offset(const std::vector<Competition>& competitions, int index);
    void update_x_offset(const std::vector<Team>& rankings, int index);
    std::string format_quarter_time(const std::string& shortDetail);
    bool determinePossessionDirection(int yardLine,
                                      const std::string& possessionText,
                                      const std::string& possessionTeamAbbrev);
    void draw_baseball(Competition& competition, int x_init, const std::string& images_dir);
    void draw_basketball(Competition& competition, int x_init, const std::string& images_dir);
    void draw_volleyball(Competition& competition, int x_init, const std::string& images_dir);
    void draw_football(Competition& competition, int x_init, const std::string& images_dir);
    void draw_football2(Competition& competition, int x_init, const std::string& images_dir);
    void drawCelebration(const ScoringCelebration& event, const std::string& images_dir,
                         long long elapsed_ms = 0, long long duration_ms = 30000);
    void draw_ranking(Team& ranking, int x_init, const std::string& images_dir);
    void DrawCanvas(rgb_matrix::FrameCanvas* src, rgb_matrix::FrameCanvas* dst, int offset_x, int offset_y);
    void draw(std::vector<Competition>& competitions, const std::string& images_dir, int scroll_pixels = 1);
    void invalidateCards(bool reset_layout = false);
    void drawMessage(const std::string& message);
    struct Music {
        std::string artist, album, cover;
        int position = -1, duration = -1;
    };
    void drawMatchup(Competition& game, const std::string& images_dir, int volume,
                     int away_timeouts = -1, int home_timeouts = -1);
    void drawMusic(const Music& music, const std::string& title, const std::string& state,
                   int overlay_volume, long long elapsed_ms);
    void drawNowPlaying(const std::string& title, const std::string& detail,
                        const std::string& state, int volume, double progress, long long elapsed_ms, const std::string& app_name = "", int remaining = -1);
    void render_rankings(std::vector<Team>& rankings, const std::string& images_dir, int scroll_pixels = 1);

private:
    void drawCenteredFootball(Competition& game, const std::string& images_dir);
    void drawFootballField(const Competition& competition, int x_offset, const std::string& images_dir);
    void drawFootballLayout(Competition& game, int x, const std::string& images_dir, int logo_limit);
    void drawLogoSlot(const Bitmap& logo, int slot, int width);
    std::string last_cover;
    std::vector<Display::Pixel> cover_pixels;
    rgb_matrix::Color music_accent{255, 78, 112};
    struct Card {
        int width = 0;
        std::vector<Display::Pixel> pixels;
    };
    std::map<int, Card> competition_cards;
    std::map<int, Card> ranking_cards;
    std::map<std::string, bool> team_logo_overrides;
    std::string teamLogoPath(const std::string& images_dir, const std::string& league, const Team& team);
    void drawCard(const Card& card, int x);
    const Card& competitionCard(std::vector<Competition>& competitions, int index, const std::string& images_dir);
    const Card& rankingCard(std::vector<Team>& rankings, int index, const std::string& images_dir);
    struct Pixel {
        uint8_t r, g, b;
    };

    rgb_matrix::Font abbr_font;
    rgb_matrix::Font score_font;
    rgb_matrix::Font game_font;
    rgb_matrix::Color textColor;
    rgb_matrix::Color bg_color;
    std::string currentText;
    std::string sport;
    std::string league;
    std::map<std::string, int> game_display_width;

    int x_init[4];
    int competition_index[4];
    int competition_space;
    int rank_space;
    int leading_index;
    int rank_index[4];

    int num_comp_display;
    int num_rank_display;

    bool scroll_display;
    bool data_changed = true;
};

#endif
