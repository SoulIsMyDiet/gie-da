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
#include <cwchar>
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
constexpr int aiVerificationToggleButtonId = 1418;
constexpr int aiReasonButtonIdBase = 2000;
constexpr int transactionLinkButtonIdBase = 2300;
constexpr std::size_t maxTransactionLinks = 8;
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
constexpr int filterCount = 7;
constexpr int filterFontHeight = 9;
constexpr int filterHeaderHeight = 16;
constexpr int datePickerHeight = 24;
constexpr int datePickerWidth = 128;
constexpr int generateButtonWidth = 88;
constexpr int filterControlTop = 6;
constexpr int pageButtonWidth = 112;
constexpr int pageButtonHeight = 36;
constexpr int aiVerificationToggleButtonWidth = 140;
constexpr int aiVerificationToggleButtonHeight = 20;
constexpr int minimumPotentialChartHeight = 120;
constexpr int navigationButtonWidth = 24;
constexpr int navigationButtonHeight = 16;
constexpr int navigationLabelWidth = 120;
constexpr int navigationLabelHeight = 16;
constexpr int detailsButtonHeight = 22;
constexpr int pageContentBottomMargin = navigationButtonHeight + 32;
constexpr COLORREF signalSummaryColor = RGB(0, 191, 255);
constexpr int signalColumnWidths[] = {13, 10, 14, 9, 29, 8, 9, 8};
// Algorytm zyskuje 50%; Decyzja AI zachowuje szerokość, a pozostałe
// filtry oddają po 10%.
constexpr std::array<int, filterCount> signalFilterWidthWeights{{
    9, 15, 10, 9, 9, 9, 9
}};
constexpr int signalFilterTotalWidthWeight = 70;
constexpr std::array<const char*, filterCount> signalFilterKeys{{
    "product", "algorithm", "ai_decision", "deal_20_sign",
    "signal_direction", "average_saldo_20_sign", "max_profit_20_sign"
}};
constexpr std::array<const wchar_t*, filterCount> signalFilterLabels{{
    L"Produkt", L"Algorytm", L"Decyzja AI", L"Wynik 20 min",
    L"Status sygnału", L"Średnie saldo (20 min)", L"Max zysk (20 min)"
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
 * Formatuje zachowany czas sygnału tak samo jak datę w tabeli transakcji.
 */
std::wstring formatSignalDetailsDatetime(const std::string& value) {
    std::wstring wideValue;
    if (!convertUtf8ToWide(value, wideValue) || wideValue.empty()) {
        return L"-- (Polska)";
    }

    const std::size_t digitPositions[] = {
        0, 1, 2, 3, 5, 6, 8, 9, 11, 12, 14, 15
    };
    bool hasExpectedFormat =
        wideValue.size() >= 16 && wideValue[4] == L'-' &&
        wideValue[7] == L'-' && wideValue[10] == L' ' &&
        wideValue[13] == L':';
    for (const std::size_t position : digitPositions) {
        hasExpectedFormat = hasExpectedFormat &&
            position < wideValue.size() &&
            wideValue[position] >= L'0' && wideValue[position] <= L'9';
    }
    if (!hasExpectedFormat) {
        return wideValue + L" (Polska)";
    }

    return wideValue.substr(8, 2) + L"." + wideValue.substr(5, 2) +
        L"." + wideValue.substr(2, 2) + L" " +
        wideValue.substr(11, 5) + L" (Polska)";
}

/**
 * Formatuje czas tabeli bez sekund, zachowując czas przysłany przez API.
 */
std::wstring formatSignalTableDatetime(const std::string& value) {
    std::wstring wideValue;
    if (!convertUtf8ToWide(value, wideValue) || wideValue.empty()) {
        return L"--";
    }

    const std::size_t digitPositions[] = {
        0, 1, 2, 3, 5, 6, 8, 9, 11, 12, 14, 15
    };
    bool hasExpectedFormat =
        wideValue.size() >= 16 && wideValue[4] == L'-' &&
        wideValue[7] == L'-' && wideValue[10] == L' ' &&
        wideValue[13] == L':';
    for (const std::size_t position : digitPositions) {
        hasExpectedFormat = hasExpectedFormat &&
            position < wideValue.size() &&
            wideValue[position] >= L'0' && wideValue[position] <= L'9';
    }
    if (!hasExpectedFormat) {
        return wideValue;
    }

    return wideValue.substr(8, 2) + L"." + wideValue.substr(5, 2) +
        L"." + wideValue.substr(2, 2) + L" " +
        wideValue.substr(11, 5);
}

/**
 * Pokazuje kierunek wyłącznie na podstawie pola sygnału.
 */
std::wstring formatSignalDirection(const std::string& direction) {
    if (direction == "long" || direction == "LONG") {
        return L"LONG";
    }
    if (direction == "short" || direction == "SHORT") {
        return L"SHORT";
    }
    return L"--";
}

/**
 * Tworzy etykietę identyfikującą rzeczywisty wynik AI i jego tryb.
 */
std::wstring formatAIVerificationName(
    const SignalAIVerification& verification) {
    std::wstring aiName;
    if (!convertUtf8ToWide(verification.aiName, aiName)) {
        aiName = L"Nieprawidłowa nazwa weryfikatora";
    }
    const std::wstring mode = verification.mode == "aggressive"
        ? L"agresywny"
        : L"umiarkowany";
    return L"AI weryfikujące: " + aiName +
        L" | Tryb: " + mode + L" | Decyzja: ";
}

/**
 * Zwraca wielkie litery decyzji zapisanej w bazie bez zmiany jej znaczenia.
 */
std::wstring formatAIDecision(const SignalAIVerification& verification) {
    return verification.decision == "accept"
        ? L"ACCEPT"
        : L"DECLINE";
}

LONG drawWrappedParagraph(
    HDC deviceContext,
    RECT bounds,
    LONG top,
    const std::vector<StyledText>& fragments,
    HFONT regularFont,
    HFONT boldFont,
    LONG lineSpacing,
    bool shouldDraw);

/**
 * Rysuje wszystkie decyzje AI, zawijając tekst w granicach komórki.
 *
 * @param deviceContext Kontekst rysowania tabeli.
 * @param json Tekst decyzji AI zwrócony przez raport sygnałów.
 * @param bounds Obszar komórki, w którym można narysować treść.
 * @param tableFont Czcionka używana w pozostałych komórkach tabeli.
 * @return None.
 * @throws std::bad_alloc Gdy pamięć nie wystarcza na fragmenty tekstu.
 */
void drawAiDecisions(
    HDC deviceContext,
    const std::string& json,
    RECT bounds,
    HFONT tableFont) {
    std::wstring wideJson;
    if (!convertUtf8ToWide(json, wideJson)) {
        SetTextColor(deviceContext, RGB(0, 0, 0));
        DrawTextW(
            deviceContext, L"Nieprawidłowy JSON", -1, &bounds,
            DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
        return;
    }

    std::vector<StyledText> fragments;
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
            fragments.push_back({wideJson.substr(textStart), false, RGB(0, 0, 0)});
            break;
        }

        const std::wstring prefix =
            wideJson.substr(textStart, decisionPosition - textStart);
        if (!prefix.empty()) {
            fragments.push_back({prefix, false, RGB(0, 0, 0)});
        }

        const bool isYes = decisionPosition == yesPosition;
        const std::wstring decision = isYes ? L"TAK" : L"NIE";
        fragments.push_back({
            decision, false,
            isYes ? RGB(0, 128, 0) : RGB(200, 0, 0)});
        textStart = decisionPosition + decision.size();
    }

    if (fragments.empty()) {
        return;
    }

    const LONG measuredBottom = drawWrappedParagraph(
        deviceContext, bounds, bounds.top, fragments,
        tableFont, tableFont, 0, false);
    const LONG textTop = bounds.top + std::max<LONG>(
        0, (bounds.bottom - bounds.top - (measuredBottom - bounds.top)) / 2);
    const int savedContext = SaveDC(deviceContext);
    if (savedContext != 0) {
        IntersectClipRect(
            deviceContext, bounds.left, bounds.top,
            bounds.right, bounds.bottom);
    }
    drawWrappedParagraph(
        deviceContext, bounds, textTop, fragments,
        tableFont, tableFont, 0, true);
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
    LONG lineSpacing,
    bool shouldDraw = true) {
    TEXTMETRICW textMetrics{};
    SelectObject(deviceContext, regularFont);
    GetTextMetricsW(deviceContext, &textMetrics);
    const LONG lineHeight = textMetrics.tmHeight + lineSpacing;
    LONG x = bounds.left;
    LONG y = top;

    for (const StyledText& fragment : fragments) {
        SelectObject(deviceContext, fragment.bold ? boldFont : regularFont);
        if (shouldDraw) {
            SetTextColor(deviceContext, fragment.color);
        }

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
                if (shouldDraw) {
                    TextOutW(deviceContext, x, y, L" ", 1);
                }
                x += spaceSize.cx;
            }

            if (shouldDraw) {
                TextOutW(
                    deviceContext, x, y, word.c_str(),
                    static_cast<int>(word.size()));
            }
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
 * Rysuje albo mierzy istniejące podsumowania wyników dla obu okien.
 */
LONG drawPotentialResultDescriptions(
    HDC deviceContext,
    HWND parent,
    RECT textBounds,
    LONG nextLine,
    const SignalPotentialDetails& details,
    std::size_t chartWindowMinutes,
    HFONT regularFont,
    HFONT boldFont,
    bool shouldDraw) {
    if (!details.potentialAvailable) {
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Potencjał nie jest dostępny, ponieważ dla sygnału nie zapisano cen bid i ask.", false}},
            regularFont, boldFont, WindowScale::size(parent, 2),
            shouldDraw);
        return nextLine;
    }

    if (chartWindowMinutes == 20) {
        const bool has20MinuteResult =
            !details.deal100Pln20.empty() &&
            !details.saldo20.empty() &&
            !details.bestCandle20Minute.empty();
        const int sign20 = decimalSign(details.deal100Pln20);

        if (!details.potentialCalculated) {
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds, nextLine,
                {{L"Salda i wyniki zostaną obliczone po zebraniu danych z 60 minut.", false}},
                regularFont, boldFont, WindowScale::size(parent, 2),
                shouldDraw);
        } else if (!has20MinuteResult) {
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds, nextLine,
                {{L"Brak kompletnego wyniku dla okna 20-minutowego.", false}},
                regularFont, boldFont, WindowScale::size(parent, 2),
                shouldDraw);
        } else if (sign20 == 2) {
            nextLine = drawWrappedParagraph(
                deviceContext, textBounds, nextLine,
                {{L"Wartość wyniku 20-minutowego jest nieprawidłowa.", false}},
                regularFont, boldFont, WindowScale::size(parent, 2),
                shouldDraw);
        }

        const COLORREF resultColor20 = sign20 > 0
            ? RGB(0, 128, 0)
            : (sign20 < 0 ? RGB(200, 0, 0) : RGB(0, 0, 0));
        std::wstring saldo20;
        std::wstring bestCandle20Minute;
        std::wstring deal100Pln20;
        if (!convertUtf8ToWide(details.saldo20, saldo20)) {
            saldo20 = L"--";
        }
        if (!convertUtf8ToWide(
                details.bestCandle20Minute, bestCandle20Minute)) {
            bestCandle20Minute = L"--";
        }
        if (!convertUtf8ToWide(details.deal100Pln20, deal100Pln20)) {
            deal100Pln20 = L"--";
        }
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Najkorzystniejsza świeca w ciągu 20 minut była świecą numer", false},
             {bestCandle20Minute, true},
             {L". Saldo wyniosło", false},
             {saldo20, true},
             {L". Szacowany wynik przy zaangażowaniu 100 zł wyniósł:", false},
             {deal100Pln20, true, resultColor20},
             {L"zł.", false}},
            regularFont, boldFont, WindowScale::size(parent, 2), shouldDraw);
        return nextLine;
    }

    const bool has60MinuteResult =
        !details.bestCandle60Minute.empty() &&
        !details.saldo60.empty() &&
        !details.deal100Pln60.empty();
    const int sign60 = decimalSign(details.deal100Pln60);
    if (!details.potentialCalculated || !has60MinuteResult) {
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Wynik agregowany dla 60 minut jest jeszcze niedostępny.", false}},
            regularFont, boldFont, WindowScale::size(parent, 2), shouldDraw);
    } else if (sign60 == 2) {
        nextLine = drawWrappedParagraph(
            deviceContext, textBounds, nextLine,
            {{L"Wartość wyniku dla 60 minut jest nieprawidłowa.", false}},
            regularFont, boldFont, WindowScale::size(parent, 2), shouldDraw);
    }

    const COLORREF resultColor60 = sign60 > 0
        ? RGB(0, 128, 0)
        : (sign60 < 0 ? RGB(200, 0, 0) : RGB(0, 0, 0));
    std::wstring bestCandle60Minute;
    std::wstring saldo60;
    std::wstring deal100Pln60;
    if (!convertUtf8ToWide(
            details.bestCandle60Minute, bestCandle60Minute)) {
        bestCandle60Minute = L"--";
    }
    if (!convertUtf8ToWide(details.saldo60, saldo60)) {
        saldo60 = L"--";
    }
    if (!convertUtf8ToWide(details.deal100Pln60, deal100Pln60)) {
        deal100Pln60 = L"--";
    }
    return drawWrappedParagraph(
        deviceContext, textBounds, nextLine,
        {{L"Najkorzystniejsza świeca w ciągu 60 minut była świecą numer", false},
         {bestCandle60Minute, true},
         {L". Saldo wyniosło", false},
         {saldo60, true},
         {L". Szacowany wynik przy zaangażowaniu 100 zł wyniósł:", false},
         {deal100Pln60, true, resultColor60},
         {L"zł.", false}},
        regularFont, boldFont, WindowScale::size(parent, 2), shouldDraw);
}

