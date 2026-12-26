#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "CandleComparisonPage.h"
#include "ErrorLogger.h"
#include "../WindowScale.h"

#include <algorithm>
#include <array>
#include <iterator>
#include <limits>
#include <optional>
#include <string_view>
#include <utility>

namespace {

constexpr int previousPageButtonId = 1401;
constexpr int nextPageButtonId = 1402;
constexpr int sourceSelectorId = 1403;
constexpr int instrumentSelectorId = 1901;
constexpr int pageButtonWidth = 112;
constexpr int pageButtonHeight = 36;

struct DecimalParts {
    bool negative = false;
    std::string_view integer;
    std::string_view fraction;
};

/**
 * Sprawdza i normalizuje tekst liczby dziesiętnej z odpowiedzi API.
 */
std::optional<DecimalParts> parseDecimal(std::string_view value) {
    if (value.empty()) {
        return std::nullopt;
    }

    DecimalParts parts;
    if (value.front() == '-' || value.front() == '+') {
        parts.negative = value.front() == '-';
        value.remove_prefix(1);
    }
    if (value.empty()) {
        return std::nullopt;
    }

    const std::size_t decimalPoint = value.find('.');
    parts.integer = value.substr(0, decimalPoint);
    parts.fraction = decimalPoint == std::string_view::npos
        ? std::string_view{}
        : value.substr(decimalPoint + 1);
    if (parts.integer.empty()) {
        return std::nullopt;
    }

    const auto containsOnlyDigits = [](std::string_view digits) {
        return std::all_of(
            digits.begin(), digits.end(),
            [](char character) {
                return character >= '0' && character <= '9';
            });
    };
    if (!containsOnlyDigits(parts.integer) ||
        !containsOnlyDigits(parts.fraction) ||
        (decimalPoint != std::string_view::npos &&
         value.find('.', decimalPoint + 1) != std::string_view::npos)) {
        return std::nullopt;
    }

    const std::size_t firstNonZero = parts.integer.find_first_not_of('0');
    parts.integer = firstNonZero == std::string_view::npos
        ? std::string_view("0")
        : parts.integer.substr(firstNonZero);
    const std::size_t lastNonZero =
        parts.fraction.find_last_not_of('0');
    parts.fraction = lastNonZero == std::string_view::npos
        ? std::string_view{}
        : parts.fraction.substr(0, lastNonZero + 1);
    if (parts.integer == "0" && parts.fraction.empty()) {
        parts.negative = false;
    }
    return parts;
}

/**
 * Porównuje dwie liczby dziesiętne dokładnie, bez zaokrąglania float.
 */
std::optional<int> compareDecimalValues(
    std::string_view first, std::string_view second) {
    const std::optional<DecimalParts> firstParts = parseDecimal(first);
    const std::optional<DecimalParts> secondParts = parseDecimal(second);
    if (!firstParts || !secondParts) {
        return std::nullopt;
    }
    if (firstParts->negative != secondParts->negative) {
        return firstParts->negative ? -1 : 1;
    }

    int comparison = 0;
    if (firstParts->integer.size() != secondParts->integer.size()) {
        comparison = firstParts->integer.size() < secondParts->integer.size()
            ? -1
            : 1;
    } else if (firstParts->integer != secondParts->integer) {
        comparison = firstParts->integer < secondParts->integer ? -1 : 1;
    } else {
        const std::size_t fractionLength = std::max(
            firstParts->fraction.size(), secondParts->fraction.size());
        for (std::size_t index = 0; index < fractionLength; ++index) {
            const char firstDigit = index < firstParts->fraction.size()
                ? firstParts->fraction[index]
                : '0';
            const char secondDigit = index < secondParts->fraction.size()
                ? secondParts->fraction[index]
                : '0';
            if (firstDigit != secondDigit) {
                comparison = firstDigit < secondDigit ? -1 : 1;
                break;
            }
        }
    }
    return firstParts->negative ? -comparison : comparison;
}

/**
 * Konwertuje tekst UTF-8 z API do tekstu Unicode używanego przez Windows.
 */
bool convertUtf8ToWide(
    const std::string& text, std::wstring& convertedText) {
    if (text.empty()) {
        convertedText.clear();
        return true;
    }
    if (text.size() > static_cast<std::size_t>(
                          std::numeric_limits<int>::max())) {
        return false;
    }

    const int requiredCharacters = MultiByteToWideChar(
        CP_UTF8, MB_ERR_INVALID_CHARS, text.data(),
        static_cast<int>(text.size()), nullptr, 0);
    if (requiredCharacters == 0) {
        return false;
    }
    convertedText.resize(static_cast<std::size_t>(requiredCharacters));
    return MultiByteToWideChar(
               CP_UTF8, MB_ERR_INVALID_CHARS, text.data(),
               static_cast<int>(text.size()), convertedText.data(),
               requiredCharacters) == requiredCharacters;
}

/**
 * Rysuje tekst w komórce i przycina zbyt długie wartości.
 */
void drawCell(
    HDC deviceContext, const std::wstring& text, RECT bounds, UINT format) {
    DrawTextW(
        deviceContext, text.c_str(), static_cast<int>(text.size()),
        &bounds, format);
}

} // namespace

