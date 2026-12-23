#include "ComparisonCodec.h"

#include "TsvText.h"

namespace {

// Indeksy kolumn tekstowych kodowanych procentowo (zgodnie z comparison.py).
constexpr std::array<std::size_t, 6> textColumns{{3, 4, 5, 6, 14, 29}};

/**
 * Sprawdza, czy kolumna zawiera tekst kodowany procentowo.
 */
bool isTextColumn(std::size_t index) {
    for (const std::size_t column : textColumns) {
        if (column == index) {
            return true;
        }
    }
    return false;
}

/**
 * Koduje tekst procentowo (zachowuje tylko znaki bezpieczne).
 */
std::string encodeQueryValue(const std::string& value) {
    static constexpr char digits[] = "0123456789ABCDEF";
    std::string encoded;
    for (const unsigned char character : value) {
        const bool safe = (character >= '0' && character <= '9') ||
            (character >= 'A' && character <= 'Z') ||
            (character >= 'a' && character <= 'z') || character == '-' ||
            character == '_' || character == '.' || character == '~';
        if (safe) {
            encoded += static_cast<char>(character);
        } else {
            encoded += '%';
            encoded += digits[character >> 4];
            encoded += digits[character & 0x0F];
        }
    }
    return encoded;
}

} // namespace

bool ComparisonCodec::parse(
    std::string_view text, ComparisonTable& table, std::string& error) {
    table = ComparisonTable{};
    bool summaryRead = false;
    for (std::string_view line : TsvText::splitKeepingEmpty(text, '\n')) {
        if (!line.empty() && line.back() == '\r') {
            line.remove_suffix(1);
        }
        if (line.empty()) {
            continue;
        }
        const auto cells = TsvText::splitKeepingEmpty(line, '\t');
        if (!summaryRead) {
            if (cells.size() != ComparisonSummary::fieldCount) {
                error = "Nieprawidłowe podsumowanie zestawienia.";
                return false;
            }
            for (std::size_t index = 0; index < cells.size(); ++index) {
                table.summary.fields[index] = std::string(cells[index]);
            }
            summaryRead = true;
            continue;
        }
        if (cells.size() != ComparisonRow::columnCount) {
            error = "Nieprawidłowy wiersz zestawienia.";
            return false;
        }
        ComparisonRow row;
        for (std::size_t index = 0; index < cells.size(); ++index) {
            if (isTextColumn(index)) {
                if (!TsvText::decodePercent(cells[index], row.cells[index])) {
                    error = "Nieprawidłowo zakodowany tekst w zestawieniu.";
                    return false;
                }
            } else {
                row.cells[index] = std::string(cells[index]);
            }
        }
        table.rows.push_back(row);
    }
    if (!summaryRead) {
        error = "Odpowiedź API nie zawiera podsumowania zestawienia.";
        return false;
    }
    return true;
}

std::string ComparisonCodec::buildQuery(const ComparisonFilters& filters) {
    const std::array<std::pair<const char*, const std::string*>, 9> items{{
        {"date_from", &filters.dateFrom}, {"date_to", &filters.dateTo},
        {"algorithm", &filters.algorithm}, {"product", &filters.product},
        {"direction", &filters.direction},
        {"environment", &filters.environment}, {"status", &filters.status},
        {"result", &filters.result},
        {"slippage_kind", &filters.slippageKind},
    }};
    std::string query;
    for (const auto& [name, value] : items) {
        if (value->empty()) {
            continue;
        }
        query += query.empty() ? '?' : '&';
        query += name;
        query += '=';
        query += encodeQueryValue(*value);
    }
    return "/api/real-trading/comparison/table" + query;
}
