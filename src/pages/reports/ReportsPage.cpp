#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>

#include "ErrorLogger.h"
#include "ReportsPage.h"
#include "../WindowScale.h"

#include <algorithm>
#include <array>
#include <string>

namespace {

constexpr int previousPageButtonId = 1101;
constexpr int nextPageButtonId = 1102;
constexpr int previousIbkrPageButtonId = 1111;
constexpr int nextIbkrPageButtonId = 1112;
constexpr int previousCTraderPageButtonId = 1121;
constexpr int nextCTraderPageButtonId = 1122;
constexpr int instrumentSelectorId = 1123;
constexpr int timeframeSelectorId = 1124;
constexpr int pageButtonWidth = 112;
constexpr int pageButtonHeight = 36;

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
 * Rysuje tekst w komórce i przycina zbyt długie wartości.
 */
void drawCell(
    HDC deviceContext, const std::wstring& text, RECT bounds, UINT format) {
    DrawTextW(
        deviceContext, text.c_str(), static_cast<int>(text.size()),
        &bounds, format);
}

/**
 * Formatuje czas świecy lub zapisu w polskim układzie daty.
 *
 * @param value Czas API w formacie YYYY-MM-DD HH:MM:SS.
 * @param includeSeconds Czy zachować sekundy w prezentowanym czasie.
 * @return Sformatowana data albo tekst źródłowy, jeśli ma inny układ.
 * @throws std::bad_alloc Gdy nie można utworzyć tekstu wynikowego.
 */
std::wstring formatCandleReportDatetime(
    const std::string& value, bool includeSeconds) {
    if (value.empty()) {
        return L"-";
    }

    std::wstring wideValue;
    if (!convertUtf8ToWide(value, wideValue)) {
        return L"Nieprawidłowy czas";
    }
    if (wideValue.size() < 19 || wideValue[4] != L'-' ||
        wideValue[7] != L'-' || wideValue[10] != L' ' ||
        wideValue[13] != L':' || wideValue[16] != L':') {
        return wideValue;
    }

    const std::size_t digitPositions[] = {
        0, 1, 2, 3, 5, 6, 8, 9, 11, 12, 14, 15, 17, 18
    };
    for (const std::size_t position : digitPositions) {
        if (wideValue[position] < L'0' || wideValue[position] > L'9') {
            return wideValue;
        }
    }

    std::wstring formattedValue =
        wideValue.substr(8, 2) + L"." + wideValue.substr(5, 2) +
        L"." + wideValue.substr(2, 2) + L" " + wideValue.substr(11, 5);
    if (includeSeconds) {
        formattedValue += L":" + wideValue.substr(17, 2);
    }
    return formattedValue;
}

} // namespace

/**
 * Wybiera źródło, z którego widok pobiera strony świec.
 */
ReportsPage::ReportsPage(CandleReportSource source)
    : source_(source) {}

/**
 * Zwalnia czcionkę przypisaną kontrolkom strony raportów.
 */
ReportsPage::~ReportsPage() {
    if (buttonFont_ != nullptr) {
        DeleteObject(buttonFont_);
    }
}

/**
 * Tworzy filtry cTrader i przyciski paginacji strony raportów.
 */