/**
 * Zwalnia czcionkę przypisaną przyciskom paginacji.
 */
CandleComparisonPage::~CandleComparisonPage() {
    if (controlFont_ != nullptr) {
        DeleteObject(controlFont_);
    }
}

/**
 * Tworzy filtry źródła, instrumentu i przyciski paginacji.
 */
bool CandleComparisonPage::create(HINSTANCE instance, HWND parent) {
    parent_ = parent;
    sourceLabel_ = CreateWindowExW(
        0, L"STATIC", L"Porównaj IBKR z:",
        WS_CHILD | SS_LEFT,
        0, 0, 0, 0, parent_, nullptr, instance, nullptr);
    if (sourceLabel_ == nullptr) {
        return false;
    }

    sourceSelector_ = CreateWindowExW(
        0, L"COMBOBOX", L"",
        WS_CHILD | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST,
        0, 0, 0, 0, parent_, reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(sourceSelectorId)),
        instance, nullptr);
    if (sourceSelector_ == nullptr) {
        DestroyWindow(sourceLabel_);
        sourceLabel_ = nullptr;
        return false;
    }

    instrumentLabel_ = CreateWindowExW(
        0, L"STATIC", L"Instrument:",
        WS_CHILD | SS_LEFT,
        0, 0, 0, 0, parent_, nullptr, instance, nullptr);
    if (instrumentLabel_ == nullptr) {
        DestroyWindow(sourceSelector_);
        sourceSelector_ = nullptr;
        DestroyWindow(sourceLabel_);
        sourceLabel_ = nullptr;
        return false;
    }

    instrumentSelector_ = CreateWindowExW(
        0, L"COMBOBOX", L"",
        WS_CHILD | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST,
        0, 0, 0, 0, parent_, reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(instrumentSelectorId)),
        instance, nullptr);
    if (instrumentSelector_ == nullptr) {
        DestroyWindow(instrumentLabel_);
        instrumentLabel_ = nullptr;
        DestroyWindow(sourceSelector_);
        sourceSelector_ = nullptr;
        DestroyWindow(sourceLabel_);
        sourceLabel_ = nullptr;
        return false;
    }

    previousPageButton_ = CreateWindowExW(
        0, L"BUTTON", L"Poprzednia",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, WindowScale::size(parent_, pageButtonWidth),
        WindowScale::size(parent_, pageButtonHeight),
        parent_, reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(previousPageButtonId)),
        instance, nullptr);
    if (previousPageButton_ == nullptr) {
        DestroyWindow(instrumentSelector_);
        instrumentSelector_ = nullptr;
        DestroyWindow(instrumentLabel_);
        instrumentLabel_ = nullptr;
        DestroyWindow(sourceSelector_);
        sourceSelector_ = nullptr;
        DestroyWindow(sourceLabel_);
        sourceLabel_ = nullptr;
        return false;
    }

    nextPageButton_ = CreateWindowExW(
        0, L"BUTTON", L"Następna",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, WindowScale::size(parent_, pageButtonWidth),
        WindowScale::size(parent_, pageButtonHeight),
        parent_, reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(nextPageButtonId)),
        instance, nullptr);
    if (nextPageButton_ == nullptr) {
        DestroyWindow(previousPageButton_);
        previousPageButton_ = nullptr;
        DestroyWindow(instrumentSelector_);
        instrumentSelector_ = nullptr;
        DestroyWindow(instrumentLabel_);
        instrumentLabel_ = nullptr;
        DestroyWindow(sourceSelector_);
        sourceSelector_ = nullptr;
        DestroyWindow(sourceLabel_);
        sourceLabel_ = nullptr;
        return false;
    }

    updateControls();
    return true;
}