struct AIVerificationRowLayout {
    RECT nameBounds{};
    RECT decisionBounds{};
    RECT reasonButtonBounds{};
    RECT reasonTextBounds{};
};

struct AIVerificationSectionLayout {
    std::vector<AIVerificationRowLayout> rows;
    RECT emptyMessageBounds{};
    LONG bottom = 0;
};

/**
 * Oblicza wspólne pozycje tekstów, przycisków i rozwijanych powodów AI.
 */
AIVerificationSectionLayout calculateAIVerificationLayout(
    HDC deviceContext,
    HWND parent,
    RECT bounds,
    LONG top,
    LONG maximumBottom,
    const std::vector<SignalAIVerification>& verifications,
    const std::vector<bool>& expandedReasons,
    HFONT regularFont,
    HFONT boldFont) {
    AIVerificationSectionLayout layout;
    SelectObject(deviceContext, boldFont);
    TEXTMETRICW textMetrics{};
    GetTextMetricsW(deviceContext, &textMetrics);
    const LONG buttonHeight = WindowScale::size(parent, 12);
    const LONG lineHeight = std::max<LONG>(
        textMetrics.tmHeight + WindowScale::size(parent, 4),
        buttonHeight);
    const LONG gap = WindowScale::size(parent, 3);

    if (verifications.empty()) {
        layout.emptyMessageBounds = {
            bounds.left, top, bounds.right, top + lineHeight};
        layout.bottom = layout.emptyMessageBounds.bottom;
        return layout;
    }

    layout.rows.reserve(verifications.size());
    LONG rowTop = top;
    const LONG defaultReasonHeight = WindowScale::size(parent, 64);
    const LONG reasonButtonWidth = WindowScale::size(parent, 60);
    const std::size_t expandedCount = static_cast<std::size_t>(
        std::count(expandedReasons.begin(), expandedReasons.end(), true));
    const LONG baseSectionHeight =
        static_cast<LONG>(verifications.size()) *
        (lineHeight + gap);
    // Ogranicza wysokość powodów, aby pozostawić miejsce na wykres.
    const LONG availableReasonHeight = std::max<LONG>(
        0, maximumBottom - top - baseSectionHeight);
    const LONG reasonHeight = expandedCount == 0
        ? defaultReasonHeight
        : std::min<LONG>(
              defaultReasonHeight,
              std::max<LONG>(
                  1, availableReasonHeight /
                         static_cast<LONG>(expandedCount)));
    for (std::size_t index = 0; index < verifications.size(); ++index) {
        AIVerificationRowLayout row;
        const std::wstring name =
            formatAIVerificationName(verifications[index]);
        const std::wstring decision =
            formatAIDecision(verifications[index]);
        SIZE nameSize{};
        SIZE decisionSize{};
        SIZE rowTextSize{};
        GetTextExtentPoint32W(
            deviceContext, name.c_str(), static_cast<int>(name.size()),
            &nameSize);
        GetTextExtentPoint32W(
            deviceContext, decision.c_str(),
            static_cast<int>(decision.size()), &decisionSize);
        rowTextSize.cx = nameSize.cx + decisionSize.cx;
        const LONG preferredButtonLeft =
            bounds.left + rowTextSize.cx + WindowScale::size(parent, 6);
        const LONG maximumButtonLeft =
            std::max(bounds.left, bounds.right - reasonButtonWidth);
        const LONG buttonLeft =
            std::min(preferredButtonLeft, maximumButtonLeft);
        const LONG textRight = buttonLeft - WindowScale::size(parent, 6);
        const LONG decisionLeft = std::min(
            bounds.left + nameSize.cx,
            std::max(
                bounds.left,
                textRight - static_cast<LONG>(decisionSize.cx)));
        row.nameBounds = {
            bounds.left, rowTop, decisionLeft, rowTop + lineHeight};
        row.decisionBounds = {
            decisionLeft, rowTop, textRight, rowTop + lineHeight};
        const LONG buttonTop = row.decisionBounds.top +
            std::max<LONG>(0, (lineHeight - buttonHeight) / 2);
        row.reasonButtonBounds = {
            buttonLeft, buttonTop,
            buttonLeft + reasonButtonWidth, buttonTop + buttonHeight};

        rowTop = row.nameBounds.bottom + gap;
        if (index < expandedReasons.size() && expandedReasons[index]) {
            row.reasonTextBounds = {
                bounds.left, rowTop, bounds.right, rowTop + reasonHeight};
            rowTop = row.reasonTextBounds.bottom + gap;
        }
        layout.rows.push_back(row);
    }
    layout.bottom = rowTop;
    return layout;
}