bool ReportsPage::create(HINSTANCE instance, HWND parent) {
    parent_ = parent;
    const int previousButtonId = source_ == CandleReportSource::Ibkr
        ? previousIbkrPageButtonId
        : source_ == CandleReportSource::CTrader
            ? previousCTraderPageButtonId
            : previousPageButtonId;
    const int nextButtonId = source_ == CandleReportSource::Ibkr
        ? nextIbkrPageButtonId
        : source_ == CandleReportSource::CTrader
            ? nextCTraderPageButtonId
            : nextPageButtonId;

    if (source_ == CandleReportSource::CTrader) {
        instrumentLabel_ = CreateWindowExW(
            0, L"STATIC", L"Instrument:",
            WS_CHILD | SS_LEFT,
            0, 0, 0, 0, parent_, nullptr, instance, nullptr);
        instrumentSelector_ = CreateWindowExW(
            0, L"COMBOBOX", L"",
            WS_CHILD | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST,
            0, 0, 0, 0, parent_,
            reinterpret_cast<HMENU>(
                static_cast<INT_PTR>(instrumentSelectorId)),
            instance, nullptr);
        timeframeLabel_ = CreateWindowExW(
            0, L"STATIC", L"Interwał:",
            WS_CHILD | SS_LEFT,
            0, 0, 0, 0, parent_, nullptr, instance, nullptr);
        timeframeSelector_ = CreateWindowExW(
            0, L"COMBOBOX", L"",
            WS_CHILD | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST,
            0, 0, 0, 0, parent_,
            reinterpret_cast<HMENU>(
                static_cast<INT_PTR>(timeframeSelectorId)),
            instance, nullptr);
        if (instrumentLabel_ == nullptr || instrumentSelector_ == nullptr ||
            timeframeLabel_ == nullptr || timeframeSelector_ == nullptr) {
            return false;
        }
    }

    previousPageButton_ = CreateWindowExW(
        0, L"BUTTON", L"Poprzednia",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, WindowScale::size(parent_, pageButtonWidth),
        WindowScale::size(parent_, pageButtonHeight),
        parent_, reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(previousButtonId)),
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
            static_cast<INT_PTR>(nextButtonId)),
        instance, nullptr);
    if (nextPageButton_ == nullptr) {
        DestroyWindow(previousPageButton_);
        previousPageButton_ = nullptr;
        return false;
    }

    updateControls();
    return true;
}

/**
 * Otwiera stronę i pobiera pierwszą, najnowszą stronę świec.
 */
void ReportsPage::open() {
    visible_ = true;
    currentPage_ = 0;
    if (source_ == CandleReportSource::CTrader &&
        !loadCTraderFilters()) {
        updateControls();
        return;
    }
    loadCurrentPage();
    updateControls();
}

/**
 * Zamyka stronę i ukrywa kontrolki paginacji.
 */
void ReportsPage::close() {
    visible_ = false;
    updateControls();
}

/**
 * Informuje, czy strona raportów jest aktualnie widoczna.
 */
bool ReportsPage::isVisible() const {
    return visible_;
}

/**
 * Obsługuje zmianę filtrów i kliknięcia przycisków paginacji.
 */
bool ReportsPage::handleCommand(int controlId, int notificationCode) {
    if (source_ == CandleReportSource::CTrader &&
        notificationCode == CBN_SELCHANGE) {
        if (controlId == instrumentSelectorId) {
            const LRESULT selected =
                SendMessageW(instrumentSelector_, CB_GETCURSEL, 0, 0);
            if (selected < 0 ||
                static_cast<std::size_t>(selected) > instruments_.size()) {
                return true;
            }
            selectedInstrument_ = selected == 0
                ? std::string{}
                : instruments_[static_cast<std::size_t>(selected) - 1];
        } else if (controlId == timeframeSelectorId) {
            const LRESULT selected =
                SendMessageW(timeframeSelector_, CB_GETCURSEL, 0, 0);
            if (selected < 0 ||
                static_cast<std::size_t>(selected) > timeframes_.size()) {
                return true;
            }
            selectedTimeframe_ = selected == 0
                ? std::string{}
                : timeframes_[static_cast<std::size_t>(selected) - 1];
        } else {
            return false;
        }
        currentPage_ = 0;
        loadCurrentPage();
        updateControls();
        InvalidateRect(parent_, nullptr, TRUE);
        return true;
    }

    if (notificationCode != BN_CLICKED) {
        return false;
    }

    const int previousButtonId = source_ == CandleReportSource::Ibkr
        ? previousIbkrPageButtonId
        : source_ == CandleReportSource::CTrader
            ? previousCTraderPageButtonId
            : previousPageButtonId;
    const int nextButtonId = source_ == CandleReportSource::Ibkr
        ? nextIbkrPageButtonId
        : source_ == CandleReportSource::CTrader
            ? nextCTraderPageButtonId
            : nextPageButtonId;
    if (controlId == previousButtonId && currentPage_ > 0) {
        --currentPage_;
    } else if (controlId == nextButtonId && hasNextPage_) {
        ++currentPage_;
    } else {
        return controlId == previousButtonId || controlId == nextButtonId;
    }

    loadCurrentPage();
    updateControls();
    InvalidateRect(parent_, nullptr, TRUE);
    return true;
}

/**
 * Ustawia filtry i przyciski, dostosowując ich pozycję do rozmiaru okna.
 */
