#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>

#include "SignalsPage.h"
#include "ErrorLogger.h"
#include "../WindowScale.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <cmath>
#include <cstdio>
#include <iomanip>
#include <locale>
#include <map>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

namespace {

constexpr int previousPageButtonId = 1301;
constexpr int nextPageButtonId = 1302;
constexpr int detailsButtonIdBase = 1400;
constexpr int backButtonId = 1415;
constexpr int chart20ButtonId = 1416;
constexpr int chart60ButtonId = 1417;
constexpr int fromDateLabelId = 1800;
constexpr int toDateLabelId = 1801;
constexpr int fromDatePickerId = 1802;
constexpr int toDatePickerId = 1803;
constexpr int generateButtonId = 1804;
constexpr int firstFilterButtonId = 1810;
constexpr int firstFilterListId = 1820;
constexpr int filterButtonHeight = 24;
constexpr int filterListHeight = 90;
constexpr int filterButtonGap = 6;
constexpr int filterMargin = 8;
constexpr int filterCount = 4;
constexpr int filterFontHeight = 9;
constexpr int filterHeaderHeight = 16;
constexpr int datePickerHeight = 24;
constexpr int datePickerWidth = 128;
constexpr int generateButtonWidth = 88;
constexpr int filterControlTop = 6;
constexpr int pageButtonWidth = 112;
constexpr int pageButtonHeight = 36;
constexpr int navigationButtonWidth = 24;
constexpr int navigationButtonHeight = 16;
constexpr int navigationLabelWidth = 120;
constexpr int navigationLabelHeight = 16;
constexpr int detailsButtonHeight = 22;
constexpr int pageContentBottomMargin = navigationButtonHeight + 32;
constexpr int signalColumnWidths[] = {14, 10, 14, 32, 18, 12};
constexpr std::array<const char*, filterCount> signalFilterKeys{{
    "product", "algorithm", "ai_decision", "deal_20_sign"
}};
constexpr std::array<const wchar_t*, filterCount> signalFilterLabels{{
    L"Produkt", L"Algorytm", L"Decyzja AI", L"Wynik 20 min"
}};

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
 * Oblicza początek tabeli, zostawiając miejsce na otwartą listę filtrów.
 */
LONG calculateSignalTableTop(HWND parent, bool hasOpenFilter) {
    const LONG labelTop = WindowScale::size(parent, filterControlTop);
    const LONG labelHeight = WindowScale::size(parent, filterHeaderHeight);
    const LONG pickerHeight = WindowScale::size(parent, datePickerHeight);
    const LONG controlGap = WindowScale::size(parent, filterButtonGap);
    const LONG filterButtonHeightScaled =
        WindowScale::size(parent, filterButtonHeight);
    LONG tableTop =
        labelTop + labelHeight + pickerHeight + controlGap +
        filterButtonHeightScaled + controlGap;
    if (hasOpenFilter) {
        tableTop += WindowScale::size(parent, filterListHeight) + controlGap;
    }
    return tableTop;
}

/**
 * Formatuje datę kontrolki Windows do formatu YYYY-MM-DD używanego przez API.
 */
std::string formatDate(const SYSTEMTIME& date) {
    char formattedDate[11]{};
    std::snprintf(
        formattedDate, sizeof(formattedDate), "%04u-%02u-%02u",
        static_cast<unsigned int>(date.wYear),
        static_cast<unsigned int>(date.wMonth),
        static_cast<unsigned int>(date.wDay));
    return formattedDate;
}

/**
 * Rysuje JSON decyzji z zielonym TAK i czerwonym NIE w jednym wierszu.
 */
void drawAiDecisions(
    HDC deviceContext,
    const std::string& json,
    RECT bounds) {
    std::wstring wideJson;
    if (!convertUtf8ToWide(json, wideJson)) {
        SetTextColor(deviceContext, RGB(0, 0, 0));
        DrawTextW(
            deviceContext, L"Nieprawidłowy JSON", -1, &bounds,
            DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
        return;
    }

    const int savedContext = SaveDC(deviceContext);
    if (savedContext != 0) {
        IntersectClipRect(
            deviceContext, bounds.left, bounds.top,
            bounds.right, bounds.bottom);
    }
    TEXTMETRICW textMetrics{};
    GetTextMetricsW(deviceContext, &textMetrics);
    const LONG textY = bounds.top + std::max<LONG>(
        0, (bounds.bottom - bounds.top - textMetrics.tmHeight) / 2);
    LONG textX = bounds.left;
    std::size_t textStart = 0;
    while (textStart < wideJson.size()) {
        const std::size_t yesPosition = wideJson.find(L"TAK", textStart);
        const std::size_t noPosition = wideJson.find(L"NIE", textStart);
        const bool hasYes = yesPosition != std::wstring::npos;
        const bool hasNo = noPosition != std::wstring::npos;
        const std::size_t decisionPosition =
            !hasYes ? noPosition
            : !hasNo ? yesPosition
            : std::min(yesPosition, noPosition);
        if (decisionPosition == std::wstring::npos) {
            const std::wstring remaining = wideJson.substr(textStart);
            SetTextColor(deviceContext, RGB(0, 0, 0));
            TextOutW(
                deviceContext, textX, textY, remaining.c_str(),
                static_cast<int>(remaining.size()));
            break;
        }

        const std::wstring prefix =
            wideJson.substr(textStart, decisionPosition - textStart);
        SetTextColor(deviceContext, RGB(0, 0, 0));
        if (!prefix.empty()) {
            TextOutW(
                deviceContext, textX, textY, prefix.c_str(),
                static_cast<int>(prefix.size()));
            SIZE prefixSize{};
            GetTextExtentPoint32W(
                deviceContext, prefix.c_str(),
                static_cast<int>(prefix.size()), &prefixSize);
            textX += prefixSize.cx;
        }

        const bool isYes = decisionPosition == yesPosition;
        const std::wstring_view decision = isYes ? L"TAK" : L"NIE";
        SetTextColor(
            deviceContext,
            isYes ? RGB(0, 128, 0) : RGB(200, 0, 0));
        TextOutW(
            deviceContext, textX, textY, decision.data(),
            static_cast<int>(decision.size()));
        SIZE decisionSize{};
        GetTextExtentPoint32W(
            deviceContext, decision.data(),
            static_cast<int>(decision.size()), &decisionSize);
        textX += decisionSize.cx;
        textStart = decisionPosition + decision.size();
    }
    if (savedContext != 0) {
        RestoreDC(deviceContext, savedContext);
    }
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
    if (filterFont_ != nullptr) {
        DeleteObject(filterFont_);
    }
}

/**
 * Tworzy przyciski paginacji widoku sygnałów.
 */
bool SignalsPage::create(HINSTANCE instance, HWND parent) {
    instance_ = instance;
    parent_ = parent;
    INITCOMMONCONTROLSEX commonControls{};
    commonControls.dwSize = sizeof(commonControls);
    commonControls.dwICC = ICC_DATE_CLASSES;
    if (!InitCommonControlsEx(&commonControls)) {
        return false;
    }

    filterButtons_.resize(filterCount, nullptr);
    filterLists_.resize(filterCount, nullptr);
    openFilterLists_.resize(filterCount, false);

    fromDateLabel_ = CreateWindowExW(
        0, L"STATIC", L"Data od", WS_CHILD | SS_LEFT,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(fromDateLabelId)),
        instance, nullptr);
    fromDatePicker_ = CreateWindowExW(
        0, DATETIMEPICK_CLASSW, L"",
        WS_CHILD | WS_TABSTOP | DTS_SHORTDATECENTURYFORMAT,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(fromDatePickerId)),
        instance, nullptr);
    toDateLabel_ = CreateWindowExW(
        0, L"STATIC", L"Data do", WS_CHILD | SS_LEFT,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(toDateLabelId)),
        instance, nullptr);
    toDatePicker_ = CreateWindowExW(
        0, DATETIMEPICK_CLASSW, L"",
        WS_CHILD | WS_TABSTOP | DTS_SHORTDATECENTURYFORMAT,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(toDatePickerId)),
        instance, nullptr);
    generateButton_ = CreateWindowExW(
        0, L"BUTTON", L"Generuj",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(generateButtonId)),
        instance, nullptr);
    if (fromDateLabel_ == nullptr || fromDatePicker_ == nullptr ||
        toDateLabel_ == nullptr || toDatePicker_ == nullptr ||
        generateButton_ == nullptr) {
        return false;
    }

    constexpr wchar_t dateFormat[] = L"dd.MM.yyyy";
    if (!SendMessageW(
            fromDatePicker_, DTM_SETFORMATW, 0,
            reinterpret_cast<LPARAM>(dateFormat)) ||
        !SendMessageW(
            toDatePicker_, DTM_SETFORMATW, 0,
            reinterpret_cast<LPARAM>(dateFormat))) {
        return false;
    }

    for (std::size_t index = 0; index < filterCount; ++index) {
        filterButtons_[index] = CreateWindowExW(
            0, L"BUTTON", signalFilterLabels[index],
            WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
            0, 0, 0, 0, parent_,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(
                firstFilterButtonId + static_cast<int>(index))),
            instance, nullptr);
        filterLists_[index] = CreateWindowExW(
            0, L"LISTBOX", L"",
            WS_CHILD | WS_VSCROLL | WS_HSCROLL | WS_BORDER |
                LBS_EXTENDEDSEL | LBS_NOTIFY | LBS_HASSTRINGS,
            0, 0, 0, 0, parent_,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(
                firstFilterListId + static_cast<int>(index))),
            instance, nullptr);
        if (filterButtons_[index] == nullptr ||
            filterLists_[index] == nullptr) {
            return false;
        }
    }

    previousPageButton_ = CreateWindowExW(
        0, L"BUTTON", L"←",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, WindowScale::size(parent_, navigationButtonWidth),
        WindowScale::size(parent_, navigationButtonHeight),
        parent_, reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(previousPageButtonId)),
        instance, nullptr);
    if (previousPageButton_ == nullptr) {
        return false;
    }

    nextPageButton_ = CreateWindowExW(
        0, L"BUTTON", L"→",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, WindowScale::size(parent_, navigationButtonWidth),
        WindowScale::size(parent_, navigationButtonHeight),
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
    loadFilterOptions();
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
    if (notificationCode == LBN_SELCHANGE) {
        return controlId >= firstFilterListId &&
            controlId < firstFilterListId + filterCount;
    }
    if (notificationCode != BN_CLICKED) {
        return false;
    }

    if (controlId == generateButtonId) {
        generateReport();
        return true;
    }
    if (controlId >= firstFilterButtonId &&
        controlId < firstFilterButtonId + filterCount) {
        const std::size_t filterIndex =
            static_cast<std::size_t>(controlId - firstFilterButtonId);
        const bool willOpen = !openFilterLists_[filterIndex];
        std::fill(openFilterLists_.begin(), openFilterLists_.end(), false);
        openFilterLists_[filterIndex] = willOpen;
        positionControls();
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return true;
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
    const int actionButtonWidth =
        WindowScale::size(parent_, pageButtonWidth);
    const int actionButtonHeight =
        WindowScale::size(parent_, pageButtonHeight);
    const int navigationButtonWidthScaled =
        WindowScale::size(parent_, navigationButtonWidth);
    const int navigationButtonHeightScaled =
        WindowScale::size(parent_, navigationButtonHeight);
    const int sideMargin = WindowScale::size(parent_, 8);
    const int bottomMargin = WindowScale::size(parent_, 16);
    const int buttonGap = WindowScale::size(parent_, 8);
    const int actionButtonY = std::max(
        0, clientHeight - actionButtonHeight - bottomMargin);
    const int navigationButtonY = std::max(
        0, clientHeight - navigationButtonHeightScaled - bottomMargin);
    const int filterMarginScaled = WindowScale::size(parent_, filterMargin);
    const int filterGapScaled = WindowScale::size(parent_, filterButtonGap);
    const int labelTop = WindowScale::size(parent_, filterControlTop);
    const int labelHeightScaled =
        WindowScale::size(parent_, filterHeaderHeight);
    const int pickerHeightScaled =
        WindowScale::size(parent_, datePickerHeight);
    const int pickerWidthScaled =
        WindowScale::size(parent_, datePickerWidth);
    const int pickerY = labelTop + labelHeightScaled;
    const int generateWidthScaled =
        WindowScale::size(parent_, generateButtonWidth);
    const int filterTop =
        pickerY + pickerHeightScaled + filterGapScaled;
    const int filterButtonHeightScaled =
        WindowScale::size(parent_, filterButtonHeight);
    const int filterListHeightScaled =
        WindowScale::size(parent_, filterListHeight);
    const int filterAreaWidth =
        std::max(1, clientWidth - 2 * filterMarginScaled);
    const int filterButtonWidth = std::max(
        1, (filterAreaWidth -
            filterGapScaled * (filterCount - 1)) / filterCount);

    MoveWindow(
        fromDateLabel_, filterMarginScaled, labelTop,
        pickerWidthScaled, labelHeightScaled, TRUE);
    MoveWindow(
        fromDatePicker_, filterMarginScaled, pickerY,
        pickerWidthScaled, pickerHeightScaled, TRUE);
    const int toDateX =
        filterMarginScaled + pickerWidthScaled + filterGapScaled;
    MoveWindow(
        toDateLabel_, toDateX, labelTop,
        pickerWidthScaled, labelHeightScaled, TRUE);
    MoveWindow(
        toDatePicker_, toDateX, pickerY,
        pickerWidthScaled, pickerHeightScaled, TRUE);
    const int generateX = toDateX + pickerWidthScaled + filterGapScaled;
    MoveWindow(
        generateButton_, generateX, labelTop,
        generateWidthScaled,
        labelHeightScaled + pickerHeightScaled, TRUE);

    for (std::size_t index = 0; index < filterCount; ++index) {
        const int x = filterMarginScaled +
            static_cast<int>(index) *
                (filterButtonWidth + filterGapScaled);
        MoveWindow(
            filterButtons_[index], x, filterTop,
            filterButtonWidth, filterButtonHeightScaled, TRUE);
        MoveWindow(
            filterLists_[index], x,
            filterTop + filterButtonHeightScaled + filterGapScaled,
            filterButtonWidth, filterListHeightScaled, TRUE);
    }

    if (backButton_ != nullptr) {
        MoveWindow(
            backButton_, std::max(0, (clientWidth -
                (3 * actionButtonWidth + 2 * buttonGap)) / 2),
            actionButtonY, actionButtonWidth, actionButtonHeight, TRUE);
    }
    const int chartButtonsLeft = std::max(
        0, (clientWidth -
            (3 * actionButtonWidth + 2 * buttonGap)) / 2);
    if (chart20Button_ != nullptr) {
        MoveWindow(
            chart20Button_,
            chartButtonsLeft + actionButtonWidth + buttonGap,
            actionButtonY, actionButtonWidth, actionButtonHeight, TRUE);
    }
    if (chart60Button_ != nullptr) {
        MoveWindow(
            chart60Button_,
            chartButtonsLeft + 2 * (actionButtonWidth + buttonGap),
            actionButtonY, actionButtonWidth, actionButtonHeight, TRUE);
    }
    if (previousPageButton_ != nullptr) {
        MoveWindow(
            previousPageButton_, sideMargin, navigationButtonY,
            navigationButtonWidthScaled, navigationButtonHeightScaled, TRUE);
    }
    if (nextPageButton_ != nullptr) {
        MoveWindow(
            nextPageButton_,
            std::max(
                sideMargin,
                clientWidth - navigationButtonWidthScaled - sideMargin),
            navigationButtonY, navigationButtonWidthScaled,
            navigationButtonHeightScaled, TRUE);
    }

    std::vector<HWND> controls{
        previousPageButton_, nextPageButton_, backButton_,
        chart20Button_, chart60Button_};
    controls.insert(
        controls.end(), detailsButtons_.begin(), detailsButtons_.end());
    WindowScale::updateFont(
        parent_, buttonFont_, buttonFontHeight_, 14, controls);
    std::vector<HWND> filterControls{
        fromDateLabel_, fromDatePicker_, toDateLabel_, toDatePicker_,
        generateButton_};
    filterControls.insert(
        filterControls.end(), filterButtons_.begin(), filterButtons_.end());
    filterControls.insert(
        filterControls.end(), filterLists_.begin(), filterLists_.end());
    WindowScale::updateFont(
        parent_, filterFont_, filterFontHeight_,
        filterFontHeight, filterControls);
    for (HWND list : filterLists_) {
        SendMessageW(
            list, WM_SETFONT, reinterpret_cast<WPARAM>(filterFont_), TRUE);
    }

    const bool hasOpenFilter = std::any_of(
        openFilterLists_.begin(), openFilterLists_.end(),
        [](bool isOpen) { return isOpen; });
    const LONG tableTop =
        calculateSignalTableTop(parent_, hasOpenFilter);
    const LONG contentBottom = std::max<LONG>(
        tableTop,
        clientHeight -
            WindowScale::size(parent_, pageContentBottomMargin));
    const LONG rowHeight = std::max<LONG>(
        1, (contentBottom - tableTop) /
                static_cast<LONG>(signals_.size() + 1));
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
        const LONG rowTop = tableTop +
            rowHeight * static_cast<LONG>(index + 1);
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
        RECT messageArea = clientArea;
        const bool hasOpenFilter = std::any_of(
            openFilterLists_.begin(), openFilterLists_.end(),
            [](bool isOpen) { return isOpen; });
        messageArea.top += calculateSignalTableTop(parent_, hasOpenFilter);
        messageArea.bottom -= WindowScale::size(
            parent_, pageContentBottomMargin);
        WindowScale::drawText(
            deviceContext, parent_, wideMessage, messageArea,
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
    const bool hasOpenFilter = std::any_of(
        openFilterLists_.begin(), openFilterLists_.end(),
        [](bool isOpen) { return isOpen; });
    tableArea.top += calculateSignalTableTop(parent_, hasOpenFilter);
    tableArea.bottom = std::max(
        tableArea.top,
        tableArea.bottom - WindowScale::size(parent_, pageContentBottomMargin));
    const LONG rowHeight = std::max<LONG>(
        1, (tableArea.bottom - tableArea.top) /
               static_cast<LONG>(signals_.size() + 1));
    const wchar_t* columnNames[] = {
        L"Czas (Polska)", L"Produkt", L"Algorytm", L"Weryfikacja AI",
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
            const LONG columnWidth =
                totalWidth * signalColumnWidths[column] / 100;
            const LONG padding = WindowScale::size(parent_, 2);
            RECT cell{
                columnLeft + padding, rowTop,
                columnLeft + columnWidth - padding,
                rowTop + rowHeight};
            if (column == 3) {
                drawAiDecisions(deviceContext, signal.aiDecision, cell);
            } else {
                if (column == 4) {
                    const int sign =
                        decimalSign(signal.maxProfitAfter20Minutes);
                    SetTextColor(
                        deviceContext,
                        sign > 0 ? RGB(0, 128, 0)
                        : sign < 0 ? RGB(200, 0, 0)
                        : sign == 0 ? RGB(128, 128, 128)
                                    : RGB(0, 0, 0));
                } else {
                    SetTextColor(deviceContext, RGB(0, 0, 0));
                }
                drawCell(deviceContext, wideValue, cell);
            }
            columnLeft += columnWidth;
        }

        rowTop += rowHeight;
    }

    SetTextColor(deviceContext, RGB(0, 0, 0));
    const std::wstring pageLabel =
        L"Strona " + std::to_wstring(currentPage_ + 1) + L" z " +
        std::to_wstring(std::max<std::size_t>(1, pageCount_));
    const LONG pageLabelWidth =
        WindowScale::size(parent_, navigationLabelWidth);
    const LONG pageLabelHeight =
        WindowScale::size(parent_, navigationLabelHeight);
    const LONG pageLabelLeft =
        clientArea.left +
        (clientArea.right - clientArea.left - pageLabelWidth) / 2;
    RECT pageBounds{
        pageLabelLeft,
        clientArea.bottom - WindowScale::size(parent_, 32),
        pageLabelLeft + pageLabelWidth,
        clientArea.bottom - WindowScale::size(parent_, 32) + pageLabelHeight
    };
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
    std::size_t receivedPageCount = 1;
    std::string error;
    if (!CandleHistoryClient::fetchSignalPage(
            appliedStartDate_, appliedEndDate_, currentPage_, appliedFilters_,
            receivedSignals, receivedHasNextPage, receivedPageCount, error)) {
        signals_.clear();
        hasNextPage_ = false;
        pageCount_ = 1;
        ErrorLogger::error(error);
        status_ = std::move(error);
        createDetailsButtons();
        positionControls();
        return;
    }

    signals_ = std::move(receivedSignals);
    hasNextPage_ = receivedHasNextPage;
    pageCount_ = receivedPageCount;
    status_.clear();
    if (!createDetailsButtons()) {
        status_ = "Nie udało się utworzyć przycisków szczegółów.";
        ErrorLogger::error(status_);
    }
    positionControls();
}

/**
 * Pobiera opcje dynamiczne z API i dodaje dostępne decyzje oraz wyniki.
 */
bool SignalsPage::loadFilterOptions() {
    if (filterOptionsLoaded_) {
        return true;
    }

    std::map<std::string, std::vector<TransactionReportFilterOption>>
        receivedOptions;
    std::string error;
    if (!CandleHistoryClient::fetchSignalReportOptions(
            receivedOptions, error)) {
        ErrorLogger::error(error);
        return false;
    }
    receivedOptions["ai_decision"] = {
        {"waiting", "Oczekuje"},
        {"any_yes", "Jakiekolwiek: TAK"},
        {"any_no", "Jakikolwiek: NIE"},
        {"all_yes", "Wszystkie: TAK"},
        {"all_no", "Wszystkie: NIE"},
    };
    receivedOptions["deal_20_sign"] = {
        {"positive", "Dodatnia (0 i więcej)"},
        {"negative", "Ujemna"},
    };

    for (std::size_t filterIndex = 0;
         filterIndex < signalFilterKeys.size(); ++filterIndex) {
        const auto options = receivedOptions.find(
            signalFilterKeys[filterIndex]);
        if (options == receivedOptions.end()) {
            error = "Lokalne API nie zwróciło opcji filtra sygnałów.";
            ErrorLogger::error(error);
            return false;
        }

        SendMessageW(filterLists_[filterIndex], LB_RESETCONTENT, 0, 0);
        for (const TransactionReportFilterOption& option : options->second) {
            std::wstring wideLabel;
            if (!convertUtf8ToWide(option.label, wideLabel)) {
                error = "Nie można wyświetlić opcji filtra sygnałów.";
                ErrorLogger::error(error);
                return false;
            }
            const LRESULT itemIndex = SendMessageW(
                filterLists_[filterIndex], LB_ADDSTRING, 0,
                reinterpret_cast<LPARAM>(wideLabel.c_str()));
            if (itemIndex == LB_ERR || itemIndex == LB_ERRSPACE) {
                error = "Nie udało się dodać opcji filtra sygnałów.";
                ErrorLogger::error(error);
                return false;
            }
        }
    }

    filterOptions_ = std::move(receivedOptions);
    filterOptionsLoaded_ = true;
    return true;
}

/**
 * Sprawdza daty i zaznaczenia filtrów, a potem pobiera pierwszą stronę.
 */
void SignalsPage::generateReport() {
    SYSTEMTIME startDate{};
    SYSTEMTIME endDate{};
    if (SendMessageW(
            fromDatePicker_, DTM_GETSYSTEMTIME, 0,
            reinterpret_cast<LPARAM>(&startDate)) != GDT_VALID ||
        SendMessageW(
            toDatePicker_, DTM_GETSYSTEMTIME, 0,
            reinterpret_cast<LPARAM>(&endDate)) != GDT_VALID) {
        status_ = "Nie udało się odczytać wybranego zakresu dat.";
        InvalidateRect(parent_, nullptr, TRUE);
        return;
    }

    appliedStartDate_ = formatDate(startDate);
    appliedEndDate_ = formatDate(endDate);
    if (appliedEndDate_ < appliedStartDate_) {
        status_ = "Data „do” nie może być wcześniejsza niż data „od”.";
        InvalidateRect(parent_, nullptr, TRUE);
        return;
    }

    std::map<std::string, std::vector<std::string>> selectedFilters;
    for (std::size_t filterIndex = 0;
         filterIndex < signalFilterKeys.size(); ++filterIndex) {
        const LRESULT selectedCount = SendMessageW(
            filterLists_[filterIndex], LB_GETSELCOUNT, 0, 0);
        if (selectedCount == LB_ERR) {
            status_ = "Nie udało się odczytać zaznaczeń filtrów.";
            ErrorLogger::error(status_);
            InvalidateRect(parent_, nullptr, TRUE);
            return;
        }
        if (selectedCount == 0) {
            continue;
        }

        std::vector<int> selectedIndexes(
            static_cast<std::size_t>(selectedCount));
        if (SendMessageW(
                filterLists_[filterIndex], LB_GETSELITEMS,
                static_cast<WPARAM>(selectedIndexes.size()),
                reinterpret_cast<LPARAM>(selectedIndexes.data())) ==
            LB_ERR) {
            status_ = "Nie udało się odczytać zaznaczonych opcji filtrów.";
            ErrorLogger::error(status_);
            InvalidateRect(parent_, nullptr, TRUE);
            return;
        }

        const auto& availableOptions =
            filterOptions_.at(signalFilterKeys[filterIndex]);
        for (const int selectedIndex : selectedIndexes) {
            if (selectedIndex < 0 ||
                static_cast<std::size_t>(selectedIndex) >=
                    availableOptions.size()) {
                status_ = "Lista filtra zawiera nieprawidłową opcję.";
                ErrorLogger::error(status_);
                InvalidateRect(parent_, nullptr, TRUE);
                return;
            }
            selectedFilters[signalFilterKeys[filterIndex]].push_back(
                availableOptions[static_cast<std::size_t>(selectedIndex)].value);
        }
    }

    appliedFilters_ = std::move(selectedFilters);
    currentPage_ = 0;
    status_.clear();
    std::fill(openFilterLists_.begin(), openFilterLists_.end(), false);
    loadCurrentPage();
    updateControls();
    InvalidateRect(parent_, nullptr, TRUE);
}

/**
 * Pokazuje lub ukrywa przyciski paginacji.
 */
void SignalsPage::updateControls() {
    const int filterVisibility =
        visible_ && !detailsVisible_ ? SW_SHOW : SW_HIDE;
    for (HWND control : {
             fromDateLabel_, fromDatePicker_, toDateLabel_,
             toDatePicker_, generateButton_}) {
        if (control != nullptr) {
            ShowWindow(control, filterVisibility);
        }
    }
    for (HWND button : filterButtons_) {
        if (button != nullptr) {
            ShowWindow(button, filterVisibility);
        }
    }
    for (std::size_t index = 0; index < filterLists_.size(); ++index) {
        if (filterLists_[index] != nullptr) {
            ShowWindow(
                filterLists_[index],
                visible_ && !detailsVisible_ && openFilterLists_[index]
                    ? SW_SHOW
                    : SW_HIDE);
        }
    }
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
        -WindowScale::size(parent_, 8), 0, 0, 0, FW_NORMAL,
        FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    HFONT boldFont = CreateFontW(
        -WindowScale::size(parent_, 8), 0, 0, 0, FW_BOLD,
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
    HFONT chartFont = CreateFontW(
        -WindowScale::size(parent_, 14), 0, 0, 0, FW_NORMAL,
        FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    if (chartFont == nullptr) {
        ErrorLogger::warning(
            "Nie udało się utworzyć czcionki wykresu szczegółów sygnału.");
    }

    const HGDIOBJ previousFont = SelectObject(deviceContext, boldFont);
    SetTextColor(deviceContext, RGB(0, 0, 0));
    RECT titleBounds = clientArea;
    titleBounds.bottom =
        titleBounds.top + WindowScale::size(parent_, 28);
    DrawTextW(
        deviceContext, L"Szczegóły sygnału", -1, &titleBounds,
        DT_CENTER | DT_VCENTER | DT_SINGLELINE);

    RECT textBounds = clientArea;
    textBounds.left += WindowScale::size(parent_, 24);
    textBounds.right -= WindowScale::size(parent_, 24);
    LONG nextLine = titleBounds.bottom + WindowScale::size(parent_, 8);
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
            regularFont, boldFont, WindowScale::size(parent_, 2));
    } else if (!has20MinuteResult) {
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Brak kompletnego wyniku dla okna 20-minutowego.", false}},
            regularFont, boldFont, WindowScale::size(parent_, 2));
    } else if (sign20 == 2) {
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Wartość wyniku 20-minutowego jest nieprawidłowa.", false}},
            regularFont, boldFont, WindowScale::size(parent_, 2));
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
                regularFont, boldFont, WindowScale::size(parent_, 2));
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds,
                nextLine + WindowScale::size(parent_, 3),
                {{L"Przy inwestycji 100 zł zysk wyniósł", false},
                 {deal, true, resultColor},
                 {L"przy spreadzie wynoszącym", false},
                 {averageSpread, true},
                 {L".", false}},
                regularFont, boldFont, WindowScale::size(parent_, 2));
        } else if (sign20 < 0) {
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds, nextLine,
                {{L"Najmniejsze odchylenie dla sygnału w ciągu ostatnich 20 minut wyniosło", false},
                 {saldo, true, resultColor},
                 {L"; wystąpiło w", false},
                 {bestCandle20Minute + L".", true},
                 {L"minucie.", false}},
                regularFont, boldFont, WindowScale::size(parent_, 2));
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds,
                nextLine + WindowScale::size(parent_, 3),
                {{L"Przy inwestycji 100 zł strata wyniosła", false},
                 {deal, true, resultColor},
                 {L"przy spreadzie wynoszącym", false},
                 {averageSpread, true},
                 {L".", false}},
                regularFont, boldFont, WindowScale::size(parent_, 2));
        } else {
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds, nextLine,
                {{L"Sygnał nie odnotował ani zysku, ani straty w najlepszym możliwym przypadku w ciągu 20 najbliższych minut przy spreadzie wynoszącym", false},
                 {averageSpread, true},
                 {L".", false}},
                regularFont, boldFont, WindowScale::size(parent_, 2));
        }
    }

    nextLine += WindowScale::size(parent_, 4);
    if (!details_.potentialCalculated ||
        details_.bestCandle60Minute.empty() ||
        details_.saldo60.empty() ||
        details_.deal100Pln60.empty()) {
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Wynik agregowany dla 60 minut jest jeszcze niedostępny.", false}},
            regularFont, boldFont, WindowScale::size(parent_, 2));
    } else {
        const int sign60 = decimalSign(details_.deal100Pln60);
        if (sign60 == 2) {
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds, nextLine,
                {{L"Wartość wyniku dla 60 minut jest nieprawidłowa.", false}},
                regularFont, boldFont, WindowScale::size(parent_, 2));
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
                    regularFont, boldFont, WindowScale::size(parent_, 2));
            } else {
                nextLine = drawWrappedParagraph(
                    deviceContext, textBounds, nextLine,
                    {{L"Najkorzystniejsza świeca w ciągu 60 minut była świecą nr", false},
                     {bestCandle60Minute, true},
                     {L"; saldo wyniosło", false},
                     {saldo60, true, resultColor60},
                     {L".", false}},
                    regularFont, boldFont, WindowScale::size(parent_, 2));
                nextLine = drawWrappedParagraph(
                    deviceContext, textBounds,
                    nextLine + WindowScale::size(parent_, 2),
                    {{L"Szacowany wynik przy zaangażowaniu 100 zł wyniósł", false},
                     {deal100Pln60, true, resultColor60},
                     {L"zł.", false}},
                    regularFont, boldFont, WindowScale::size(parent_, 2));
            }
        }
    }

    RECT chartArea = clientArea;
    chartArea.top = std::min(
        chartArea.bottom,
        nextLine + WindowScale::size(parent_, 2));
    chartArea.bottom = std::max(
        chartArea.top,
        clientArea.bottom -
            WindowScale::size(parent_, pageButtonHeight + 36));
    SelectObject(
        deviceContext,
        chartFont == nullptr ? previousFont : chartFont);
    drawPotentialChart(deviceContext, chartArea);
    SelectObject(deviceContext, previousFont);
    if (chartFont != nullptr) {
        DeleteObject(chartFont);
    }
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

    const std::string& averageSaldo = chartWindowMinutes_ == 20
        ? details_.averageSaldo20Minutes
        : details_.averageSaldo60Minutes;
    std::wstring averageValue;
    if (
        averageSaldo.empty() ||
        !convertUtf8ToWide(averageSaldo, averageValue)) {
        averageValue = L"--";
    } else {
        std::replace(
            averageValue.begin(), averageValue.end(), L'.', L',');
    }
    const std::wstring averageText =
        L"Średnie saldo\n" + averageValue;
    RECT averageBounds{
        chartArea.right - WindowScale::size(parent_, 124),
        chartArea.top + WindowScale::size(parent_, 26),
        chartArea.right - WindowScale::size(parent_, 4),
        std::max(
            chartArea.top + WindowScale::size(parent_, 26),
            chartArea.bottom - WindowScale::size(parent_, 42))
    };
    DrawTextW(
        deviceContext, averageText.c_str(), -1, &averageBounds,
        DT_CENTER | DT_VCENTER | DT_WORDBREAK);

    RECT messageBounds = chartArea;
    messageBounds.top += WindowScale::size(parent_, 26);
    messageBounds.right =
        averageBounds.left - WindowScale::size(parent_, 6);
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
        chartArea.right - WindowScale::size(parent_, 132),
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
