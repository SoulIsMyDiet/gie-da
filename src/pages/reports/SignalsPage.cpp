#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "SignalsPage.h"
#include "ErrorLogger.h"
#include "../WindowScale.h"

#include <algorithm>
#include <charconv>
#include <cmath>
#include <iomanip>
#include <locale>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <system_error>
#include <vector>

namespace {

constexpr int previousPageButtonId = 1301;
constexpr int nextPageButtonId = 1302;
constexpr int detailsButtonIdBase = 1400;
constexpr int backButtonId = 1415;
constexpr int chart20ButtonId = 1416;
constexpr int chart60ButtonId = 1417;
constexpr int pageButtonWidth = 112;
constexpr int pageButtonHeight = 36;
constexpr int detailsButtonHeight = 22;
constexpr int pageContentBottomMargin = pageButtonHeight + 32;
constexpr int pageLabelHeight = 20;
constexpr int signalColumnWidths[] = {20, 12, 22, 18, 16, 12};

struct StyledText {
    std::wstring value;
    bool bold = false;
    COLORREF color = RGB(0, 0, 0);
};

/**
 * Konwertuje tekst UTF-8 z API do tekstu Unicode używanego przez Windows.
 */
bool convertUtf8ToWide(const std::string& text, std::wstring& convertedText) {
    if (text.empty()) {
        convertedText.clear();
        return true;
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
 * Rysuje tekst w komórce tabeli z przycięciem dłuższych wartości.
 */
void drawCell(HDC deviceContext, const std::wstring& text, RECT bounds) {
    DrawTextW(
        deviceContext, text.c_str(), static_cast<int>(text.size()),
        &bounds, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
}

/**
 * Rysuje zawijany akapit z fragmentami o osobnym kolorze i grubości czcionki.
 */
LONG drawWrappedParagraph(
    HDC deviceContext,
    RECT bounds,
    LONG top,
    const std::vector<StyledText>& fragments,
    HFONT regularFont,
    HFONT boldFont,
    LONG lineSpacing) {
    TEXTMETRICW textMetrics{};
    SelectObject(deviceContext, regularFont);
    GetTextMetricsW(deviceContext, &textMetrics);
    const LONG lineHeight = textMetrics.tmHeight + lineSpacing;
    LONG x = bounds.left;
    LONG y = top;

    for (const StyledText& fragment : fragments) {
        SelectObject(deviceContext, fragment.bold ? boldFont : regularFont);
        SetTextColor(deviceContext, fragment.color);

        std::size_t wordStart = 0;
        while (wordStart < fragment.value.size()) {
            while (wordStart < fragment.value.size() &&
                   fragment.value[wordStart] == L' ') {
                ++wordStart;
            }
            if (wordStart == fragment.value.size()) {
                break;
            }
            std::size_t wordEnd = fragment.value.find(L' ', wordStart);
            if (wordEnd == std::wstring::npos) {
                wordEnd = fragment.value.size();
            }
            const std::wstring word =
                fragment.value.substr(wordStart, wordEnd - wordStart);
            SIZE wordSize{};
            GetTextExtentPoint32W(
                deviceContext, word.c_str(),
                static_cast<int>(word.size()), &wordSize);

            SIZE spaceSize{};
            const wchar_t firstCharacter = word.front();
            const bool startsWithPunctuation =
                firstCharacter == L';' || firstCharacter == L',' ||
                firstCharacter == L'.' || firstCharacter == L':' ||
                firstCharacter == L'!' || firstCharacter == L'?';
            const bool needsSpace =
                x != bounds.left && !startsWithPunctuation;
            if (needsSpace) {
                GetTextExtentPoint32W(deviceContext, L" ", 1, &spaceSize);
            }
            if (needsSpace &&
                x + spaceSize.cx + wordSize.cx > bounds.right) {
                x = bounds.left;
                y += lineHeight;
            } else if (needsSpace) {
                TextOutW(deviceContext, x, y, L" ", 1);
                x += spaceSize.cx;
            }

            TextOutW(
                deviceContext, x, y, word.c_str(),
                static_cast<int>(word.size()));
            x += wordSize.cx;
            wordStart = wordEnd + 1;
        }
    }

    return y + lineHeight;
}

/**
 * Określa znak liczby dziesiętnej zapisanej jako tekst bez konwersji zmiennoprzecinkowej.
 */
int decimalSign(const std::string& value) {
    bool isNegative = false;
    bool hasDigit = false;
    bool hasNonZeroDigit = false;
    bool hasDecimalPoint = false;
    for (std::size_t index = 0; index < value.size(); ++index) {
        const char character = value[index];
        if (index == 0 && (character == '-' || character == '+')) {
            isNegative = character == '-';
        } else if (character >= '0' && character <= '9') {
            hasDigit = true;
            hasNonZeroDigit = hasNonZeroDigit || character != '0';
        } else if (character == '.' && !hasDecimalPoint) {
            hasDecimalPoint = true;
        } else {
            return 2;
        }
    }
    if (!hasDigit) {
        return 2;
    }
    if (!hasNonZeroDigit) {
        return 0;
    }
    return isNegative ? -1 : 1;
}

/**
 * Parsuje saldo zapisane w tekście, niezależnie od ustawień regionalnych.
 *
 * @param value Tekst dziesiętny lub pusty tekst oznaczający brak danych.
 * @return Liczbę skończoną albo std::nullopt dla braku lub błędnego formatu.
 */
std::optional<double> parseChartValue(std::string_view value) {
    if (value.empty()) {
        return std::nullopt;
    }

    double parsedValue = 0.0;
    const auto parseResult = std::from_chars(
        value.data(), value.data() + value.size(), parsedValue,
        std::chars_format::general);
    if (parseResult.ec != std::errc{} ||
        parseResult.ptr != value.data() + value.size() ||
        !std::isfinite(parsedValue)) {
        return std::nullopt;
    }
    return parsedValue;
}

/**
 * Formatuje etykietę osi z dokładnością dopasowaną do podziałki.
 *
 * @param value Wartość etykiety osi.
 * @param tickStep Odstęp pomiędzy sąsiednimi etykietami.
 * @return Tekst liczby z polskim przecinkiem dziesiętnym.
 */
std::wstring formatChartValue(double value, double tickStep) {
    if (std::abs(value) < tickStep * 1e-8) {
        value = 0.0;
    }

    int decimalPlaces = 0;
    if (tickStep < 1.0) {
        decimalPlaces = static_cast<int>(
            std::ceil(-std::log10(tickStep)));
    }
    decimalPlaces = std::clamp(decimalPlaces, 0, 8);

    std::ostringstream formatted;
    formatted.imbue(std::locale::classic());
    formatted << std::fixed << std::setprecision(decimalPlaces) << value;
    std::string text = formatted.str();
    std::replace(text.begin(), text.end(), '.', ',');
    return std::wstring(text.begin(), text.end());
}

} // namespace

/**
 * Zwalnia czcionkę przypisaną przyciskom widoku sygnałów.
 */
SignalsPage::~SignalsPage() {
    if (buttonFont_ != nullptr) {
        DeleteObject(buttonFont_);
    }
}

/**
 * Tworzy przyciski paginacji widoku sygnałów.
 */
bool SignalsPage::create(HINSTANCE instance, HWND parent) {
    instance_ = instance;
    parent_ = parent;
    previousPageButton_ = CreateWindowExW(
        0, L"BUTTON", L"Poprzednia",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, WindowScale::size(parent_, pageButtonWidth),
        WindowScale::size(parent_, pageButtonHeight),
        parent_, reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(previousPageButtonId)),
        instance, nullptr);
    if (previousPageButton_ == nullptr) {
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
        return false;
    }

    backButton_ = CreateWindowExW(
        0, L"BUTTON", L"Powrót",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, WindowScale::size(parent_, pageButtonWidth),
        WindowScale::size(parent_, pageButtonHeight),
        parent_, reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(backButtonId)),
        instance_, nullptr);
    if (backButton_ == nullptr) {
        DestroyWindow(previousPageButton_);
        DestroyWindow(nextPageButton_);
        previousPageButton_ = nullptr;
        nextPageButton_ = nullptr;
        return false;
    }

    chart20Button_ = CreateWindowExW(
        0, L"BUTTON", L"20 minut",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, WindowScale::size(parent_, pageButtonWidth),
        WindowScale::size(parent_, pageButtonHeight),
        parent_, reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(chart20ButtonId)),
        instance_, nullptr);
    if (chart20Button_ == nullptr) {
        DestroyWindow(backButton_);
        DestroyWindow(previousPageButton_);
        DestroyWindow(nextPageButton_);
        backButton_ = nullptr;
        previousPageButton_ = nullptr;
        nextPageButton_ = nullptr;
        return false;
    }