/**
 * Otwiera widok, ładuje dostępne źródła i pobiera pierwszą stronę.
 */
void CandleComparisonPage::open() {
    visible_ = true;
    currentPage_ = 0;
    if (!sourcesLoaded_ && !loadSources()) {
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return;
    }
    if (sources_.empty()) {
        status_ = "Lokalne API nie udostępnia źródeł porównania świec.";
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return;
    }
    SendMessageW(sourceSelector_, CB_SETCURSEL, selectedSourceIndex_, 0);
    if (loadInstruments(true)) {
        loadCurrentPage();
    }
    updateControls();
    InvalidateRect(parent_, nullptr, TRUE);
}

/**
 * Zamyka widok i ukrywa kontrolki paginacji.
 */
void CandleComparisonPage::close() {
    visible_ = false;
    updateControls();
}

/**
 * Informuje, czy zestawienie jest aktualnie widoczne.
 */
bool CandleComparisonPage::isVisible() const {
    return visible_;
}

/**
 * Obsługuje filtry źródła i instrumentu oraz przyciski paginacji.
 */
bool CandleComparisonPage::handleCommand(
    int controlId, int notificationCode) {
    if (controlId == sourceSelectorId &&
        notificationCode == CBN_SELCHANGE) {
        const LRESULT selected =
            SendMessageW(sourceSelector_, CB_GETCURSEL, 0, 0);
        if (selected < 0 ||
            static_cast<std::size_t>(selected) >= sources_.size()) {
            return true;
        }
        selectedSourceIndex_ = static_cast<std::size_t>(selected);
        currentPage_ = 0;
        selectedInstrument_.clear();
        if (loadInstruments(false)) {
            loadCurrentPage();
        }
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return true;
    }

    if (controlId == instrumentSelectorId &&
        notificationCode == CBN_SELCHANGE) {
        const LRESULT selected =
            SendMessageW(instrumentSelector_, CB_GETCURSEL, 0, 0);
        if (selected < 0 ||
            static_cast<std::size_t>(selected) > instruments_.size()) {
            return true;
        }
        selectedInstrument_ = selected == 0
            ? std::string{}
            : instruments_[static_cast<std::size_t>(selected) - 1];
        currentPage_ = 0;
        loadCurrentPage();
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return true;
    }

    if (notificationCode != BN_CLICKED) {
        return false;
    }

    if (controlId == previousPageButtonId && currentPage_ > 0) {
        --currentPage_;
    } else if (controlId == nextPageButtonId && hasNextPage_) {
        ++currentPage_;
    } else {
        return controlId == previousPageButtonId ||
               controlId == nextPageButtonId;
    }

    loadCurrentPage();
    updateControls();
    InvalidateRect(parent_, nullptr, TRUE);
    return true;
}

/**
 * Ustawia filtry źródła i instrumentu oraz przyciski paginacji.
 */