void ReportsPage::positionControls() {
    if (parent_ == nullptr) {
        return;
    }

    RECT clientArea{};
    GetClientRect(parent_, &clientArea);
    const int clientWidth = clientArea.right - clientArea.left;
    const int clientHeight = clientArea.bottom - clientArea.top;
    const int buttonWidth = WindowScale::size(parent_, pageButtonWidth);
    const int buttonHeight = WindowScale::size(parent_, pageButtonHeight);
    const int sideMargin = WindowScale::size(parent_, 8);
    const int bottomMargin = WindowScale::size(parent_, 16);
    const int previousX = sideMargin;
    const int nextX = std::max(
        sideMargin, clientWidth - buttonWidth - sideMargin);
    const int buttonY = std::max(
        0, clientHeight - buttonHeight - bottomMargin);
    WindowScale::updateFont(
        parent_, buttonFont_, buttonFontHeight_, 14,
        {
            instrumentLabel_, instrumentSelector_,
            timeframeLabel_, timeframeSelector_,
            previousPageButton_, nextPageButton_
        });

    if (source_ == CandleReportSource::CTrader) {
        const int labelWidth = WindowScale::size(parent_, 90);
        const int selectorWidth = WindowScale::size(parent_, 260);
        const int selectorHeight = WindowScale::size(parent_, 28);
        const int selectorY = WindowScale::size(parent_, 8);
        const int timeframeLabelX = WindowScale::size(parent_, 390);
        const int timeframeSelectorX = WindowScale::size(parent_, 475);
        MoveWindow(
            instrumentLabel_, sideMargin, selectorY,
            labelWidth, selectorHeight, TRUE);
        MoveWindow(
            instrumentSelector_, sideMargin + labelWidth, selectorY,
            selectorWidth, selectorHeight, TRUE);
        MoveWindow(
            timeframeLabel_, timeframeLabelX, selectorY,
            labelWidth, selectorHeight, TRUE);
        MoveWindow(
            timeframeSelector_, timeframeSelectorX, selectorY,
            WindowScale::size(parent_, 150), selectorHeight, TRUE);
    }

    if (previousPageButton_ != nullptr) {
        MoveWindow(previousPageButton_, previousX, buttonY,
                   buttonWidth, buttonHeight, TRUE);
    }
    if (nextPageButton_ != nullptr) {
        MoveWindow(nextPageButton_, nextX, buttonY,
                   buttonWidth, buttonHeight, TRUE);
    }
}

/**
 * Rysuje tabelę świec, komunikat stanu i numer aktualnej strony.
 */