    chart60Button_ = CreateWindowExW(
        0, L"BUTTON", L"60 minut",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, WindowScale::size(parent_, pageButtonWidth),
        WindowScale::size(parent_, pageButtonHeight),
        parent_, reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(chart60ButtonId)),
        instance_, nullptr);
    if (chart60Button_ == nullptr) {
        DestroyWindow(chart20Button_);
        DestroyWindow(backButton_);
        DestroyWindow(previousPageButton_);
        DestroyWindow(nextPageButton_);
        chart20Button_ = nullptr;
        backButton_ = nullptr;
        previousPageButton_ = nullptr;
        nextPageButton_ = nullptr;
        return false;
    }

    updateControls();
    return true;
}

/**
 * Otwiera widok i pobiera najnowszą stronę sygnałów.
 */
void SignalsPage::open() {
    visible_ = true;
    detailsVisible_ = false;
    currentPage_ = 0;
    loadCurrentPage();
    updateControls();
}

/**
 * Zamyka widok i ukrywa jego przyciski paginacji.
 */
void SignalsPage::close() {
    visible_ = false;
    updateControls();
}

/**
 * Informuje, czy widok sygnałów jest aktualnie widoczny.
 */
bool SignalsPage::isVisible() const {
    return visible_;
}

/**
 * Obsługuje kliknięcia przycisków poprzedniej i następnej strony.
 */