void CandleComparisonPage::positionControls() {
    if (parent_ == nullptr) {
        return;
    }

    RECT clientArea{};
    GetClientRect(parent_, &clientArea);
    const int clientWidth = clientArea.right - clientArea.left;
    const int clientHeight = clientArea.bottom - clientArea.top;
    const int sideMargin = WindowScale::size(parent_, 8);
    const int labelWidth = WindowScale::size(parent_, 142);
    const int selectorWidth = WindowScale::size(parent_, 280);
    const int selectorHeight = WindowScale::size(parent_, 28);
    const int selectorY = WindowScale::size(parent_, 8);
    const int instrumentSelectorY = WindowScale::size(parent_, 42);
    const int buttonWidth = WindowScale::size(parent_, pageButtonWidth);
    const int buttonHeight = WindowScale::size(parent_, pageButtonHeight);
    const int bottomMargin = WindowScale::size(parent_, 16);
    const int previousX = sideMargin;
    const int nextX = std::max(
        sideMargin, clientWidth - buttonWidth - sideMargin);
    const int buttonY = std::max(
        0, clientHeight - buttonHeight - bottomMargin);
    WindowScale::updateFont(
        parent_, controlFont_, controlFontHeight_, 14,
        {
            sourceLabel_, sourceSelector_,
            instrumentLabel_, instrumentSelector_,
            previousPageButton_, nextPageButton_
        });

    MoveWindow(
        sourceLabel_, sideMargin, selectorY,
        labelWidth, selectorHeight, TRUE);
    MoveWindow(
        sourceSelector_, sideMargin + labelWidth, selectorY,
        selectorWidth, selectorHeight, TRUE);
    MoveWindow(
        instrumentLabel_, sideMargin, instrumentSelectorY,
        labelWidth, selectorHeight, TRUE);
    MoveWindow(
        instrumentSelector_, sideMargin + labelWidth,
        instrumentSelectorY, selectorWidth, selectorHeight, TRUE);

    MoveWindow(
        previousPageButton_, previousX, buttonY,
        buttonWidth, buttonHeight, TRUE);
    MoveWindow(
        nextPageButton_, nextX, buttonY,
        buttonWidth, buttonHeight, TRUE);
}

/**
 * Front: pokazuje czas i różnice świec dopasowanych między źródłami.
 */
