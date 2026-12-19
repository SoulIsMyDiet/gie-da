#include "TransactionDetailsParser.h"

#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <utility>

namespace {

// Backend
/**
 * Zamienia znak szesnastkowy na liczbę.
 * @return Wartość 0-15 albo -1 dla niepoprawnego znaku.
 */
int hexValue(char character) {
    if (character >= '0' && character <= '9') {
        return character - '0';
    }
    if (character >= 'A' && character <= 'F') {
        return character - 'A' + 10;
    }
    if (character >= 'a' && character <= 'f') {
        return character - 'a' + 10;
    }
    return -1;
}

/**
 * Dzieli linię na pola i dekoduje każde z nich.
 * @param line Linia TSV.
 * @param fields Otrzymuje zdekodowane pola (liczba pól jest dowolna).
 * @return false, gdy któreś pole ma niepoprawne kodowanie procentowe.
 */
bool splitDecodedLine(std::string_view line, std::vector<std::string>& fields) {
    fields.clear();
    std::size_t start = 0;
    while (true) {
        const std::size_t tab = line.find('\t', start);
        const std::size_t end = tab == std::string_view::npos ? line.size() : tab;
        std::string decoded;
        if (!TransactionDetailsParser::decodePercent(
                line.substr(start, end - start), decoded)) {
            return false;
        }
        fields.push_back(std::move(decoded));
        if (tab == std::string_view::npos) {
            return true;
        }
        start = tab + 1;
    }
}

/**
 * Odczytuje skończoną liczbę z tekstu (niezależnie od ustawień regionalnych
 * dla zapisu z kropką, jaki zwraca API).
 */
bool parseNumber(const std::string& text, double& value) {
    if (text.empty()) {
        return false;
    }
    char* parsedEnd = nullptr;
    value = std::strtod(text.c_str(), &parsedEnd);
    return parsedEnd == text.c_str() + text.size() && std::isfinite(value);
}

/**
 * Odczytuje liczbę całkowitą ze znakiem.
 */
bool parseInteger(const std::string& text, std::int64_t& value) {
    if (text.empty() || text.size() > 18) {
        return false;
    }
    char* parsedEnd = nullptr;
    value = std::strtoll(text.c_str(), &parsedEnd, 10);
    return parsedEnd == text.c_str() + text.size();
}

/**
 * Wywołuje podaną funkcję dla każdej niepustej linii odpowiedzi.
 * @return false, gdy funkcja zgłosi błąd dla którejś linii.
 */
template <typename Handler>
bool forEachLine(std::string_view response, Handler handler) {
    std::size_t start = 0;
    while (start < response.size()) {
        const std::size_t newline = response.find('\n', start);
        const std::size_t end =
            newline == std::string_view::npos ? response.size() : newline;
        std::string_view line = response.substr(start, end - start);
        if (!line.empty() && line.back() == '\r') {
            line.remove_suffix(1);
        }
        if (!line.empty() && !handler(line)) {
            return false;
        }
        start = end + 1;
    }
    return true;
}

}  // namespace

bool TransactionDetailsParser::decodePercent(
    std::string_view encoded, std::string& decoded) {
    std::string result;
    result.reserve(encoded.size());
    for (std::size_t index = 0; index < encoded.size(); ++index) {
        if (encoded[index] != '%') {
            result.push_back(encoded[index]);
            continue;
        }
        if (index + 2 >= encoded.size()) {
            return false;
        }
        const int high = hexValue(encoded[index + 1]);
        const int low = hexValue(encoded[index + 2]);
        if (high < 0 || low < 0) {
            return false;
        }
        result.push_back(static_cast<char>((high << 4) | low));
        index += 2;
    }
    decoded = std::move(result);
    return true;
}

bool TransactionDetailsParser::parseDetails(
    std::string_view response, TransactionDetails& details, std::string& error) {
    TransactionDetails parsed;
    const bool linesOk = forEachLine(response, [&](std::string_view line) {
        std::vector<std::string> f;
        if (!splitDecodedLine(line, f) || f.empty()) {
            return false;
        }
        const std::string& tag = f[0];
        if (tag == "KV" && f.size() == 3) {
            parsed.values[f[1]] = f[2];
        } else if (tag == "SIB" && f.size() == 7) {
            parsed.siblings.push_back({f[1], f[2], f[3], f[4], f[5], f[6] == "1"});
        } else if (tag == "AI" && f.size() == 22) {
            TransactionAIDecision d;
            d.decisionId = f[1];
            d.transactionId = f[2];
            d.version = f[3];
            d.providerId = f[4];
            d.modelId = f[5];
            d.aiName = f[6];
            d.decision = f[7];
            d.points = f[8];
            d.mode = f[9];
            d.verifiedAtText = f[11];
            d.promptVersion = f[12];
            d.reason = f[13];
            d.afterTransactionMessage = f[14];
            d.fullResponse = f[15];
            d.openPrice = f[16];
            d.takeProfit = f[17];
            d.stopLoss = f[18];
            d.direction = f[19];
            d.transactionStatus = f[20];
            d.usedByThisTransaction = f[21] == "1";
            parsed.aiDecisions.push_back(std::move(d));
        } else if (tag == "VAR" && f.size() == 18) {
            parsed.variants.push_back({
                f[1], f[2], f[5], f[6], f[7], f[8], f[9], f[10], f[11],
                f[12], f[13], f[15], f[16], f[17]});
        } else if (tag == "ATT" && f.size() == 11) {
            parsed.attempts.push_back({
                f[1], f[2], f[3], f[4], f[5], f[6], f[7], f[8], f[9], f[10]});
        } else if (tag == "CND" && f.size() == 8) {
            TransactionCandle candle;
            std::int64_t epoch = 0;
            if (!parseInteger(f[1], epoch) || !parseNumber(f[2], candle.open) ||
                !parseNumber(f[3], candle.high) || !parseNumber(f[4], candle.low) ||
                !parseNumber(f[5], candle.close)) {
                return false;
            }
            candle.openEpochUtc = epoch;
            candle.bid = f[6];
            candle.ask = f[7];
            parsed.candles.push_back(std::move(candle));
        } else {
            return false;
        }
        return true;
    });
    if (!linesOk || parsed.values.empty()) {
        error = "Lokalne API zwróciło nieprawidłowe szczegóły transakcji.";
        return false;
    }
    details = std::move(parsed);
    return true;
}

bool TransactionDetailsParser::parseSignalTransactions(
    std::string_view response,
    std::vector<SignalTransactionLink>& links,
    std::string& error) {
    std::vector<SignalTransactionLink> parsed;
    const bool linesOk = forEachLine(response, [&](std::string_view line) {
        std::vector<std::string> f;
        if (!splitDecodedLine(line, f) || f.size() != 5 || f[0].empty()) {
            return false;
        }
        parsed.push_back({f[0], f[1], f[2], f[3], f[4]});
        return true;
    });
    if (!linesOk) {
        error = "Lokalne API zwróciło nieprawidłową listę transakcji sygnału.";
        return false;
    }
    links = std::move(parsed);
    return true;
}
