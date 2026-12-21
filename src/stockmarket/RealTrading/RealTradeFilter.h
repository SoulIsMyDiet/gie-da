#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <vector>

/**
 * Filtr rzeczywistych transakcji zapisany w bazie (Backend: dane).
 */
struct RealTradeFilter {
    std::uint64_t id = 0;
    std::string name;
    bool active = false;
    int maxSignalAgeSeconds = 300;
    // Kwota w PLN jako tekst, aby nie tracić dokładności zapisu dziesiętnego.
    std::string defaultAmountPln = "10";
    // Kryteria w formacie widoku „Transakcje”: klucz kolumny -> wartości.
    std::map<std::string, std::vector<std::string>> criteria;
};