/**
 * Rysuje nazwy i decyzje AI; tekst powodów pozostaje w przewijanych kontrolkach.
 */
void drawAIVerificationSection(
    HDC deviceContext,
    const std::vector<SignalAIVerification>& verifications,
    const AIVerificationSectionLayout& layout,
    HFONT regularFont,
    HFONT boldFont) {
    if (verifications.empty()) {
        SetTextColor(deviceContext, RGB(0, 0, 0));
        RECT emptyMessageBounds = layout.emptyMessageBounds;
        DrawTextW(
            deviceContext, L"Brak weryfikacji AI dla tego sygnału.", -1,
            &emptyMessageBounds,
            DT_LEFT | DT_VCENTER | DT_SINGLELINE);
        return;
    }

    for (std::size_t index = 0;
         index < verifications.size() && index < layout.rows.size();
         ++index) {
        const AIVerificationRowLayout& row = layout.rows[index];
        const std::wstring name =
            formatAIVerificationName(verifications[index]);
        SelectObject(deviceContext, boldFont);
        SetTextColor(deviceContext, RGB(0, 0, 0));
        RECT nameBounds = row.nameBounds;
        DrawTextW(
            deviceContext, name.c_str(), static_cast<int>(name.size()),
            &nameBounds,
            DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);

        const std::wstring decision =
            formatAIDecision(verifications[index]);
        SetTextColor(
            deviceContext,
            verifications[index].decision == "accept"
                ? RGB(0, 128, 0)
                : RGB(200, 0, 0));
        RECT decisionBounds = row.decisionBounds;
        DrawTextW(
            deviceContext, decision.c_str(),
            static_cast<int>(decision.size()), &decisionBounds,
            DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
    }
    SetTextColor(deviceContext, RGB(0, 0, 0));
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
    destroyAIReasonControls();
    destroyTransactionLinkButtons();
    if (buttonFont_ != nullptr) {
        DeleteObject(buttonFont_);
    }
    if (detailsButtonFont_ != nullptr) {
        DeleteObject(detailsButtonFont_);
    }
    if (aiReasonButtonFont_ != nullptr) {
        DeleteObject(aiReasonButtonFont_);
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
                LBS_MULTIPLESEL | LBS_NOTIFY | LBS_HASSTRINGS,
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

    aiVerificationToggleButton_ = CreateWindowExW(
        0, L"BUTTON", L"Wyświetl decyzje AI",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, WindowScale::size(parent_, aiVerificationToggleButtonWidth),
        WindowScale::size(parent_, aiVerificationToggleButtonHeight),
        parent_, reinterpret_cast<HMENU>(static_cast<INT_PTR>(
            aiVerificationToggleButtonId)),
        instance_, nullptr);
    if (aiVerificationToggleButton_ == nullptr) {
        DestroyWindow(chart60Button_);
        DestroyWindow(chart20Button_);
        DestroyWindow(backButton_);
        DestroyWindow(previousPageButton_);
        DestroyWindow(nextPageButton_);
        chart60Button_ = nullptr;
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
    destroyAIReasonControls();
    destroyTransactionLinkButtons();
    detailsSignalId_.clear();
    visible_ = true;
    detailsVisible_ = false;
    detailsSignalDatetime_.clear();
    detailsAlgorithmName_.clear();
    detailsSignalDirection_.clear();
    detailsProduct_.clear();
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
    detailsVisible_ = false;
    detailsSignalId_.clear();
    destroyAIReasonControls();
    destroyTransactionLinkButtons();
    updateControls();
}

/**
 * Informuje, czy widok sygnałów jest aktualnie widoczny.
 */
bool SignalsPage::isVisible() const {
    return visible_;
}

/**
 * Pokazuje szczegóły sygnału bez przeładowania listy (zachowuje jej stan).
 */
bool SignalsPage::openDetailsExternally(const std::string& signalId) {
    visible_ = true;
    if (!openDetailsBySignalId(signalId)) {
        visible_ = false;
        updateControls();
        return false;
    }
    return true;
}

/**
 * Zwraca ID sygnału z widocznych szczegółów albo pusty tekst.
 */
std::string SignalsPage::currentDetailsSignalId() const {
    return visible_ && detailsVisible_ ? detailsSignalId_ : std::string();
}

/**
 * Zapamiętuje funkcję obsługującą przycisk Powrót.
 */
void SignalsPage::setBackHandler(std::function<bool()> handler) {
    backHandler_ = std::move(handler);
}

/**
 * Zapamiętuje funkcję otwierającą szczegóły transakcji.
 */
void SignalsPage::setOpenTransactionHandler(
    std::function<void(const std::string&)> handler) {
    openTransactionHandler_ = std::move(handler);
}

/**
 * Pobiera pojedynczy wpis raportu i otwiera go w istniejącym panelu szczegółów.
 */
bool SignalsPage::openDetailsBySignalId(const std::string& signalId) {
    if (
        signalId.empty() || signalId.size() > 20 ||
        !std::all_of(
            signalId.begin(), signalId.end(), [](char character) {
                return character >= '0' && character <= '9';
            }) ||
        std::all_of(
            signalId.begin(), signalId.end(), [](char character) {
                return character == '0';
            })) {
        return false;
    }

    std::vector<SignalReportEntry> receivedSignals;
    SignalReportSummary receivedSummary;
    bool receivedHasNextPage = false;
    std::size_t receivedPageCount = 1;
    std::string error;
    const std::map<std::string, std::vector<std::string>> signalFilter{
        {"signal_id", {signalId}}
    };
    if (!CandleHistoryClient::fetchSignalPage(
            "", "", 0, signalFilter, receivedSignals, receivedSummary,
            receivedHasNextPage, receivedPageCount, error)) {
        ErrorLogger::error(error);
        resetDetails();
        detailsStatus_ = std::move(error);
        detailsVisible_ = true;
    } else if (
        receivedSignals.size() != 1 ||
        receivedSignals.front().id != signalId) {
        resetDetails();
        detailsStatus_ = "Nie odnaleziono sygnału o podanym identyfikatorze.";
        detailsVisible_ = true;
    } else {
        openDetails(receivedSignals.front());
    }

    positionControls();
    updateControls();
    InvalidateRect(parent_, nullptr, TRUE);
    return true;
}

/**
 * Obsługuje nawigację, szczegóły sygnałów i rozwijanie powodów decyzji AI.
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
        // Najpierw próbujemy wrócić do widoku, z którego użytkownik przyszedł
        // (np. Transakcje); bez takiego kontekstu wracamy do listy sygnałów.
        if (backHandler_ && backHandler_()) {
            return true;
        }
        detailsVisible_ = false;
        detailsSignalId_.clear();
        destroyTransactionLinkButtons();
        aiVerificationsVisible_ = false;
        detailsStatus_.clear();
        detailsSignalDatetime_.clear();
        detailsAlgorithmName_.clear();
        detailsSignalDirection_.clear();
        detailsProduct_.clear();
        destroyAIReasonControls();
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return true;
    }
    if (controlId == aiVerificationToggleButtonId && detailsVisible_) {
        aiVerificationsVisible_ = !aiVerificationsVisible_;
        SetWindowTextW(
            aiVerificationToggleButton_,
            aiVerificationsVisible_
                ? L"Ukryj decyzje AI"
                : L"Wyświetl decyzje AI");
        positionControls();
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return true;
    }
    if (controlId >= aiReasonButtonIdBase &&
        static_cast<std::size_t>(controlId - aiReasonButtonIdBase) <
            aiReasonButtons_.size() &&
        detailsVisible_) {
        const std::size_t reasonIndex =
            static_cast<std::size_t>(controlId - aiReasonButtonIdBase);
        aiReasonExpanded_[reasonIndex] = !aiReasonExpanded_[reasonIndex];
        SetWindowTextW(
            aiReasonButtons_[reasonIndex],
            aiReasonExpanded_[reasonIndex]
                ? L"Ukryj powód"
                : L"Powód decyzji");
        positionControls();
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return true;
    }
    if (controlId >= transactionLinkButtonIdBase &&
        static_cast<std::size_t>(controlId - transactionLinkButtonIdBase) <
            transactionLinkIds_.size() &&
        detailsVisible_) {
        if (openTransactionHandler_) {
            // Kopia ID, bo obsługa może zniszczyć przyciski tej strony.
            const std::string transactionId = transactionLinkIds_[
                static_cast<std::size_t>(
                    controlId - transactionLinkButtonIdBase)];
            openTransactionHandler_(transactionId);
        }
        return true;
    }
    if (controlId == chart20ButtonId || controlId == chart60ButtonId) {
        chartWindowMinutes_ =
            controlId == chart20ButtonId ? 20 : 60;
        positionControls();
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
 * Rozmieszcza przyciski nawigacji i kontrolki szczegółów sygnału.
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
    const int filterContentWidth = std::max(
        filterCount,
        filterAreaWidth - filterGapScaled * (filterCount - 1));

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

    int accumulatedFilterWeight = 0;
    for (std::size_t index = 0; index < filterCount; ++index) {
        const int startOffset = filterContentWidth *
            accumulatedFilterWeight / signalFilterTotalWidthWeight;
        accumulatedFilterWeight += signalFilterWidthWeights[index];
        const int endOffset = filterContentWidth *
            accumulatedFilterWeight / signalFilterTotalWidthWeight;
        const int filterButtonWidth = std::max(1, endOffset - startOffset);
        const int x = filterMarginScaled +
            static_cast<int>(index) * filterGapScaled + startOffset;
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

    // Front: przyciski przejścia do transakcji sygnału (obok przycisków wykresu).
    if (!transactionLinkButtons_.empty()) {
        const int linksLeft =
            chartButtonsLeft + 3 * (actionButtonWidth + buttonGap);
        const int availableWidth =
            std::max(1, clientWidth - linksLeft - sideMargin);
        const int linkCount = static_cast<int>(transactionLinkButtons_.size());
        const int linkWidth = std::max(
            1, std::min(
                   (actionButtonWidth * 14) / 10,
                   availableWidth / linkCount - buttonGap));
        for (int index = 0; index < linkCount; ++index) {
            MoveWindow(
                transactionLinkButtons_[static_cast<std::size_t>(index)],
                linksLeft + index * (linkWidth + buttonGap), actionButtonY,
                linkWidth, actionButtonHeight, TRUE);
        }
    }
    std::vector<HWND> detailsFontControls = detailsButtons_;
    detailsFontControls.insert(
        detailsFontControls.end(),
        transactionLinkButtons_.begin(), transactionLinkButtons_.end());
    std::vector<HWND> controls{
        previousPageButton_, nextPageButton_, backButton_,
        chart20Button_, chart60Button_};
    WindowScale::updateFont(
        parent_, buttonFont_, buttonFontHeight_, 14, controls);
    WindowScale::updateFont(
        parent_, detailsButtonFont_, detailsButtonFontHeight_, 9,
        detailsFontControls);
    std::vector<HWND> aiControls{aiVerificationToggleButton_};
    aiControls.insert(
        aiControls.end(),
        aiReasonButtons_.begin(), aiReasonButtons_.end());
    WindowScale::updateFont(
        parent_, aiReasonButtonFont_, aiReasonButtonFontHeight_, 8,
        aiControls);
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
                static_cast<LONG>(signals_.size() + 2));
    const LONG buttonHeight =
        std::min<LONG>(
            WindowScale::size(parent_, detailsButtonHeight),
            std::max<LONG>(1, rowHeight - WindowScale::size(parent_, 2)));
    LONG buttonX = 0;
    for (std::size_t column = 0; column < 7; ++column) {
        buttonX += clientWidth * signalColumnWidths[column] / 100;
    }
    buttonX += WindowScale::size(parent_, 4);
    const LONG buttonWidth =
        std::max<LONG>(
            1, clientWidth * signalColumnWidths[7] / 100 -
                   WindowScale::size(parent_, 4));
    for (std::size_t index = 0; index < detailsButtons_.size(); ++index) {
        const LONG rowTop = tableTop +
            rowHeight * static_cast<LONG>(index + 1);
        const LONG buttonTop = rowTop + (rowHeight - buttonHeight) / 2;
        MoveWindow(
            detailsButtons_[index], buttonX, buttonTop,
            buttonWidth, buttonHeight, TRUE);
    }

    if (detailsVisible_ && detailsStatus_.empty()) {
        HDC deviceContext = GetDC(parent_);
        if (deviceContext != nullptr) {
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
            const bool ownsRegularFont = regularFont != nullptr;
            const bool ownsBoldFont = boldFont != nullptr;
            if (regularFont == nullptr) {
                regularFont =
                    static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT));
            }
            if (boldFont == nullptr) {
                boldFont = regularFont;
            }

            if (regularFont != nullptr && boldFont != nullptr) {
                const HGDIOBJ previousFont =
                    SelectObject(deviceContext, regularFont);
                RECT textBounds = clientArea;
                textBounds.left += WindowScale::size(parent_, 24);
                textBounds.right -= WindowScale::size(parent_, 24);
                const LONG titleTop =
                    clientArea.top + WindowScale::size(parent_, 24);
                LONG nextLine = titleTop +
                    WindowScale::size(parent_, 40) +
                    WindowScale::size(parent_, 8);
                nextLine = drawPotentialResultDescriptions(
                    deviceContext, parent_, textBounds, nextLine, details_,
                    chartWindowMinutes_, regularFont, boldFont, false);
                const LONG verificationTop = nextLine +
                    WindowScale::size(parent_, 4);
                MoveWindow(
                    aiVerificationToggleButton_, textBounds.left,
                    verificationTop,
                    WindowScale::size(
                        parent_, aiVerificationToggleButtonWidth),
                    WindowScale::size(
                        parent_, aiVerificationToggleButtonHeight),
                    TRUE);
                const LONG chartBottom = clientArea.bottom -
                    WindowScale::size(
                        parent_, pageButtonHeight + 36);
                if (aiVerificationsVisible_) {
                    const LONG verificationSectionTop =
                        verificationTop +
                        WindowScale::size(
                            parent_, aiVerificationToggleButtonHeight) +
                        WindowScale::size(parent_, 4);
                    const AIVerificationSectionLayout layout =
                        calculateAIVerificationLayout(
                            deviceContext, parent_, textBounds,
                            verificationSectionTop,
                            chartBottom - WindowScale::size(
                                              parent_,
                                              minimumPotentialChartHeight),
                            details_.aiVerifications, aiReasonExpanded_,
                            regularFont, boldFont);
                    for (std::size_t index = 0;
                         index < aiReasonButtons_.size() &&
                         index < layout.rows.size();
                         ++index) {
                        const AIVerificationRowLayout& row =
                            layout.rows[index];
                        MoveWindow(
                            aiReasonButtons_[index],
                            row.reasonButtonBounds.left,
                            row.reasonButtonBounds.top,
                            row.reasonButtonBounds.right -
                                row.reasonButtonBounds.left,
                            row.reasonButtonBounds.bottom -
                                row.reasonButtonBounds.top,
                            TRUE);
                        if (index < aiReasonTexts_.size()) {
                            if (row.reasonTextBounds.bottom >
                                row.reasonTextBounds.top) {
                                MoveWindow(
                                    aiReasonTexts_[index],
                                    row.reasonTextBounds.left,
                                    row.reasonTextBounds.top,
                                    row.reasonTextBounds.right -
                                        row.reasonTextBounds.left,
                                    row.reasonTextBounds.bottom -
                                        row.reasonTextBounds.top,
                                    TRUE);
                            } else {
                                MoveWindow(
                                    aiReasonTexts_[index],
                                    row.nameBounds.left, row.nameBounds.top,
                                    1, 1, TRUE);
                            }
                            if (filterFont_ != nullptr) {
                                SendMessageW(
                                    aiReasonTexts_[index], WM_SETFONT,
                                    reinterpret_cast<WPARAM>(filterFont_),
                                    TRUE);
                            }
                        }
                    }
                }
                SelectObject(deviceContext, previousFont);
            } else {
                ErrorLogger::warning(
                    "Nie udało się obliczyć położenia powodów decyzji AI.");
            }
            if (ownsRegularFont) {
                DeleteObject(regularFont);
            }
            if (ownsBoldFont) {
                DeleteObject(boldFont);
            }
            ReleaseDC(parent_, deviceContext);
        } else {
            ErrorLogger::warning(
                "Nie udało się przygotować układu powodów decyzji AI.");
        }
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
               static_cast<LONG>(signals_.size() + 2));
    const wchar_t* columnNames[] = {
        L"Czas (Polska)", L"Produkt", L"Algorytm", L"Status sygnału",
        L"Weryfikacja AI", L"Średnie saldo (20 min)",
        L"Max zysk (20 min)", L""
    };
    const UINT textFormat =
        DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS;

    SetTextColor(deviceContext, RGB(0, 0, 0));
    SetBkMode(deviceContext, TRANSPARENT);
    LONG rowTop = tableArea.top;
    LONG columnLeft = tableArea.left;
    const LONG totalWidth = tableArea.right - tableArea.left;
    for (std::size_t column = 0; column < 8; ++column) {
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
            signal.direction,
            signal.aiDecision,
            signal.averageSaldo20Minutes.empty()
                ? "-"
                : signal.averageSaldo20Minutes,
            signal.maxProfitAfter20Minutes.empty()
                ? "-"
                : signal.maxProfitAfter20Minutes,
        };
        columnLeft = tableArea.left;
        for (std::size_t column = 0; column < 7; ++column) {
            std::wstring wideValue;
            if (column == 0) {
                wideValue = formatSignalTableDatetime(values[column]);
            } else if (column == 3) {
                wideValue = formatSignalDirection(values[column]);
            } else if (column != 4 &&
                       !convertUtf8ToWide(values[column], wideValue)) {
                wideValue = L"Nieprawidłowy tekst";
            }
            const LONG columnWidth =
                totalWidth * signalColumnWidths[column] / 100;
            const LONG padding = WindowScale::size(parent_, 2);
            RECT cell{
                columnLeft + padding, rowTop,
                columnLeft + columnWidth - padding,
                rowTop + rowHeight};
            if (column == 4) {
                drawAiDecisions(
                    deviceContext, signal.aiDecision, cell, tableFont);
            } else {
                if (column == 5 || column == 6) {
                    const std::string& numericValue =
                        column == 5
                            ? signal.averageSaldo20Minutes
                            : signal.maxProfitAfter20Minutes;
                    const int sign = decimalSign(numericValue);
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

    const LONG summaryTop = rowTop;
    RECT summaryBounds{
        tableArea.left, summaryTop, tableArea.right,
        std::min<LONG>(tableArea.bottom, summaryTop + rowHeight)};
    HBRUSH summaryBrush = CreateSolidBrush(RGB(240, 240, 240));
    if (summaryBrush != nullptr) {
        FillRect(deviceContext, &summaryBounds, summaryBrush);
        DeleteObject(summaryBrush);
    }

    const auto averageSaldo = parseChartValue(summary_.averageSaldo20Minutes);
    const auto maxProfit = parseChartValue(summary_.maxProfitAfter20Minutes);
    const std::wstring averageSaldoText = averageSaldo.has_value()
        ? formatChartValue(*averageSaldo, 0.00001)
        : L"-";
    const std::wstring maxProfitText = maxProfit.has_value()
        ? formatChartValue(*maxProfit, 0.00001)
        : L"-";
    LONG summaryTextX = summaryBounds.left + WindowScale::size(parent_, 4);
    const LONG summaryTextY = summaryBounds.top +
        std::max<LONG>(0, (rowHeight - WindowScale::size(parent_, 12)) / 2);
    const auto drawSummaryItem =
        [&](const wchar_t* label, const std::wstring& value,
            COLORREF valueColor) {
            SIZE textSize{};
            SetTextColor(deviceContext, RGB(0, 0, 0));
            GetTextExtentPoint32W(
                deviceContext, label, static_cast<int>(std::wcslen(label)),
                &textSize);
            TextOutW(
                deviceContext, summaryTextX, summaryTextY, label,
                static_cast<int>(std::wcslen(label)));
            summaryTextX += textSize.cx;
            SetTextColor(deviceContext, valueColor);
            GetTextExtentPoint32W(
                deviceContext, value.c_str(),
                static_cast<int>(value.size()), &textSize);
            TextOutW(
                deviceContext, summaryTextX, summaryTextY, value.c_str(),
                static_cast<int>(value.size()));
            summaryTextX += textSize.cx;
            SetTextColor(deviceContext, RGB(0, 0, 0));
        };
    drawSummaryItem(
        L"Średnie saldo (20 min) (średnia): ", averageSaldoText,
        signalSummaryColor);
    constexpr wchar_t summarySeparator[] = L"; ";
    SIZE summarySeparatorSize{};
    GetTextExtentPoint32W(deviceContext, summarySeparator, 2,
                          &summarySeparatorSize);
    TextOutW(
        deviceContext, summaryTextX, summaryTextY, summarySeparator, 2);
    summaryTextX += summarySeparatorSize.cx;
    drawSummaryItem(
        L"Max zysk (20 min) (suma): ", maxProfitText,
        signalSummaryColor);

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
    SignalReportSummary receivedSummary;
    bool receivedHasNextPage = false;
    std::size_t receivedPageCount = 1;
    std::string error;
    if (!CandleHistoryClient::fetchSignalPage(
            appliedStartDate_, appliedEndDate_, currentPage_, appliedFilters_,
            receivedSignals, receivedSummary, receivedHasNextPage,
            receivedPageCount, error)) {
        signals_.clear();
        summary_ = {};
        hasNextPage_ = false;
        pageCount_ = 1;
        ErrorLogger::error(error);
        status_ = std::move(error);
        createDetailsButtons();
        positionControls();
        return;
    }

    signals_ = std::move(receivedSignals);
    summary_ = std::move(receivedSummary);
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
    auto verifierDecisionOptions =
        std::move(receivedOptions["ai_decision"]);
    receivedOptions["ai_decision"] = {
        {"waiting", "Oczekuje"},
        {"any_yes", "Jakiekolwiek: TAK"},
        {"any_no", "Jakikolwiek: NIE"},
        {"all_yes", "Wszystkie: TAK"},
        {"all_no", "Wszystkie: NIE"},
    };
    auto& aiDecisionOptions = receivedOptions["ai_decision"];
    aiDecisionOptions.insert(
        aiDecisionOptions.end(),
        verifierDecisionOptions.begin(),
        verifierDecisionOptions.end());
    receivedOptions["deal_20_sign"] = {
        {"positive", "Dodatnia (0 i więcej)"},
        {"negative", "Ujemna"},
    };
    receivedOptions["signal_direction"] = {
        {"long", "LONG"},
        {"short", "SHORT"},
    };
    receivedOptions["average_saldo_20_sign"] = {
        {"positive", "Dodatnia"},
        {"negative", "Ujemna"},
    };
    receivedOptions["max_profit_20_sign"] = {
        {"positive", "Dodatnia"},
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
    if (aiVerificationToggleButton_ != nullptr) {
        ShowWindow(
            aiVerificationToggleButton_,
            visible_ && detailsVisible_ && detailsStatus_.empty()
                ? SW_SHOW
                : SW_HIDE);
    }
    for (HWND button : transactionLinkButtons_) {
        ShowWindow(
            button,
            visible_ && detailsVisible_ && detailsStatus_.empty()
                ? SW_SHOW
                : SW_HIDE);
    }
    for (HWND button : detailsButtons_) {
        ShowWindow(
            button,
            visible_ && !detailsVisible_ ? SW_SHOW : SW_HIDE);
    }
    for (std::size_t index = 0; index < aiReasonButtons_.size(); ++index) {
        ShowWindow(
            aiReasonButtons_[index],
            visible_ && detailsVisible_ && aiVerificationsVisible_
                ? SW_SHOW
                : SW_HIDE);
        if (index < aiReasonTexts_.size()) {
            ShowWindow(
                aiReasonTexts_[index],
                visible_ && detailsVisible_ &&
                        aiVerificationsVisible_ &&
                        index < aiReasonExpanded_.size() &&
                        aiReasonExpanded_[index]
                    ? SW_SHOW
                    : SW_HIDE);
        }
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
 * Tworzy kontrolki powodów, zachowując osobny stan dla każdego wyniku AI.
 */
bool SignalsPage::createAIReasonControls() {
    destroyAIReasonControls();
    if (details_.aiVerifications.size() >
        static_cast<std::size_t>(0xFFFF - aiReasonButtonIdBase)) {
        return false;
    }

    aiReasonButtons_.reserve(details_.aiVerifications.size());
    aiReasonTexts_.reserve(details_.aiVerifications.size());
    aiReasonExpanded_.reserve(details_.aiVerifications.size());
    for (std::size_t index = 0;
         index < details_.aiVerifications.size(); ++index) {
        const int buttonId =
            aiReasonButtonIdBase + static_cast<int>(index);
        HWND reasonButton = CreateWindowExW(
            0, L"BUTTON", L"Powód decyzji",
            WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
            0, 0, 1, 1, parent_,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(buttonId)),
            instance_, nullptr);
        if (reasonButton == nullptr) {
            destroyAIReasonControls();
            return false;
        }

        const std::string& storedReason =
            details_.aiVerifications[index].reason;
        std::wstring reasonText;
        if (storedReason.find_first_not_of(" \t\r\n") ==
            std::string::npos) {
            reasonText = L"Brak zapisanego powodu decyzji";
        } else if (!convertUtf8ToWide(storedReason, reasonText)) {
            ErrorLogger::warning(
                "Nie udało się odczytać zapisanego powodu decyzji AI.");
            reasonText = L"Nie można odczytać zapisanego powodu decyzji.";
        }

        HWND reasonControl = CreateWindowExW(
            WS_EX_CLIENTEDGE, L"EDIT", reasonText.c_str(),
            WS_CHILD | WS_TABSTOP | ES_MULTILINE | ES_READONLY |
                ES_AUTOVSCROLL | WS_VSCROLL,
            0, 0, 1, 1, parent_, nullptr, instance_, nullptr);
        if (reasonControl == nullptr) {
            DestroyWindow(reasonButton);
            destroyAIReasonControls();
            return false;
        }

        aiReasonButtons_.push_back(reasonButton);
        aiReasonTexts_.push_back(reasonControl);
        aiReasonExpanded_.push_back(false);
    }
    return true;
}

/**
 * Zwalnia wszystkie dynamiczne kontrolki powodów decyzji AI.
 */
void SignalsPage::destroyAIReasonControls() {
    for (HWND button : aiReasonButtons_) {
        if (button != nullptr) {
            DestroyWindow(button);
        }
    }
    for (HWND reasonText : aiReasonTexts_) {
        if (reasonText != nullptr) {
            DestroyWindow(reasonText);
        }
    }
    aiReasonButtons_.clear();
    aiReasonTexts_.clear();
    aiReasonExpanded_.clear();
}

/**
 * Pobiera wyniki sygnału wybranego z tabeli i przełącza widok na szczegóły.
 */
void SignalsPage::openDetails(std::size_t signalIndex) {
    if (signalIndex >= signals_.size()) {
        resetDetails();
        detailsStatus_ = "Nie można odnaleźć wybranego sygnału.";
        ErrorLogger::warning(detailsStatus_);
        detailsVisible_ = true;
        positionControls();
        return;
    }

    openDetails(signals_[signalIndex]);
}

/**
 * Czyści poprzedni widok szczegółów przed otwarciem kolejnego sygnału.
 */
void SignalsPage::resetDetails() {
    destroyTransactionLinkButtons();
    detailsSignalId_.clear();
    chartWindowMinutes_ = 20;
    aiVerificationsVisible_ = false;
    if (aiVerificationToggleButton_ != nullptr) {
        SetWindowTextW(
            aiVerificationToggleButton_, L"Wyświetl decyzje AI");
    }
    destroyAIReasonControls();
    details_ = {};
    detailsStatus_.clear();
    detailsSignalDatetime_.clear();
    detailsAlgorithmName_.clear();
    detailsSignalDirection_.clear();
    detailsProduct_.clear();
}

/**
 * Pobiera dane dodatkowe i wyświetla szczegóły istniejącego wpisu sygnału.
 */
void SignalsPage::openDetails(const SignalReportEntry& signal) {
    resetDetails();
    detailsSignalDatetime_ = signal.datetime;
    detailsAlgorithmName_ = signal.algorithmName;
    detailsSignalDirection_ = signal.direction;
    detailsProduct_ = signal.product;
    SignalPotentialDetails receivedDetails;
    std::string error;
    if (!CandleHistoryClient::fetchSignalPotential(
            signal.id, receivedDetails, error)) {
        ErrorLogger::error(error);
        detailsStatus_ = std::move(error);
    } else {
        std::vector<SignalAIVerification> aiVerifications;
        if (!CandleHistoryClient::fetchSignalAIVerifications(
                signal.id, aiVerifications, error)) {
            ErrorLogger::error(error);
            detailsStatus_ = std::move(error);
        } else {
            receivedDetails.aiVerifications =
                std::move(aiVerifications);
            details_ = std::move(receivedDetails);
            if (!createAIReasonControls()) {
                detailsStatus_ =
                    "Nie udało się utworzyć przycisków powodów decyzji AI.";
                ErrorLogger::error(detailsStatus_);
            }
        }
    }
    detailsVisible_ = true;
    detailsSignalId_ = signal.id;
    if (detailsStatus_.empty()) {
        createTransactionLinkButtons(signal.id);
    }
    positionControls();
}

/**
 * Pobiera transakcje sygnału (jedno żądanie) i tworzy do nich przyciski.
 * Błąd pobrania jest tylko logowany: brak linków nie powinien blokować
 * pozostałych szczegółów sygnału.
 */
void SignalsPage::createTransactionLinkButtons(const std::string& signalId) {
    destroyTransactionLinkButtons();
    std::vector<SignalTransactionLink> links;
    std::string error;
    if (!CandleHistoryClient::fetchSignalTransactions(
            signalId, links, error)) {
        ErrorLogger::warning(
            "Nie udało się pobrać transakcji sygnału: " + error);
        return;
    }
    if (links.size() > maxTransactionLinks) {
        ErrorLogger::warning(
            "Sygnał ma więcej transakcji niż można pokazać jako linki.");
        links.resize(maxTransactionLinks);
    }
    for (const SignalTransactionLink& link : links) {
        const int buttonId = transactionLinkButtonIdBase +
            static_cast<int>(transactionLinkButtons_.size());
        std::wstring label;
        if (!convertUtf8ToWide("Transakcja #" + link.transactionId, label)) {
            label = L"Transakcja";
        }
        HWND button = CreateWindowExW(
            0, L"BUTTON", label.c_str(),
            WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
            0, 0, 1, 1, parent_,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(buttonId)),
            instance_, nullptr);
        if (button == nullptr) {
            ErrorLogger::warning(
                "Nie udało się utworzyć przycisku transakcji sygnału.");
            break;
        }
        transactionLinkButtons_.push_back(button);
        transactionLinkIds_.push_back(link.transactionId);
    }
}

/**
 * Usuwa dynamiczne przyciski linków do transakcji.
 */
void SignalsPage::destroyTransactionLinkButtons() {
    for (HWND button : transactionLinkButtons_) {
        if (button != nullptr) {
            DestroyWindow(button);
        }
    }
    transactionLinkButtons_.clear();
    transactionLinkIds_.clear();
}

/**
 * Rysuje czas, algorytm, wyniki, decyzje AI i wykres wybranego sygnału.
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
    RECT textBounds = clientArea;
    textBounds.left += WindowScale::size(parent_, 24);
    textBounds.right -= WindowScale::size(parent_, 24);

    RECT timestampBounds = textBounds;
    timestampBounds.top += WindowScale::size(parent_, 2);
    timestampBounds.bottom =
        timestampBounds.top + WindowScale::size(parent_, 18);
    const std::wstring timestamp =
        L"Data utworzenia: " +
        formatSignalDetailsDatetime(detailsSignalDatetime_);
    DrawTextW(
        deviceContext, timestamp.c_str(), static_cast<int>(timestamp.size()),
        &timestampBounds,
        DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);

    RECT titleBounds = clientArea;
    titleBounds.top += WindowScale::size(parent_, 24);
    titleBounds.bottom =
        titleBounds.top + WindowScale::size(parent_, 40);
    titleBounds.left += WindowScale::size(parent_, 24);
    titleBounds.right -= WindowScale::size(parent_, 24);
    std::wstring algorithmName = L"--";
    if (!detailsAlgorithmName_.empty() &&
        !convertUtf8ToWide(detailsAlgorithmName_, algorithmName)) {
        algorithmName = L"Nieprawidłowa nazwa algorytmu";
    }
    std::wstring product = L"--";
    if (!detailsProduct_.empty() &&
        !convertUtf8ToWide(detailsProduct_, product)) {
        product = L"Nieprawidłowa nazwa instrumentu";
    }
    const std::wstring title =
        L"Szczegóły sygnału – " + algorithmName + L" | " +
        formatSignalDirection(detailsSignalDirection_) + L" | " + product;
    DrawTextW(
        deviceContext, title.c_str(), static_cast<int>(title.size()),
        &titleBounds, DT_CENTER | DT_VCENTER | DT_WORDBREAK);

    LONG nextLine = titleBounds.bottom + WindowScale::size(parent_, 8);
    nextLine = drawPotentialResultDescriptions(
        deviceContext, parent_, textBounds, nextLine, details_,
        chartWindowMinutes_, regularFont, boldFont, true);
    const LONG chartBottom = clientArea.bottom -
        WindowScale::size(parent_, pageButtonHeight + 36);
    const LONG verificationTop = nextLine +
        WindowScale::size(parent_, 4);
    LONG chartTop = verificationTop +
        WindowScale::size(parent_, aiVerificationToggleButtonHeight);
    if (aiVerificationsVisible_) {
        const AIVerificationSectionLayout verificationLayout =
            calculateAIVerificationLayout(
                deviceContext, parent_, textBounds,
                chartTop + WindowScale::size(parent_, 4),
                chartBottom -
                    WindowScale::size(parent_, minimumPotentialChartHeight),
                details_.aiVerifications, aiReasonExpanded_, regularFont,
                boldFont);
        drawAIVerificationSection(
            deviceContext, details_.aiVerifications, verificationLayout,
            regularFont, boldFont);
        chartTop = verificationLayout.bottom;
    }

    RECT chartArea = clientArea;
    chartArea.top = std::min(
        chartArea.bottom, chartTop + WindowScale::size(parent_, 2));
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
    const LONG chartWidth =
        std::max<LONG>(0, chartArea.right - chartArea.left);
    const LONG minimumPlotWidth = std::min<LONG>(
        WindowScale::size(parent_, 120), chartWidth);
    const LONG horizontalMarginBudget =
        chartWidth - minimumPlotWidth;
    LONG plotLeftMargin = WindowScale::size(parent_, 92);
    LONG plotRightMargin = WindowScale::size(parent_, 132);
    const LONG preferredHorizontalMargins =
        plotLeftMargin + plotRightMargin;
    if (preferredHorizontalMargins > horizontalMarginBudget) {
        plotLeftMargin = preferredHorizontalMargins == 0
            ? 0
            : horizontalMarginBudget * plotLeftMargin /
                  preferredHorizontalMargins;
        plotRightMargin = horizontalMarginBudget - plotLeftMargin;
    }

    const LONG chartHeight =
        std::max<LONG>(0, chartArea.bottom - chartArea.top);
    const LONG minimumPlotHeight = std::min<LONG>(
        WindowScale::size(parent_, 80), chartHeight);
    const LONG verticalMarginBudget = chartHeight - minimumPlotHeight;
    LONG plotTopMargin = WindowScale::size(parent_, 34);
    LONG plotBottomMargin = WindowScale::size(parent_, 48);
    const LONG preferredVerticalMargins =
        plotTopMargin + plotBottomMargin;
    if (preferredVerticalMargins > verticalMarginBudget) {
        plotTopMargin = preferredVerticalMargins == 0
            ? 0
            : verticalMarginBudget * plotTopMargin /
                  preferredVerticalMargins;
        plotBottomMargin = verticalMarginBudget - plotTopMargin;
    }
    const LONG plotTop = chartArea.top + plotTopMargin;
    const LONG plotBottom = std::max(
        plotTop, chartArea.bottom - plotBottomMargin);
    const LONG averageLineHeight = WindowScale::size(parent_, 20);
    const LONG averageCenter =
        plotTop + (plotBottom - plotTop) / 2;
    const LONG averageWidth = std::min<LONG>(
        WindowScale::size(parent_, 120),
        std::max<LONG>(
            0, plotRightMargin - WindowScale::size(parent_, 8)));
    RECT averageBounds{
        chartArea.right - averageWidth - WindowScale::size(parent_, 4),
        averageCenter - averageLineHeight,
        chartArea.right - WindowScale::size(parent_, 4),
        averageCenter + averageLineHeight
    };
    RECT averageLabelBounds{
        averageBounds.left, averageBounds.top,
        averageBounds.right, averageCenter};
    RECT averageValueBounds{
        averageBounds.left, averageCenter,
        averageBounds.right, averageBounds.bottom};
    DrawTextW(
        deviceContext, L"Średnie saldo", -1, &averageLabelBounds,
        DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    const int averageSign = decimalSign(averageSaldo);
    const COLORREF averageColor = averageSign > 0
        ? RGB(0, 128, 0)
        : (averageSign < 0 ? RGB(200, 0, 0) : RGB(0, 0, 0));
    const COLORREF previousTextColor =
        SetTextColor(deviceContext, averageColor);
    DrawTextW(
        deviceContext, averageValue.c_str(), -1, &averageValueBounds,
        DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    SetTextColor(deviceContext, previousTextColor);

    RECT messageBounds = chartArea;
    messageBounds.top += WindowScale::size(parent_, 26);
    messageBounds.right = std::max(
        messageBounds.left,
        averageBounds.left - WindowScale::size(parent_, 6));
    if (!details_.potentialAvailable) {
        DrawTextW(
            deviceContext,
            L"Wykres potencjału jest niedostępny bez cen bid i ask.",
            -1, &messageBounds, DT_CENTER | DT_VCENTER | DT_WORDBREAK);
        return;
    }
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
        chartArea.left + plotLeftMargin,
        plotTop,
        std::max(
            chartArea.left + plotLeftMargin,
            chartArea.right - plotRightMargin),
        plotBottom
    };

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
