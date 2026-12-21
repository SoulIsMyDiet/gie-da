#include "AmountParser.h"

#include <algorithm>
#include <charconv>
#include <system_error>

bool AmountParser::normalizePln(
    const std::string& text, std::string& normalized) {
    std::string value = text;
    std::replace(value.begin(), value.end(), ',', '.');
    const std::size_t dot = value.find('.');
    const std::size_t decimals =
        dot == std::string::npos ? 0 : value.size() - dot - 1;
    const bool shapeOk = !value.empty() && decimals <= 2 &&
        value.find('.', dot == std::string::npos ? 0 : dot + 1) ==
            std::string::npos &&
        std::all_of(value.begin(), value.end(), [](char character) {
            return (character >= '0' && character <= '9') || character == '.';
        }) &&
        value != ".";
    if (!shapeOk) {
        return false;
    }
    double amount = 0.0;
    const auto result =
        std::from_chars(value.data(), value.data() + value.size(), amount);
    if (result.ec != std::errc{} || amount < 0.01 || amount > 1000000.0) {
        return false;
    }
    normalized = value;
    return true;
}