bool SignalsPage::handleCommand(int controlId, int notificationCode) {
    if (notificationCode != BN_CLICKED) {
        return false;
    }

    if (controlId == backButtonId) {
        detailsVisible_ = false;
        detailsStatus_.clear();
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return true;
    }
    if (controlId == chart20ButtonId || controlId == chart60ButtonId) {
        chartWindowMinutes_ =
            controlId == chart20ButtonId ? 20 : 60;
        InvalidateRect(parent_, nullptr, TRUE);
        return true;
    }
    if (controlId >= detailsButtonIdBase &&
        controlId < detailsButtonIdBase + static_cast<int>(signals_.size())) {
        openDetails(static_cast<std::size_t>(controlId - detailsButtonIdBase));
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return true;
    }
    if (detailsVisible_) {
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
 * Ustawia przyciski paginacji na dole okna.
 */
void SignalsPage::positionControls() {
    if (parent_ == nullptr) {
        return;
    }

    RECT clientArea{};
    GetClientRect(parent_, &clientArea);
    const int clientWidth = clientArea.right - clientArea.left;
    const int clientHeight = clientArea.bottom - clientArea.top;
    const int navigationButtonWidth =
        WindowScale::size(parent_, pageButtonWidth);
    const int navigationButtonHeight =
        WindowScale::size(parent_, pageButtonHeight);
    const int sideMargin = WindowScale::size(parent_, 8);
    const int bottomMargin = WindowScale::size(parent_, 16);
    const int buttonGap = WindowScale::size(parent_, 8);
    const int buttonY = std::max(
        0, clientHeight - navigationButtonHeight - bottomMargin);

    if (backButton_ != nullptr) {
        MoveWindow(
            backButton_, std::max(0, (clientWidth -
                (3 * navigationButtonWidth + 2 * buttonGap)) / 2),
            buttonY, navigationButtonWidth, navigationButtonHeight, TRUE);
    }
    const int chartButtonsLeft = std::max(
        0, (clientWidth -
            (3 * navigationButtonWidth + 2 * buttonGap)) / 2);
    if (chart20Button_ != nullptr) {
        MoveWindow(
            chart20Button_,
            chartButtonsLeft + navigationButtonWidth + buttonGap,
            buttonY, navigationButtonWidth, navigationButtonHeight, TRUE);
    }
    if (chart60Button_ != nullptr) {
        MoveWindow(
            chart60Button_,
            chartButtonsLeft + 2 * (navigationButtonWidth + buttonGap),
            buttonY, navigationButtonWidth, navigationButtonHeight, TRUE);
    }
    if (previousPageButton_ != nullptr) {
        MoveWindow(
            previousPageButton_, sideMargin, buttonY,
            navigationButtonWidth, navigationButtonHeight, TRUE);
    }
    if (nextPageButton_ != nullptr) {
        MoveWindow(
            nextPageButton_,
            std::max(
                sideMargin,
                clientWidth - navigationButtonWidth - sideMargin),
            buttonY, navigationButtonWidth, navigationButtonHeight, TRUE);
    }

    std::vector<HWND> controls{
        previousPageButton_, nextPageButton_, backButton_,
        chart20Button_, chart60Button_};
    controls.insert(
        controls.end(), detailsButtons_.begin(), detailsButtons_.end());
    WindowScale::updateFont(
        parent_, buttonFont_, buttonFontHeight_, 14, controls);

    const LONG contentBottom = std::max(
        0, clientHeight - WindowScale::size(parent_, pageContentBottomMargin) -
               WindowScale::size(parent_, pageLabelHeight));
    const LONG rowHeight = std::max<LONG>(
        1, contentBottom / static_cast<LONG>(signals_.size() + 1));
    const LONG buttonHeight =
        std::min<LONG>(
            WindowScale::size(parent_, detailsButtonHeight),
            std::max<LONG>(1, rowHeight - WindowScale::size(parent_, 2)));
    LONG buttonX = 0;
    for (std::size_t column = 0; column < 5; ++column) {
        buttonX += clientWidth * signalColumnWidths[column] / 100;
    }
    buttonX += WindowScale::size(parent_, 4);
    const LONG buttonWidth =
        std::max<LONG>(
            1, clientWidth * signalColumnWidths[5] / 100 -
                   WindowScale::size(parent_, 8));
    for (std::size_t index = 0; index < detailsButtons_.size(); ++index) {
        const LONG rowTop = rowHeight * static_cast<LONG>(index + 1);
        const LONG buttonTop = rowTop + (rowHeight - buttonHeight) / 2;
        MoveWindow(
            detailsButtons_[index], buttonX, buttonTop,
            buttonWidth, buttonHeight, TRUE);
    }
}

/**
 * Rysuje dane sygnałów i koloruje wynik; szczegóły otwierają osobne przyciski.
 */
void SignalsPage::draw(HDC deviceContext, RECT& clientArea) const {
    if (detailsVisible_) {
        drawDetails(deviceContext, clientArea);
        return;
    }

    if (!status_.empty() || signals_.empty()) {
        const std::string message = status_.empty()
            ? "Brak zapisanych sygnałów."
            : status_;
        std::wstring wideMessage;
        if (!convertUtf8ToWide(message, wideMessage)) {
            wideMessage = L"Nie można wyświetlić tabeli sygnałów.";
        }
        WindowScale::drawText(
            deviceContext, parent_, wideMessage, clientArea,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
        return;
    }

    HFONT tableFont = CreateFontW(
        -WindowScale::size(parent_, 11), 0, 0, 0, FW_NORMAL,
        FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    if (tableFont == nullptr) {
        DrawTextW(
            deviceContext, L"Nie można utworzyć tabeli sygnałów.", -1,
            &clientArea, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
        return;
    }

    const HGDIOBJ previousFont = SelectObject(deviceContext, tableFont);
    RECT tableArea = clientArea;
    tableArea.bottom = std::max(
        tableArea.top, tableArea.bottom - WindowScale::size(parent_, 20));
    const LONG rowHeight = std::max<LONG>(
        1, (tableArea.bottom - tableArea.top) /
               static_cast<LONG>(signals_.size() + 1));
    const wchar_t* columnNames[] = {
        L"Czas (Polska)", L"Produkt", L"Algorytm", L"Decyzja AI",
        L"Max zysk (po 20 min)", L""
    };
    const UINT textFormat =
        DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS;

    SetTextColor(deviceContext, RGB(0, 0, 0));
    SetBkMode(deviceContext, TRANSPARENT);
    LONG rowTop = tableArea.top;
    LONG columnLeft = tableArea.left;
    const LONG totalWidth = tableArea.right - tableArea.left;
    for (std::size_t column = 0; column < 6; ++column) {
        const LONG columnWidth =
            totalWidth * signalColumnWidths[column] / 100;
        const LONG padding = WindowScale::size(parent_, 2);
        RECT cell{columnLeft + padding, rowTop, columnLeft + columnWidth - padding,
                  rowTop + rowHeight};
        DrawTextW(deviceContext, columnNames[column], -1, &cell, textFormat);
        columnLeft += columnWidth;
    }
    rowTop += rowHeight;

    for (const SignalReportEntry& signal : signals_) {
        const std::string values[] = {
            signal.datetime,
            signal.product,
            signal.algorithmName,
            signal.aiDecision,
            signal.maxProfitAfter20Minutes.empty()
                ? "--"
                : signal.maxProfitAfter20Minutes,
        };
        columnLeft = tableArea.left;
        for (std::size_t column = 0; column < 5; ++column) {
            std::wstring wideValue;
            if (!convertUtf8ToWide(values[column], wideValue)) {
                wideValue = L"Nieprawidłowy tekst";
            }
            if (column == 4) {
                const int sign = decimalSign(signal.maxProfitAfter20Minutes);
                SetTextColor(
                    deviceContext,
                    sign > 0 ? RGB(0, 128, 0)
                    : sign < 0 ? RGB(200, 0, 0)
                    : sign == 0 ? RGB(128, 128, 128)
                                : RGB(0, 0, 0));
            } else {
                SetTextColor(deviceContext, RGB(0, 0, 0));
            }
            const LONG columnWidth =
                totalWidth * signalColumnWidths[column] / 100;
            const LONG padding = WindowScale::size(parent_, 2);
            RECT cell{columnLeft + padding, rowTop, columnLeft + columnWidth - padding,
                      rowTop + rowHeight};
            drawCell(deviceContext, wideValue, cell);
            columnLeft += columnWidth;
        }

        rowTop += rowHeight;
    }

    SetTextColor(deviceContext, RGB(0, 0, 0));
    const std::wstring pageLabel =
        L"Strona " + std::to_wstring(currentPage_ + 1);
    RECT pageBounds = clientArea;
    pageBounds.top = tableArea.bottom;
    pageBounds.bottom = clientArea.bottom;
    DrawTextW(
        deviceContext, pageLabel.c_str(), -1, &pageBounds,
        DT_CENTER | DT_VCENTER | DT_SINGLELINE);

    SelectObject(deviceContext, previousFont);
    DeleteObject(tableFont);
}

/**
 * Pobiera aktualną stronę sygnałów i aktualizuje stan widoku.
 */
void SignalsPage::loadCurrentPage() {
    std::vector<SignalReportEntry> receivedSignals;
    bool receivedHasNextPage = false;
    std::string error;
    if (!CandleHistoryClient::fetchSignalPage(
            currentPage_, receivedSignals, receivedHasNextPage, error)) {
        signals_.clear();
        hasNextPage_ = false;
        ErrorLogger::error(error);
        status_ = std::move(error);
        createDetailsButtons();
        positionControls();
        return;
    }

    signals_ = std::move(receivedSignals);
    hasNextPage_ = receivedHasNextPage;
    status_.clear();
    if (!createDetailsButtons()) {
        status_ = "Nie udało się utworzyć przycisków szczegółów.";
        ErrorLogger::error(status_);
    }
    positionControls();
}

/**
 * Pokazuje lub ukrywa przyciski paginacji.
 */
void SignalsPage::updateControls() {
    if (previousPageButton_ != nullptr) {
        ShowWindow(
            previousPageButton_,
            visible_ && !detailsVisible_ ? SW_SHOW : SW_HIDE);
        EnableWindow(previousPageButton_, currentPage_ > 0 && !detailsVisible_);
    }
    if (nextPageButton_ != nullptr) {
        ShowWindow(
            nextPageButton_,
            visible_ && !detailsVisible_ ? SW_SHOW : SW_HIDE);
        EnableWindow(nextPageButton_, hasNextPage_ && !detailsVisible_);
    }
    if (backButton_ != nullptr) {
        ShowWindow(
            backButton_,
            visible_ && detailsVisible_ ? SW_SHOW : SW_HIDE);
    }
    if (chart20Button_ != nullptr) {
        ShowWindow(
            chart20Button_,
            visible_ && detailsVisible_ ? SW_SHOW : SW_HIDE);
    }
    if (chart60Button_ != nullptr) {
        ShowWindow(
            chart60Button_,
            visible_ && detailsVisible_ ? SW_SHOW : SW_HIDE);
    }
    for (HWND button : detailsButtons_) {
        ShowWindow(
            button,
            visible_ && !detailsVisible_ ? SW_SHOW : SW_HIDE);
    }
}

/**
 * Tworzy przyciski szczegółów, zachowując po jednym dla każdego wiersza tabeli.
 */
bool SignalsPage::createDetailsButtons() {
    for (HWND button : detailsButtons_) {
        DestroyWindow(button);
    }
    detailsButtons_.clear();
    detailsButtons_.reserve(signals_.size());
    for (std::size_t index = 0; index < signals_.size(); ++index) {
        HWND button = CreateWindowExW(
            0, L"BUTTON", L"Szczegóły",
            WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
            0, 0, 1, 1, parent_,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(
                detailsButtonIdBase + static_cast<int>(index))),
            instance_, nullptr);
        if (button == nullptr) {
            for (HWND createdButton : detailsButtons_) {
                DestroyWindow(createdButton);
            }
            detailsButtons_.clear();
            return false;
        }
        detailsButtons_.push_back(button);
    }
    updateControls();
    return true;
}

/**
 * Pobiera wyniki sygnału wybranego z tabeli i przełącza widok na szczegóły.
 */
void SignalsPage::openDetails(std::size_t signalIndex) {
    chartWindowMinutes_ = 20;
    if (signalIndex >= signals_.size()) {
        detailsStatus_ = "Nie można odnaleźć wybranego sygnału.";
        ErrorLogger::warning(detailsStatus_);
        details_ = {};
        detailsVisible_ = true;
        return;
    }

    SignalPotentialDetails receivedDetails;
    std::string error;
    if (!CandleHistoryClient::fetchSignalPotential(
            signals_[signalIndex].id, receivedDetails, error)) {
        details_ = {};
        ErrorLogger::error(error);
        detailsStatus_ = std::move(error);
    } else {
        details_ = std::move(receivedDetails);
        detailsStatus_.clear();
    }
    detailsVisible_ = true;
}

/**
 * Rysuje opis wyników i wykres salda wybranego sygnału.
 */
void SignalsPage::drawDetails(
    HDC deviceContext, RECT& clientArea) const {
    if (!detailsStatus_.empty()) {
        std::wstring message;
        if (!convertUtf8ToWide(detailsStatus_, message)) {
            message = L"Nie udało się pobrać szczegółów sygnału.";
        }
        WindowScale::drawText(
            deviceContext, parent_, message, clientArea,
            DT_CENTER | DT_VCENTER | DT_WORDBREAK);
        return;
    }

    HFONT regularFont = CreateFontW(
        -WindowScale::size(parent_, 14), 0, 0, 0, FW_NORMAL,
        FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    HFONT boldFont = CreateFontW(
        -WindowScale::size(parent_, 14), 0, 0, 0, FW_BOLD,
        FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    if (regularFont == nullptr || boldFont == nullptr) {
        if (regularFont != nullptr) {
            DeleteObject(regularFont);
        }
        if (boldFont != nullptr) {
            DeleteObject(boldFont);
        }
        DrawTextW(
            deviceContext, L"Nie można wyświetlić szczegółów sygnału.", -1,
            &clientArea, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
        return;
    }

    const HGDIOBJ previousFont = SelectObject(deviceContext, boldFont);
    SetTextColor(deviceContext, RGB(0, 0, 0));
    RECT titleBounds = clientArea;
    titleBounds.bottom =
        titleBounds.top + WindowScale::size(parent_, 44);
    DrawTextW(
        deviceContext, L"Szczegóły sygnału", -1, &titleBounds,
        DT_CENTER | DT_VCENTER | DT_SINGLELINE);

    RECT textBounds = clientArea;
    textBounds.left += WindowScale::size(parent_, 24);
    textBounds.right -= WindowScale::size(parent_, 24);
    LONG nextLine = titleBounds.bottom + WindowScale::size(parent_, 20);
    const bool has20MinuteResult =
        !details_.deal100Pln20.empty() &&
        !details_.saldo20.empty() &&
        !details_.bestCandle20Minute.empty() &&
        !details_.averageSpread.empty();
    const int sign20 = decimalSign(details_.deal100Pln20);

    if (!details_.potentialCalculated) {
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Salda i wyniki zostaną obliczone po zebraniu danych z 60 minut.", false}},
            regularFont, boldFont, WindowScale::size(parent_, 6));
    } else if (!has20MinuteResult) {
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Brak kompletnego wyniku dla okna 20-minutowego.", false}},
            regularFont, boldFont, WindowScale::size(parent_, 6));
    } else if (sign20 == 2) {
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Wartość wyniku 20-minutowego jest nieprawidłowa.", false}},
            regularFont, boldFont, WindowScale::size(parent_, 6));
    } else {
        const COLORREF resultColor = sign20 > 0
            ? RGB(0, 128, 0)
            : (sign20 < 0 ? RGB(200, 0, 0) : RGB(0, 0, 0));
        std::wstring saldo;
        std::wstring bestCandle20Minute;
        std::wstring deal;
        std::wstring averageSpread;
        if (!convertUtf8ToWide(details_.saldo20, saldo)) {
            saldo = L"--";
        }
        if (!convertUtf8ToWide(
                details_.bestCandle20Minute, bestCandle20Minute)) {
            bestCandle20Minute = L"--";
        }
        if (!convertUtf8ToWide(details_.deal100Pln20, deal)) {
            deal = L"--";
        }
        if (!convertUtf8ToWide(details_.averageSpread, averageSpread)) {
            averageSpread = L"--";
        }
        if (sign20 > 0) {
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds, nextLine,
                {{L"Największe odchylenie dla sygnału w ciągu ostatnich 20 minut wyniosło", false},
                 {saldo, true, resultColor},
                 {L"; wystąpiło w", false},
                 {bestCandle20Minute + L".", true},
                 {L"minucie.", false}},
                regularFont, boldFont, WindowScale::size(parent_, 6));
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds,
                nextLine + WindowScale::size(parent_, 12),
                {{L"Przy inwestycji 100 zł zysk wyniósł", false},
                 {deal, true, resultColor},
                 {L"przy spreadzie wynoszącym", false},
                 {averageSpread, true},
                 {L".", false}},
                regularFont, boldFont, WindowScale::size(parent_, 6));
        } else if (sign20 < 0) {
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds, nextLine,
                {{L"Najmniejsze odchylenie dla sygnału w ciągu ostatnich 20 minut wyniosło", false},
                 {saldo, true, resultColor},
                 {L"; wystąpiło w", false},
                 {bestCandle20Minute + L".", true},
                 {L"minucie.", false}},
                regularFont, boldFont, WindowScale::size(parent_, 6));
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds,
                nextLine + WindowScale::size(parent_, 12),
                {{L"Przy inwestycji 100 zł strata wyniosła", false},
                 {deal, true, resultColor},
                 {L"przy spreadzie wynoszącym", false},
                 {averageSpread, true},
                 {L".", false}},
                regularFont, boldFont, WindowScale::size(parent_, 6));
        } else {
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds, nextLine,
                {{L"Sygnał nie odnotował ani zysku, ani straty w najlepszym możliwym przypadku w ciągu 20 najbliższych minut przy spreadzie wynoszącym", false},
                 {averageSpread, true},
                 {L".", false}},
                regularFont, boldFont, WindowScale::size(parent_, 6));
        }
    }

    nextLine += WindowScale::size(parent_, 16);
    if (!details_.potentialCalculated ||
        details_.bestCandle60Minute.empty() ||
        details_.saldo60.empty() ||
        details_.deal100Pln60.empty()) {
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Wynik agregowany dla 60 minut jest jeszcze niedostępny.", false}},
            regularFont, boldFont, WindowScale::size(parent_, 6));
    } else {
        const int sign60 = decimalSign(details_.deal100Pln60);
        if (sign60 == 2) {
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds, nextLine,
                {{L"Wartość wyniku dla 60 minut jest nieprawidłowa.", false}},
                regularFont, boldFont, WindowScale::size(parent_, 6));
        } else {
            std::wstring bestCandle60Minute;
            std::wstring saldo60;
            std::wstring deal100Pln60;
            if (!convertUtf8ToWide(
                    details_.bestCandle60Minute, bestCandle60Minute)) {
                bestCandle60Minute = L"--";
            }
            if (!convertUtf8ToWide(details_.saldo60, saldo60)) {
                saldo60 = L"--";
            }
            if (!convertUtf8ToWide(details_.deal100Pln60, deal100Pln60)) {
                deal100Pln60 = L"--";
            }
            const COLORREF resultColor60 = sign60 > 0
                ? RGB(0, 128, 0)
                : (sign60 < 0 ? RGB(200, 0, 0) : RGB(0, 0, 0));
            if (sign60 == 0) {
                nextLine = drawWrappedParagraph(
                    deviceContext, textBounds, nextLine,
                    {{L"Saldo agregowane dla 60 minut wyniosło", false},
                     {saldo60, true, resultColor60},
                     {L".", false}},
                    regularFont, boldFont, WindowScale::size(parent_, 6));
            } else {
                nextLine = drawWrappedParagraph(
                    deviceContext, textBounds, nextLine,
                    {{L"Najkorzystniejsza świeca w ciągu 60 minut była świecą nr", false},
                     {bestCandle60Minute, true},
                     {L"; saldo wyniosło", false},
                     {saldo60, true, resultColor60},
                     {L".", false}},
                    regularFont, boldFont, WindowScale::size(parent_, 6));
                nextLine = drawWrappedParagraph(
                    deviceContext, textBounds,
                    nextLine + WindowScale::size(parent_, 8),
                    {{L"Szacowany wynik przy zaangażowaniu 100 zł wyniósł", false},
                     {deal100Pln60, true, resultColor60},
                     {L"zł.", false}},
                    regularFont, boldFont, WindowScale::size(parent_, 6));
            }
        }
    }

    RECT chartArea = clientArea;
    chartArea.top = std::min(
        chartArea.bottom,
        nextLine + WindowScale::size(parent_, 8));
    chartArea.bottom = std::max(
        chartArea.top,
        clientArea.bottom -
            WindowScale::size(parent_, pageButtonHeight + 36));
    drawPotentialChart(deviceContext, chartArea);

    SelectObject(deviceContext, previousFont);
    DeleteObject(regularFont);
    DeleteObject(boldFont);
}

