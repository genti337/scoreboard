#include "../include/FetchData.hh"
#include <iostream>
#include <sstream>

FetchData::FetchData(const std::string url) {
    api_url = url;

    curl_global_init(CURL_GLOBAL_DEFAULT);
}

FetchData::~FetchData() {
    curl_global_cleanup();
}

size_t FetchData::writeCallback(void* contents, size_t size, size_t nmemb, std::string* output) {
    constexpr size_t limit = 16 * 1024 * 1024;
    if (size && nmemb > (limit - output->size()) / size) return 0;
    size_t totalSize = size * nmemb;
    output->append(static_cast<char*>(contents), totalSize);
    return totalSize;
}

std::string FetchData::fetch() {

    // Forecast links come from JSON. Never follow them to arbitrary origins.
    static constexpr const char* origins[] = {
        "https://api.weather.gov/", "https://api.open-meteo.com/",
        "https://site.api.espn.com/", "https://nominatim.openstreetmap.org/",
        "https://ipwho.is/"
    };
    bool allowed = false;
    for (const auto* origin : origins)
        if (api_url.rfind(origin, 0) == 0) allowed = true;
    if (!allowed) return {};

    CURL* curl = curl_easy_init();

    std::string response;

    if (!curl) {

        std::cerr << "Failed to initialize CURL\n";

        return "";

    }

    curl_easy_setopt(curl, CURLOPT_URL, api_url.c_str());

    curl_easy_setopt(curl, CURLOPT_USERAGENT, "Scoreboard/1.0 (local LED weather and sports display)");

    // Keep automatic redirects disabled to enforce the origin list.
    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 5L);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, 20L);
    curl_easy_setopt(curl, CURLOPT_FAILONERROR, 1L);

    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, FetchData::writeCallback);

    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &response);

    CURLcode res = curl_easy_perform(curl);

    if (res != CURLE_OK) {

        std::cerr << "CURL error: "

                  << curl_easy_strerror(res)

                  << "\n";

    }

    long status = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &status);
    curl_easy_cleanup(curl);
    if (res != CURLE_OK || status != 200) return {};

    return response;

}