void ReportsPage::draw(HDC deviceContext, RECT& clientArea) const {
    if (!status_.empty() || candles_.empty()) {
        const std::string message = status_.empty()
            ? source_ == CandleReportSource::CTrader
                ? "Brak dostępnych świec cTrader."
                : "Brak świec do wyświetlenia."
            : status_;
        std::wstring wideMessage;
        if (!convertUtf8ToWide(message, wideMessage)) {
            wideMessage = L"Nie można wyświetlić raportu świec.";
        }
        RECT messageBounds = clientArea;
        if (source_ == CandleReportSource::CTrader) {
            messageBounds.top += WindowScale::size(parent_, 44);
        }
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
    const bool showCTraderColumns =
        source_ == CandleReportSource::CTrader;
    if (showCTraderColumns) {
        tableArea.top += WindowScale::size(parent_, 44);
    }
    tableArea.bottom = std::max(
        tableArea.top, tableArea.bottom - WindowScale::size(parent_, 20));
    const LONG rowHeight = std::max<LONG>(
        1, (tableArea.bottom - tableArea.top) /
               static_cast<LONG>(candles_.size() + 1));
    const bool showIbkrQuotes = source_ == CandleReportSource::Ibkr;
    const int regularColumnWidths[] = {12, 17, 20, 10, 10, 10, 10, 11};
    const int ibkrColumnWidths[] = {12, 14, 20, 9, 9, 9, 9, 8, 5, 5};
    const int ctraderColumnWidths[] = {
        8, 6, 13, 13, 7, 7, 7, 7, 8, 7, 6, 6, 5
    };
    const wchar_t* regularColumnNames[] = {
        L"Symbol", L"Czas (Warszawa)", L"Insert Date", L"Open",
        L"High", L"Low", L"Close", L"Volume"
    };
    const wchar_t* ibkrColumnNames[] = {
        L"Symbol", L"Czas (Warszawa)", L"Insert Date", L"Open",
        L"High", L"Low", L"Close", L"Volume", L"Bid", L"Ask"
    };
    const wchar_t* ctraderColumnNames[] = {
        L"Symbol", L"Interwał", L"Czas (Warszawa)", L"Insert Date",
        L"Open", L"High", L"Low", L"Close", L"Volume", L"Price basis",
        L"Bid", L"Ask", L"Środowisko"
    };
    const int* columnWidths =
        showCTraderColumns
            ? ctraderColumnWidths
            : showIbkrQuotes ? ibkrColumnWidths : regularColumnWidths;
    const wchar_t** columnNames =
        showCTraderColumns
            ? ctraderColumnNames
            : showIbkrQuotes ? ibkrColumnNames : regularColumnNames;
    const std::size_t columnCount = showCTraderColumns
        ? 13
        : showIbkrQuotes ? 10 : 8;
    const UINT textFormat =
        DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS;

    SetTextColor(deviceContext, RGB(0, 0, 0));
    SetBkMode(deviceContext, TRANSPARENT);
    LONG rowTop = tableArea.top;
    LONG columnLeft = tableArea.left;
    const LONG totalWidth = tableArea.right - tableArea.left;
    for (std::size_t column = 0; column < columnCount; ++column) {
        const LONG columnWidth = totalWidth * columnWidths[column] / 100;
        const LONG padding = WindowScale::size(parent_, 4);
        RECT cell{columnLeft + padding, rowTop, columnLeft + columnWidth - padding,
                  rowTop + rowHeight};
        drawCell(deviceContext, columnNames[column], cell, textFormat);
        columnLeft += columnWidth;
    }
    rowTop += rowHeight;

    for (const CandleReportEntry& candle : candles_) {
        const std::array<std::string, 10> regularValues = {
            candle.symbol,
            candle.datetime,
            candle.insertDate,
            candle.open,
            candle.high,
            candle.low,
            candle.close,
            candle.volume.empty() ? "--" : candle.volume,
            candle.bid.empty() ? "--" : candle.bid,
            candle.ask.empty() ? "--" : candle.ask
        };
        const std::array<std::string, 13> ctraderValues = {
            candle.symbol,
            candle.timeframe,
            candle.datetime,
            candle.insertDate,
            candle.open,
            candle.high,
            candle.low,
            candle.close,
            candle.volume.empty() ? "--" : candle.volume,
            candle.priceBasis,
            candle.bid.empty() ? "--" : candle.bid,
            candle.ask.empty() ? "--" : candle.ask,
            candle.environment
        };
        columnLeft = tableArea.left;
        for (std::size_t column = 0; column < columnCount; ++column) {
            const std::string& value = showCTraderColumns
                ? ctraderValues[column]
                : regularValues[column];
            std::wstring wideValue;
            const std::size_t datetimeColumn = showCTraderColumns ? 2 : 1;
            const std::size_t insertDateColumn =
                showCTraderColumns ? 3 : 2;
            if (column == datetimeColumn) {
                wideValue = formatCandleReportDatetime(value, false);
            } else if (column == insertDateColumn) {
                wideValue = formatCandleReportDatetime(value, true);
            } else if (!convertUtf8ToWide(value, wideValue)) {
                wideValue = L"Nieprawidłowy tekst";
            }
            const LONG columnWidth = totalWidth * columnWidths[column] / 100;
            const LONG padding = WindowScale::size(parent_, 4);
            RECT cell{columnLeft + padding, rowTop, columnLeft + columnWidth - padding,
                      rowTop + rowHeight};
            drawCell(deviceContext, wideValue, cell, textFormat);
            columnLeft += columnWidth;
        }
        rowTop += rowHeight;
    }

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
 * Pobiera dane aktualnej strony i aktualizuje stan widoku.
 */
void ReportsPage::loadCurrentPage() {
    std::vector<CandleReportEntry> receivedCandles;
    bool receivedHasNextPage = false;
    std::string error;
    const bool receivedPage = source_ == CandleReportSource::Ibkr
        ? CandleHistoryClient::fetchIbkrCandlePage(
              currentPage_, receivedCandles, receivedHasNextPage, error)
        : source_ == CandleReportSource::CTrader
            ? CandleHistoryClient::fetchCTraderCandlePage(
                  currentPage_, selectedInstrument_, selectedTimeframe_,
                  receivedCandles, receivedHasNextPage, error)
            : CandleHistoryClient::fetchCandlePage(
                  currentPage_, receivedCandles, receivedHasNextPage, error);
    if (!receivedPage) {
        candles_.clear();
        hasNextPage_ = false;
        ErrorLogger::error(error);
        status_ = std::move(error);
        return;
    }

    candles_ = std::move(receivedCandles);
    hasNextPage_ = receivedHasNextPage;
    status_.clear();
}

/**
 * Pobiera filtry cTrader i ustawia ich aktualny wybór w kontrolkach.
 */
bool ReportsPage::loadCTraderFilters() {
    std::vector<std::string> receivedInstruments;
    std::vector<std::string> receivedTimeframes;
    std::string error;
    if (!CandleHistoryClient::fetchCTraderCandleFilterOptions(
            receivedInstruments, receivedTimeframes, error)) {
        instruments_.clear();
        timeframes_.clear();
        SendMessageW(instrumentSelector_, CB_RESETCONTENT, 0, 0);
        SendMessageW(timeframeSelector_, CB_RESETCONTENT, 0, 0);
        candles_.clear();
        hasNextPage_ = false;
        status_ = std::move(error);
        ErrorLogger::error(status_);
        return false;
    }

    if (std::find(
            receivedInstruments.begin(), receivedInstruments.end(),
            selectedInstrument_) == receivedInstruments.end()) {
        selectedInstrument_.clear();
    }
    if (std::find(
            receivedTimeframes.begin(), receivedTimeframes.end(),
            selectedTimeframe_) == receivedTimeframes.end()) {
        selectedTimeframe_.clear();
    }

    const auto fillSelector = [&error](
                                  HWND selector,
                                  const std::vector<std::string>& options,
                                  const std::string& selectedOption) {
        SendMessageW(selector, CB_RESETCONTENT, 0, 0);
        const LRESULT allAdded = SendMessageW(
            selector, CB_ADDSTRING, 0,
            reinterpret_cast<LPARAM>(L"Wszystkie"));
        if (allAdded == CB_ERR || allAdded == CB_ERRSPACE) {
            error = "Nie udało się dodać opcji wszystkich świec cTrader.";
            return false;
        }
        for (const std::string& option : options) {
            std::wstring wideOption;
            if (!convertUtf8ToWide(option, wideOption)) {
                error = "Lokalne API zwróciło nieprawidłową opcję filtra cTrader.";
                return false;
            }
            const LRESULT added = SendMessageW(
                selector, CB_ADDSTRING, 0,
                reinterpret_cast<LPARAM>(wideOption.c_str()));
            if (added == CB_ERR || added == CB_ERRSPACE) {
                error = "Nie udało się wypełnić filtra świec cTrader.";
                return false;
            }
        }

        const auto selected = std::find(
            options.begin(), options.end(), selectedOption);
        const LRESULT selectedIndex = selected == options.end()
            ? 0
            : static_cast<LRESULT>(
                  std::distance(options.begin(), selected) + 1);
        if (SendMessageW(
                selector, CB_SETCURSEL, selectedIndex, 0) == CB_ERR) {
            error = "Nie udało się wybrać filtra świec cTrader.";
            return false;
        }
        return true;
    };

    if (!fillSelector(
            instrumentSelector_, receivedInstruments, selectedInstrument_) ||
        !fillSelector(
            timeframeSelector_, receivedTimeframes, selectedTimeframe_)) {
        instruments_.clear();
        timeframes_.clear();
        SendMessageW(instrumentSelector_, CB_RESETCONTENT, 0, 0);
        SendMessageW(timeframeSelector_, CB_RESETCONTENT, 0, 0);
        candles_.clear();
        hasNextPage_ = false;
        status_ = std::move(error);
        ErrorLogger::error(status_);
        return false;
    }

    instruments_ = std::move(receivedInstruments);
    timeframes_ = std::move(receivedTimeframes);
    status_.clear();
    return true;
}

/**
 * Pokazuje lub ukrywa kontrolki paginacji zgodnie ze stanem strony.
 */
void ReportsPage::updateControls() {
    const int filterVisibility =
        visible_ && source_ == CandleReportSource::CTrader
            ? SW_SHOW
            : SW_HIDE;
    for (HWND control : {
             instrumentLabel_, instrumentSelector_,
             timeframeLabel_, timeframeSelector_}) {
        if (control != nullptr) {
            ShowWindow(control, filterVisibility);
        }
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