// Front
/**
 * Rysuje linię salda, podziałkę osi i przerwy odpowiadające brakującym świecom.
 */
void SignalsPage::drawPotentialChart(
    HDC deviceContext, RECT chartArea) const {
    const std::size_t candleCount = std::min(
        chartWindowMinutes_, details_.candleBalances.size());
    const std::wstring chartTitle =
        L"Wykres salda — " + std::to_wstring(candleCount) + L" minut";
    RECT titleBounds = chartArea;
    titleBounds.bottom =
        titleBounds.top + WindowScale::size(parent_, 24);
    DrawTextW(
        deviceContext, chartTitle.c_str(), -1, &titleBounds,
        DT_CENTER | DT_VCENTER | DT_SINGLELINE);

    RECT messageBounds = chartArea;
    messageBounds.top += WindowScale::size(parent_, 26);
    if (!details_.potentialCalculated) {
        DrawTextW(
            deviceContext,
            L"Wykres będzie dostępny po zebraniu danych z 60 minut.",
            -1, &messageBounds, DT_CENTER | DT_VCENTER | DT_WORDBREAK);
        return;
    }

    std::vector<std::optional<double>> values(candleCount);
    double minimumValue = 0.0;
    double maximumValue = 0.0;
    bool hasValues = false;
    for (std::size_t index = 0; index < candleCount; ++index) {
        values[index] = parseChartValue(details_.candleBalances[index]);
        if (!values[index]) {
            continue;
        }
        minimumValue = std::min(minimumValue, *values[index]);
        maximumValue = std::max(maximumValue, *values[index]);
        hasValues = true;
    }
    if (!hasValues) {
        DrawTextW(
            deviceContext,
            L"Brak dostępnych sald w wybranym okresie.",
            -1, &messageBounds, DT_CENTER | DT_VCENTER | DT_WORDBREAK);
        return;
    }

    if (minimumValue == 0.0 && maximumValue == 0.0) {
        minimumValue = -0.00005;
        maximumValue = 0.00005;
    }
    const double valueRange = maximumValue - minimumValue;
    const double rawTickStep = valueRange / 5.0;
    const double tickMagnitude = std::pow(
        10.0, std::floor(std::log10(rawTickStep)));
    const double normalizedTick = rawTickStep / tickMagnitude;
    const double tickMultiplier = normalizedTick <= 1.0 ? 1.0
        : normalizedTick <= 2.0 ? 2.0
        : normalizedTick <= 5.0 ? 5.0
                                : 10.0;
    const double tickStep = tickMultiplier * tickMagnitude;
    const double axisMinimum =
        std::floor(minimumValue / tickStep) * tickStep;
    const double axisMaximum =
        std::ceil(maximumValue / tickStep) * tickStep;

    RECT plotArea{
        chartArea.left + WindowScale::size(parent_, 92),
        chartArea.top + WindowScale::size(parent_, 34),
        chartArea.right - WindowScale::size(parent_, 20),
        chartArea.bottom - WindowScale::size(parent_, 48)
    };
    if (plotArea.right - plotArea.left < WindowScale::size(parent_, 120) ||
        plotArea.bottom - plotArea.top < WindowScale::size(parent_, 80)) {
        DrawTextW(
            deviceContext, L"Zwiększ rozmiar okna, aby wyświetlić wykres.",
            -1, &messageBounds, DT_CENTER | DT_VCENTER | DT_WORDBREAK);
        return;
    }

    RECT yAxisTitleBounds{
        chartArea.left,
        plotArea.top - WindowScale::size(parent_, 19),
        plotArea.left - WindowScale::size(parent_, 8),
        plotArea.top
    };
    DrawTextW(
        deviceContext, L"Saldo", -1, &yAxisTitleBounds,
        DT_RIGHT | DT_VCENTER | DT_SINGLELINE);

    HPEN gridPen = CreatePen(PS_SOLID, 1, RGB(220, 220, 220));
    HPEN axisPen = CreatePen(PS_SOLID, 1, RGB(80, 80, 80));
    HPEN linePen = CreatePen(
        PS_SOLID, WindowScale::size(parent_, 2), RGB(35, 105, 180));
    if (gridPen == nullptr || axisPen == nullptr || linePen == nullptr) {
        if (gridPen != nullptr) {
            DeleteObject(gridPen);
        }
        if (axisPen != nullptr) {
            DeleteObject(axisPen);
        }
        if (linePen != nullptr) {
            DeleteObject(linePen);
        }
        DrawTextW(
            deviceContext, L"Nie udało się narysować wykresu salda.",
            -1, &messageBounds, DT_CENTER | DT_VCENTER | DT_WORDBREAK);
        return;
    }

    const HGDIOBJ originalPen = SelectObject(deviceContext, gridPen);
    SetBkMode(deviceContext, TRANSPARENT);
    const LONG labelHeight = WindowScale::size(parent_, 18);
    for (double tick = axisMinimum;
         tick <= axisMaximum + tickStep * 1e-8;
         tick += tickStep) {
        const double normalizedValue =
            (tick - axisMinimum) / (axisMaximum - axisMinimum);
        const LONG y = plotArea.bottom - static_cast<LONG>(
            normalizedValue * (plotArea.bottom - plotArea.top));
        SelectObject(
            deviceContext,
            std::abs(tick) < tickStep * 1e-8 ? axisPen : gridPen);
        MoveToEx(deviceContext, plotArea.left, y, nullptr);
        LineTo(deviceContext, plotArea.right, y);

        const std::wstring tickLabel = formatChartValue(tick, tickStep);
        RECT labelBounds{
            chartArea.left,
            y - labelHeight / 2,
            plotArea.left - WindowScale::size(parent_, 8),
            y + labelHeight / 2
        };
        DrawTextW(
            deviceContext, tickLabel.c_str(), -1, &labelBounds,
            DT_RIGHT | DT_VCENTER | DT_SINGLELINE);
    }

    SelectObject(deviceContext, axisPen);
    MoveToEx(deviceContext, plotArea.left, plotArea.top, nullptr);
    LineTo(deviceContext, plotArea.left, plotArea.bottom);
    LineTo(deviceContext, plotArea.right, plotArea.bottom);
    const std::size_t xTickInterval = candleCount == 20 ? 5 : 10;
    for (std::size_t index = 0; index < candleCount; ++index) {
        const bool isLabelled =
            index == 0 || index + 1 == candleCount ||
            (index + 1) % xTickInterval == 0;
        if (!isLabelled) {
            continue;
        }
        const LONG x = plotArea.left + static_cast<LONG>(
            index * static_cast<std::size_t>(
                plotArea.right - plotArea.left) /
            std::max<std::size_t>(1, candleCount - 1));
        MoveToEx(deviceContext, x, plotArea.bottom, nullptr);
        LineTo(
            deviceContext, x,
            plotArea.bottom + WindowScale::size(parent_, 4));
        const std::wstring tickLabel = std::to_wstring(index + 1);
        RECT labelBounds{
            x - WindowScale::size(parent_, 18),
            plotArea.bottom + WindowScale::size(parent_, 4),
            x + WindowScale::size(parent_, 18),
            plotArea.bottom + WindowScale::size(parent_, 22)
        };
        DrawTextW(
            deviceContext, tickLabel.c_str(), -1, &labelBounds,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    }

    const std::wstring xAxisTitle = L"Numer świecy M1";
    RECT xAxisBounds = chartArea;
    xAxisBounds.top =
        plotArea.bottom + WindowScale::size(parent_, 22);
    DrawTextW(
        deviceContext, xAxisTitle.c_str(), -1, &xAxisBounds,
        DT_CENTER | DT_TOP | DT_SINGLELINE);

    SelectObject(deviceContext, linePen);
    std::vector<POINT> lineSegment;
    const double plottedRange = axisMaximum - axisMinimum;
    for (std::size_t index = 0; index < candleCount; ++index) {
        if (!values[index]) {
            if (lineSegment.size() > 1) {
                Polyline(
                    deviceContext, lineSegment.data(),
                    static_cast<int>(lineSegment.size()));
            }
            lineSegment.clear();
            continue;
        }
        const LONG x = plotArea.left + static_cast<LONG>(
            index * static_cast<std::size_t>(
                plotArea.right - plotArea.left) /
            std::max<std::size_t>(1, candleCount - 1));
        const LONG y = plotArea.bottom - static_cast<LONG>(
            ((*values[index] - axisMinimum) / plottedRange) *
            (plotArea.bottom - plotArea.top));
        lineSegment.push_back({x, y});
        SetPixelV(deviceContext, x, y, RGB(35, 105, 180));
    }
    if (lineSegment.size() > 1) {
        Polyline(
            deviceContext, lineSegment.data(),
            static_cast<int>(lineSegment.size()));
    }

    SelectObject(deviceContext, originalPen);
    DeleteObject(gridPen);
    DeleteObject(axisPen);
    DeleteObject(linePen);
}