void CandleComparisonPage::draw(
    HDC deviceContext, RECT& clientArea) const {
    if (!status_.empty() || candles_.empty()) {
        const std::string message = status_.empty()
            ? "Brak dopasowanych świec dla wybranego źródła i instrumentu."
            : status_;
        std::wstring wideMessage;
        if (!convertUtf8ToWide(message, wideMessage)) {
            wideMessage = L"Nie można wyświetlić zestawienia świec.";
        }
        RECT messageBounds = clientArea;
        messageBounds.top += WindowScale::size(parent_, 44);
        WindowScale::drawText(
            deviceContext, parent_, wideMessage, messageBounds,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
        return;
    }

    HFONT tableFont = CreateFontW(
        -WindowScale::size(parent_, 12), 0, 0, 0, FW_NORMAL,
        FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    if (tableFont == nullptr) {
        DrawTextW(
            deviceContext, L"Nie można utworzyć tabeli świec.", -1,
            &clientArea, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
        return;
    }

    const HGDIOBJ previousFont = SelectObject(deviceContext, tableFont);
    RECT tableArea = clientArea;
    tableArea.top += WindowScale::size(parent_, 80);
    tableArea.bottom = std::max(
        tableArea.top, tableArea.bottom - WindowScale::size(parent_, 68));
    const LONG captionHeight = WindowScale::size(parent_, 28);
    const LONG rowHeight = std::max<LONG>(
        1, (tableArea.bottom - tableArea.top - captionHeight) /
               static_cast<LONG>(candles_.size() + 1));
    constexpr std::array<const wchar_t*, 7> columnNames{{
        L"Czas świecy UTC",
        L"Otwarcie Δ", L"Najwyższa Δ", L"Najniższa Δ", L"Zamknięcie Δ",
        L"Wolumen Δ", L"Spread Δ"
    }};
    const UINT textFormat =
        DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS;
    const UINT timeFormat = DT_LEFT | DT_VCENTER | DT_SINGLELINE;
    const LONG totalWidth = tableArea.right - tableArea.left;
    const LONG padding = WindowScale::size(parent_, 3);

    SetTextColor(deviceContext, RGB(0, 0, 0));
    SetBkMode(deviceContext, TRANSPARENT);
    std::wstring sourceName;
    if (!convertUtf8ToWide(
            sources_[selectedSourceIndex_].name, sourceName)) {
        sourceName = L"wybrane źródło";
    }
    const CandleComparisonSource& selectedSource =
        sources_[selectedSourceIndex_];
    std::wstring caption = L"Różnica = IBKR − " + sourceName;
    if (selectedSource.hasBidAsk) {
        caption += L" | Spread = (Ask − Bid) IBKR − (Ask − Bid) " +
            sourceName;
    } else {
        caption += L" | Spread = N/D (brak Bid/Ask w źródle)";
    }
    if (!selectedSource.hasComparableVolume) {
        caption += L" | Wolumen Δ = N/D (niepotwierdzone jednostki)";
    }
    caption += L" | N/D = brak porównywalnych danych | czas UTC";
    RECT captionBounds{
        tableArea.left + padding, tableArea.top,
        tableArea.right - padding, tableArea.top + captionHeight
    };
    DrawTextW(
        deviceContext, caption.c_str(), -1, &captionBounds,
        textFormat);

    LONG rowTop = tableArea.top + captionHeight;
    LONG columnLeft = tableArea.left;
    for (std::size_t column = 0; column < columnNames.size(); ++column) {
        const LONG columnWidth =
            totalWidth * candleComparisonColumnWidthWeights[column] / 1000;
        RECT cell{
            columnLeft + padding, rowTop,
            columnLeft + columnWidth - padding, rowTop + rowHeight
        };
        DrawTextW(
            deviceContext, columnNames[column], -1, &cell,
            column == 0 ? timeFormat : textFormat);
        columnLeft += columnWidth;
    }
    rowTop += rowHeight;

    for (const CandleComparisonEntry& candle : candles_) {
        std::array<std::string, 7> values{};
        values[0] = candle.candleTime;
        for (std::size_t index = 0;
             index < candle.differences.size(); ++index) {
            values[index + 1] = candle.differences[index].empty()
                ? "N/D"
                : candle.differences[index];
        }

        columnLeft = tableArea.left;
        for (std::size_t column = 0; column < values.size(); ++column) {
            COLORREF textColor = RGB(0, 0, 0);
            if (column >= 1 &&
                !candle.differences[column - 1].empty()) {
                const int comparison = *compareDecimalValues(
                    candle.differences[column - 1], "0");
                textColor = candleComparisonColorForSign(comparison);
                if (comparison > 0) {
                    values[column].insert(values[column].begin(), '+');
                }
            }

            std::wstring wideValue;
            if (!convertUtf8ToWide(values[column], wideValue)) {
                wideValue = L"Nieprawidłowy tekst";
            }
            const LONG columnWidth =
                totalWidth * candleComparisonColumnWidthWeights[column] /
                1000;
            RECT cell{
                columnLeft + padding, rowTop,
                columnLeft + columnWidth - padding, rowTop + rowHeight
            };
            SetTextColor(deviceContext, textColor);
            drawCell(
                deviceContext, wideValue, cell,
                column == 0 ? timeFormat : textFormat);
            columnLeft += columnWidth;
        }
        rowTop += rowHeight;
    }

    SetTextColor(deviceContext, RGB(0, 0, 0));
    const std::wstring pageLabel =
        L"Strona " + std::to_wstring(currentPage_ + 1);
    RECT pageBounds = clientArea;
    pageBounds.top = tableArea.bottom;
    DrawTextW(
        deviceContext, pageLabel.c_str(), -1, &pageBounds,
        DT_CENTER | DT_VCENTER | DT_SINGLELINE);

    SelectObject(deviceContext, previousFont);
    DeleteObject(tableFont);
}

/**
 * Backend: ładuje dostępne źródła z API i przygotowuje listę wyboru.
 */
bool CandleComparisonPage::loadSources() {
    std::vector<CandleComparisonSource> receivedSources;
    std::string error;
    if (!CandleHistoryClient::fetchCandleComparisonSources(
            receivedSources, error)) {
        sources_.clear();
        candles_.clear();
        hasNextPage_ = false;
        status_ = std::move(error);
        ErrorLogger::error(status_);
        return false;
    }

    SendMessageW(sourceSelector_, CB_RESETCONTENT, 0, 0);
    for (const CandleComparisonSource& source : receivedSources) {
        std::wstring sourceName;
        if (!convertUtf8ToWide(source.name, sourceName)) {
            error = "Lokalne API zwróciło nieprawidłową nazwę źródła.";
            SendMessageW(sourceSelector_, CB_RESETCONTENT, 0, 0);
            status_ = error;
            ErrorLogger::error(error);
            return false;
        }
        sourceName += L" vs IBKR";
        const LRESULT added = SendMessageW(
            sourceSelector_, CB_ADDSTRING, 0,
            reinterpret_cast<LPARAM>(sourceName.c_str()));
        if (added == CB_ERR || added == CB_ERRSPACE) {
            error = "Nie udało się dodać źródła do listy porównania.";
            SendMessageW(sourceSelector_, CB_RESETCONTENT, 0, 0);
            status_ = error;
            ErrorLogger::error(error);
            return false;
        }
    }

    sources_ = std::move(receivedSources);
    sourcesLoaded_ = true;
    selectedSourceIndex_ = 0;
    const LRESULT selected =
        SendMessageW(sourceSelector_, CB_SETCURSEL, 0, 0);
    if (selected == CB_ERR) {
        error = "Nie udało się wybrać źródła porównania.";
        status_ = error;
        ErrorLogger::error(error);
        return false;
    }
    status_.clear();
    return true;
}

/**
 * Backend: ładuje dostępne instrumenty i odświeża ich selektor.
 */
bool CandleComparisonPage::loadInstruments(bool preserveSelection) {
    candles_.clear();
    hasNextPage_ = false;
    if (sources_.empty() || selectedSourceIndex_ >= sources_.size()) {
        instruments_.clear();
        selectedInstrument_.clear();
        status_ = "Nie wybrano źródła instrumentów zestawienia.";
        return false;
    }

    const std::string previousInstrument = selectedInstrument_;
    SendMessageW(instrumentSelector_, CB_RESETCONTENT, 0, 0);
    std::vector<std::string> receivedInstruments;
    std::string error;
    if (!CandleHistoryClient::fetchCandleComparisonInstruments(
            sources_[selectedSourceIndex_].id, receivedInstruments, error)) {
        instruments_.clear();
        selectedInstrument_.clear();
        status_ = std::move(error);
        ErrorLogger::error(status_);
        return false;
    }

    const LRESULT allAdded = SendMessageW(
        instrumentSelector_, CB_ADDSTRING, 0,
        reinterpret_cast<LPARAM>(L"Wszystkie"));
    if (allAdded == CB_ERR || allAdded == CB_ERRSPACE) {
        error = "Nie udało się dodać opcji wszystkich instrumentów.";
        instruments_.clear();
        selectedInstrument_.clear();
        status_ = error;
        ErrorLogger::error(error);
        return false;
    }

    for (const std::string& instrument : receivedInstruments) {
        std::wstring wideInstrument;
        if (!convertUtf8ToWide(instrument, wideInstrument)) {
            error = "Lokalne API zwróciło nieprawidłową nazwę instrumentu.";
            SendMessageW(instrumentSelector_, CB_RESETCONTENT, 0, 0);
            instruments_.clear();
            selectedInstrument_.clear();
            status_ = error;
            ErrorLogger::error(error);
            return false;
        }
        const LRESULT added = SendMessageW(
            instrumentSelector_, CB_ADDSTRING, 0,
            reinterpret_cast<LPARAM>(wideInstrument.c_str()));
        if (added == CB_ERR || added == CB_ERRSPACE) {
            error = "Nie udało się dodać instrumentu do listy.";
            SendMessageW(instrumentSelector_, CB_RESETCONTENT, 0, 0);
            instruments_.clear();
            selectedInstrument_.clear();
            status_ = error;
            ErrorLogger::error(error);
            return false;
        }
    }

    instruments_ = std::move(receivedInstruments);
    selectedInstrument_.clear();
    if (preserveSelection &&
        std::find(
            instruments_.begin(), instruments_.end(), previousInstrument) !=
            instruments_.end()) {
        selectedInstrument_ = previousInstrument;
    }

    const auto selectedInstrument = std::find(
        instruments_.begin(), instruments_.end(), selectedInstrument_);
    const LRESULT selectedIndex = selectedInstrument == instruments_.end()
        ? 0
        : static_cast<LRESULT>(
              std::distance(instruments_.begin(), selectedInstrument) + 1);
    if (SendMessageW(
            instrumentSelector_, CB_SETCURSEL, selectedIndex, 0) == CB_ERR) {
        error = "Nie udało się wybrać instrumentu zestawienia.";
        status_ = error;
        ErrorLogger::error(error);
        return false;
    }

    status_.clear();
    return true;
}

/**
 * Backend: pobiera stronę dla źródła i sprawdza format różnic dziesiętnych.
 */
void CandleComparisonPage::loadCurrentPage() {
    if (sources_.empty() || selectedSourceIndex_ >= sources_.size()) {
        candles_.clear();
        hasNextPage_ = false;
        status_ = "Nie wybrano źródła porównania świec.";
        return;
    }

    std::vector<CandleComparisonEntry> receivedCandles;
    bool receivedHasNextPage = false;
    std::string error;
    if (!CandleHistoryClient::fetchCandleComparisonPage(
            sources_[selectedSourceIndex_].id, selectedInstrument_, currentPage_,
            receivedCandles, receivedHasNextPage, error)) {
        candles_.clear();
        hasNextPage_ = false;
        ErrorLogger::error(error);
        status_ = std::move(error);
        return;
    }

    for (const CandleComparisonEntry& candle : receivedCandles) {
        for (const std::string& difference : candle.differences) {
            if (!difference.empty() &&
                !compareDecimalValues(difference, "0")) {
                error =
                    "Lokalne API zestawienia zwróciło nieprawidłową różnicę.";
                candles_.clear();
                hasNextPage_ = false;
                status_ = error;
                ErrorLogger::error(error);
                return;
            }
        }
    }

    candles_ = std::move(receivedCandles);
    hasNextPage_ = receivedHasNextPage;
    status_.clear();
}

/**
 * Pokazuje lub ukrywa przyciski zgodnie ze stanem paginacji.
 */
void CandleComparisonPage::updateControls() {
    if (sourceLabel_ != nullptr) {
        ShowWindow(sourceLabel_, visible_ ? SW_SHOW : SW_HIDE);
    }
    if (sourceSelector_ != nullptr) {
        ShowWindow(sourceSelector_, visible_ ? SW_SHOW : SW_HIDE);
        EnableWindow(sourceSelector_, !sources_.empty());
    }
    if (instrumentLabel_ != nullptr) {
        ShowWindow(instrumentLabel_, visible_ ? SW_SHOW : SW_HIDE);
    }
    if (instrumentSelector_ != nullptr) {
        ShowWindow(instrumentSelector_, visible_ ? SW_SHOW : SW_HIDE);
        const LRESULT itemCount =
            SendMessageW(instrumentSelector_, CB_GETCOUNT, 0, 0);
        EnableWindow(
            instrumentSelector_, !sources_.empty() && itemCount > 0);
    }
    if (previousPageButton_ != nullptr) {
        ShowWindow(
            previousPageButton_, visible_ ? SW_SHOW : SW_HIDE);
        EnableWindow(previousPageButton_, currentPage_ > 0);
    }
    if (nextPageButton_ != nullptr) {
        ShowWindow(nextPageButton_, visible_ ? SW_SHOW : SW_HIDE);
        EnableWindow(nextPageButton_, hasNextPage_);
    }
}
