#include "RealTradeFilterCodec.h"

#include <charconv>
#include <cstdint>
#include <system_error>

namespace {

/**
 * Zwraca wartość cyfry szesnastkowej albo -1 dla znaku spoza zakresu.
 */
int hexValue(char character) {
    if (character >= '0' && character <= '9') {
        return character - '0';
    }
    if (character >= 'a' && character <= 'f') {
        return character - 'a' + 10;
    }
    if (character >= 'A' && character <= 'F') {
        return character - 'A' + 10;
    }
    return -1;
}

/**
 * Dekoduje tekst zakodowany procentowo (UTF-8) przez API.
 * @return false, jeśli kodowanie jest uszkodzone.
 */
bool decodePercent(std::string_view encoded, std::string& decoded) {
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

/**
 * Dzieli tekst po znaku, zachowując puste fragmenty.
 */
std::vector<std::string_view> splitKeepingEmpty(
    std::string_view text, char separator) {
    std::vector<std::string_view> parts;
    std::size_t start = 0;
    while (true) {
        const std::size_t position = text.find(separator, start);
        if (position == std::string_view::npos) {
            parts.push_back(text.substr(start));
            return parts;
        }
        parts.push_back(text.substr(start, position - start));
        start = position + 1;
    }
}

/**
 * Dopisuje tekst jako literał JSON (z ucieczką znaków specjalnych).
 */
void appendJsonString(std::string& json, const std::string& text) {
    json.push_back('"');
    for (const char character : text) {
        const auto code = static_cast<unsigned char>(character);
        if (character == '"' || character == '\\') {
            json.push_back('\\');
            json.push_back(character);
        } else if (code < 0x20) {
            static constexpr char digits[] = "0123456789abcdef";
            json += "\\u00";
            json.push_back(digits[code >> 4]);
            json.push_back(digits[code & 0x0F]);
        } else {
            json.push_back(character);
        }
    }
    json.push_back('"');
}

/**
 * Dopisuje punkt kodowy Unicode jako UTF-8.
 */
void appendUtf8(std::string& text, std::uint32_t codePoint) {
    if (codePoint < 0x80) {
        text.push_back(static_cast<char>(codePoint));
    } else if (codePoint < 0x800) {
        text.push_back(static_cast<char>(0xC0 | (codePoint >> 6)));
        text.push_back(static_cast<char>(0x80 | (codePoint & 0x3F)));
    } else if (codePoint < 0x10000) {
        text.push_back(static_cast<char>(0xE0 | (codePoint >> 12)));
        text.push_back(static_cast<char>(0x80 | ((codePoint >> 6) & 0x3F)));
        text.push_back(static_cast<char>(0x80 | (codePoint & 0x3F)));
    } else {
        text.push_back(static_cast<char>(0xF0 | (codePoint >> 18)));
        text.push_back(static_cast<char>(0x80 | ((codePoint >> 12) & 0x3F)));
        text.push_back(static_cast<char>(0x80 | ((codePoint >> 6) & 0x3F)));
        text.push_back(static_cast<char>(0x80 | (codePoint & 0x3F)));
    }
}

/**
 * Odczytuje 4 cyfry szesnastkowe sekwencji \uXXXX.
 */
bool readHex4(std::string_view text, std::size_t position, std::uint32_t& value) {
    if (position + 4 > text.size()) {
        return false;
    }
    value = 0;
    for (std::size_t index = 0; index < 4; ++index) {
        const int digit = hexValue(text[position + index]);
        if (digit < 0) {
            return false;
        }
        value = (value << 4) | static_cast<std::uint32_t>(digit);
    }
    return true;
}

} // namespace

bool RealTradeFilterCodec::parseFilterTable(
    std::string_view text,
    std::vector<RealTradeFilter>& filters,
    std::string& error) {
    std::vector<RealTradeFilter> parsed;
    for (std::string_view line : splitKeepingEmpty(text, '\n')) {
        if (!line.empty() && line.back() == '\r') {
            line.remove_suffix(1);
        }
        if (line.empty()) {
            continue;
        }
        const std::vector<std::string_view> fields =
            splitKeepingEmpty(line, '\t');
        if (fields.size() != 6) {
            error = "Lokalne API zwróciło nieprawidłową tabelę filtrów.";
            return false;
        }
        RealTradeFilter filter;
        std::uint64_t id = 0;
        int maxAge = 0;
        const auto idResult = std::from_chars(
            fields[0].data(), fields[0].data() + fields[0].size(), id);
        const auto ageResult = std::from_chars(
            fields[2].data(), fields[2].data() + fields[2].size(), maxAge);
        if (idResult.ec != std::errc{} || id == 0 ||
            ageResult.ec != std::errc{} ||
            (fields[1] != "0" && fields[1] != "1") ||
            !decodePercent(fields[4], filter.name)) {
            error = "Lokalne API zwróciło uszkodzony wiersz filtra.";
            return false;
        }
        filter.id = id;
        filter.active = fields[1] == "1";
        filter.maxSignalAgeSeconds = maxAge;
        filter.defaultAmountPln = std::string(fields[3]);
        for (const std::string_view entry : splitKeepingEmpty(fields[5], ';')) {
            if (entry.empty()) {
                continue;
            }
            const std::size_t equals = entry.find('=');
            std::string column;
            if (equals == std::string_view::npos ||
                !decodePercent(entry.substr(0, equals), column)) {
                error = "Lokalne API zwróciło uszkodzone kryteria filtra.";
                return false;
            }
            std::vector<std::string> values;
            for (const std::string_view rawValue :
                 splitKeepingEmpty(entry.substr(equals + 1), '|')) {
                std::string value;
                if (!decodePercent(rawValue, value)) {
                    error = "Lokalne API zwróciło uszkodzone kryteria filtra.";
                    return false;
                }
                values.push_back(std::move(value));
            }
            filter.criteria[column] = std::move(values);
        }
        parsed.push_back(std::move(filter));
    }
    filters = std::move(parsed);
    return true;
}

std::string RealTradeFilterCodec::buildFilterJson(
    const RealTradeFilter& filter) {
    std::string json = "{\"name\":";
    appendJsonString(json, filter.name);
    json += ",\"filters\":{";
    bool firstColumn = true;
    for (const auto& [column, values] : filter.criteria) {
        if (!firstColumn) {
            json.push_back(',');
        }
        firstColumn = false;
        appendJsonString(json, column);
        json += ":[";
        for (std::size_t index = 0; index < values.size(); ++index) {
            if (index > 0) {
                json.push_back(',');
            }
            appendJsonString(json, values[index]);
        }
        json.push_back(']');
    }
    json += "},\"max_signal_age_seconds\":" +
        std::to_string(filter.maxSignalAgeSeconds) +
        ",\"default_amount_pln\":";
    appendJsonString(json, filter.defaultAmountPln);
    json.push_back('}');
    return json;
}

std::string RealTradeFilterCodec::extractErrorDetail(
    std::string_view responseBody) {
    const std::size_t key = responseBody.find("\"detail\"");
    if (key == std::string_view::npos) {
        return {};
    }
    std::size_t position = responseBody.find(':', key);
    if (position == std::string_view::npos) {
        return {};
    }
    ++position;
    while (position < responseBody.size() && responseBody[position] == ' ') {
        ++position;
    }
    // Błędy walidacji pydantic mają postać tablicy – nie próbujemy ich czytać.
    if (position >= responseBody.size() || responseBody[position] != '"') {
        return {};
    }
    std::string detail;
    for (++position; position < responseBody.size(); ++position) {
        const char character = responseBody[position];
        if (character == '"') {
            return detail;
        }
        if (character != '\\') {
            detail.push_back(character);
            continue;
        }
        if (++position >= responseBody.size()) {
            break;
        }
        const char escaped = responseBody[position];
        if (escaped == 'n') {
            detail.push_back('\n');
        } else if (escaped == 't') {
            detail.push_back('\t');
        } else if (escaped != 'u') {
            detail.push_back(escaped);
        } else {
            std::uint32_t codePoint = 0;
            if (!readHex4(responseBody, position + 1, codePoint)) {
                return {};
            }
            position += 4;
            const bool highSurrogate = codePoint >= 0xD800 && codePoint <= 0xDBFF;
            std::uint32_t low = 0;
            if (highSurrogate &&
                position + 6 < responseBody.size() &&
                responseBody[position + 1] == '\\' &&
                responseBody[position + 2] == 'u' &&
                readHex4(responseBody, position + 3, low) &&
                low >= 0xDC00 && low <= 0xDFFF) {
                codePoint = 0x10000 + ((codePoint - 0xD800) << 10) + (low - 0xDC00);
                position += 6;
            }
            appendUtf8(detail, codePoint);
        }
    }
    return {};
}

std::string RealTradeFilterCodec::describeCriteria(
    const RealTradeFilter& filter) {
    std::string description;
    for (const auto& [column, values] : filter.criteria) {
        if (!description.empty()) {
            description += "; ";
        }
        description += column + ": ";
        for (std::size_t index = 0; index < values.size(); ++index) {
            description += (index > 0 ? ", " : "") + values[index];
        }
    }
    return description;
}
