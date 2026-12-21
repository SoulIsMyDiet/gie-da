#include "RealTradeProposalCodec.h"

#include "TsvText.h"

#include <charconv>
#include <cmath>
#include <system_error>

namespace {

constexpr std::size_t proposalColumnCount = 18;

/**
 * Odczytuje liczbę całkowitą bez znaku z całego tekstu.
 */
template <typename Integer>
bool parseInteger(std::string_view text, Integer& value) {
    const char* end = text.data() + text.size();
    const auto result = std::from_chars(text.data(), end, value);
    return result.ec == std::errc() && result.ptr == end;
}

/**
 * Odczytuje dodatnią, skończoną liczbę zmiennoprzecinkową z całego tekstu.
 */
bool parsePositiveDouble(std::string_view text, double& value) {
    const char* end = text.data() + text.size();
    const auto result = std::from_chars(text.data(), end, value);
    return result.ec == std::errc() && result.ptr == end &&
           std::isfinite(value) && value > 0.0;
}

/**
 * Zamienia datę kalendarzową na liczbę dni od 1970 (algorytm Howarda Hinnanta).
 */
std::int64_t daysFromCivil(int year, int month, int day) {
    year -= month <= 2;
    const int era = (year >= 0 ? year : year - 399) / 400;
    const int yearOfEra = year - era * 400;
    const int dayOfYear =
        (153 * (month + (month > 2 ? -3 : 9)) + 2) / 5 + day - 1;
    const int dayOfEra =
        yearOfEra * 365 + yearOfEra / 4 - yearOfEra / 100 + dayOfYear;
    return static_cast<std::int64_t>(era) * 146097 + dayOfEra - 719468;
}

/**
 * Odczytuje stały odcinek cyfr z tekstu ISO.
 */
bool readDigits(std::string_view text, std::size_t start, std::size_t count, int& value) {
    if (start + count > text.size()) {
        return false;
    }
    return parseInteger(text.substr(start, count), value);
}

/**
 * Odczytuje i dekoduje jedną kolumnę tekstową.
 */
bool readText(std::string_view cell, std::string& target) {
    return TsvText::decodePercent(cell, target);
}

/**
 * Buduje propozycję z jednego wiersza TSV.
 * @return Pusty tekst, gdy wiersz jest poprawny; w przeciwnym razie opis błędu.
 */
std::string parseRow(std::string_view row, RealTradeProposal& proposal) {
    const auto cells = TsvText::splitKeepingEmpty(row, '\t');
    if (cells.size() != proposalColumnCount) {
        return "Wiersz propozycji ma nieprawidłową liczbę kolumn.";
    }
    if (!parseInteger(cells[0], proposal.id) || proposal.id == 0 ||
        !parseInteger(cells[1], proposal.signalId) ||
        !parseInteger(cells[2], proposal.transactionId) ||
        !parseInteger(cells[3], proposal.filterId)) {
        return "Propozycja ma nieprawidłowy identyfikator.";
    }
    if (cells[4] == "long") {
        proposal.direction = TradeDirection::Long;
    } else if (cells[4] == "short") {
        proposal.direction = TradeDirection::Short;
    } else {
        return "Propozycja ma nieznany kierunek.";
    }
    if (!parsePositiveDouble(cells[5], proposal.simulatedEntryPrice) ||
        !parsePositiveDouble(cells[6], proposal.simulatedTakeProfit) ||
        !parsePositiveDouble(cells[7], proposal.simulatedStopLoss) ||
        !parsePositiveDouble(cells[8], proposal.takeProfitDistance) ||
        !parsePositiveDouble(cells[9], proposal.stopLossDistance)) {
        return "Propozycja ma nieprawidłowe ceny lub odległości TP/SL.";
    }
    proposal.amountPln = std::string(cells[10]);
    if (!RealTradeProposalCodec::parseUtcTimestamp(
            cells[11], proposal.expiresAtUtcMs)) {
        return "Propozycja ma nieprawidłowy czas wygaśnięcia.";
    }
    proposal.signalDatetime = std::string(cells[12]);
    if (!readText(cells[13], proposal.product) || proposal.product.empty() ||
        !readText(cells[14], proposal.algorithmName) ||
        !readText(cells[15], proposal.aiName) ||
        !readText(cells[16], proposal.aiDecision) ||
        !readText(cells[17], proposal.promptVersion)) {
        return "Propozycja ma uszkodzone kodowanie tekstu.";
    }
    return {};
}

} // namespace

bool RealTradeProposalCodec::parseUtcTimestamp(
    std::string_view isoText, std::int64_t& epochMs) {
    int year = 0, month = 0, day = 0, hour = 0, minute = 0, second = 0;
    if (isoText.size() < 19 || (isoText[10] != 'T' && isoText[10] != ' ') ||
        isoText[4] != '-' || isoText[7] != '-' || isoText[13] != ':' ||
        isoText[16] != ':' || !readDigits(isoText, 0, 4, year) ||
        !readDigits(isoText, 5, 2, month) || !readDigits(isoText, 8, 2, day) ||
        !readDigits(isoText, 11, 2, hour) ||
        !readDigits(isoText, 14, 2, minute) ||
        !readDigits(isoText, 17, 2, second)) {
        return false;
    }
    if (month < 1 || month > 12 || day < 1 || day > 31 || hour > 23 ||
        minute > 59 || second > 60) {
        return false;
    }
    int milliseconds = 0;
    if (isoText.size() > 19) {
        if (isoText[19] != '.' || isoText.size() < 21) {
            return false;
        }
        // Do milisekund bierzemy maksymalnie trzy pierwsze cyfry ułamka.
        std::string fraction(isoText.substr(20, 3));
        for (const char digit : fraction) {
            if (digit < '0' || digit > '9') {
                return false;
            }
        }
        while (fraction.size() < 3) {
            fraction.push_back('0');
        }
        milliseconds = std::stoi(fraction);
    }
    const std::int64_t seconds =
        daysFromCivil(year, month, day) * 86400 + hour * 3600 + minute * 60 +
        second;
    epochMs = seconds * 1000 + milliseconds;
    return true;
}

bool RealTradeProposalCodec::parseProposalTable(
    std::string_view text,
    std::vector<RealTradeProposal>& proposals,
    std::string& error) {
    proposals.clear();
    error.clear();
    for (const std::string_view line : TsvText::splitKeepingEmpty(text, '\n')) {
        std::string_view row = line;
        if (!row.empty() && row.back() == '\r') {
            row.remove_suffix(1);
        }
        if (row.empty()) {
            continue;
        }
        RealTradeProposal proposal;
        const std::string rowError = parseRow(row, proposal);
        if (rowError.empty()) {
            proposals.push_back(std::move(proposal));
        } else if (error.empty()) {
            error = rowError;
        }
    }
    return error.empty();
}
