#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>

#include "TransactionsPage.h"
#include "TransactionReportDialog.h"
#include "ErrorLogger.h"
#include "../WindowScale.h"

#include <algorithm>
#include <array>
#include <cstdio>
#include <iterator>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {

constexpr int fromDateLabelId = 1501;
constexpr int toDateLabelId = 1502;
constexpr int previousPageButtonId = 1701;
constexpr int nextPageButtonId = 1702;
constexpr int generateButtonId = 1505;
constexpr int fromTimeSelectorId = 1506;
constexpr int toTimeSelectorId = 1507;
constexpr int firstFilterButtonId = 1510;
constexpr int firstFilterListId = 1600;
constexpr int fromTimeIncreaseButtonId = 1560;
constexpr int fromTimeDecreaseButtonId = 1561;
constexpr int toTimeIncreaseButtonId = 1562;
constexpr int toTimeDecreaseButtonId = 1563;
constexpr int selectedCandleMinuteInputId = 1550;
constexpr int selectedCandleMinuteConfirmButtonId = 1551;
constexpr int latestTransactionsButtonId = 1552;
constexpr int reportGeneratorButtonId = 1553;
constexpr int variantSelectorId = 1710;
constexpr int spreadTooltipFirstId = 1800;
constexpr std::size_t spreadTooltipRowCount = 10;
constexpr int variantControlFontHeight = 10;
constexpr int variantLabelBaseWidth = 72;
constexpr int variantSelectorMinWidth = 64;
constexpr int variantSelectorMaxWidth = 100;
constexpr int hoursPerDay = 24;
constexpr int defaultHour = 12;

// Backend: warianty TP/SL w kolejności selektora (klucz API i etykieta).
struct VariantOption {
    const char* key;
    const wchar_t* label;
};
constexpr VariantOption variantOptions[] = {
    {"original", L"Oryginalna"},
    {"safe", L"Bezpieczna"},
    {"moderate_tp", L"Umiark. – TP"},
    {"moderate_sl", L"Umiark. – SL"},
    {"risky", L"Ryzykowna"},
};
constexpr char signalDatetimeColumnKey[] = "signal_datetime";
constexpr char averageSaldo20ColumnKey[] = "average_saldo_20_minutes";
constexpr char averageSaldo60ColumnKey[] = "average_saldo_60_minutes";
constexpr char averageSaldo20ValueColumnKey[] =
    "average_saldo_20_minutes_100zl";
constexpr char averageSaldo60ValueColumnKey[] =
    "average_saldo_60_minutes_100zl";
constexpr char selectedCandleBalanceColumnKey[] = "selected_candle_balance";
constexpr std::string_view productFilterKey = "product";
constexpr std::string_view algorithmFilterKey = "algorithm_name";
constexpr std::string_view algorithmProductOptionPrefix =
    "algorithm_name_for_product:";
constexpr wchar_t signalDatetimeColumnLabel[] =
    L"Data utworzenia sygnału";
constexpr int filterButtonColumns = 16;
constexpr int filterButtonFontHeight = 6;
constexpr int datePickerSizeDivisor = 3;
constexpr int filterListHeightDivisor = 2;
constexpr int maximumSelectedFilterWidthUnits = 28;
constexpr int formTop = 12;
constexpr int formMargin = 12;
constexpr int formGap = 6;
constexpr int labelHeight = 16;
constexpr int pickerHeight = 24;
constexpr int filterButtonHeight = 32;
constexpr int filterButtonGap = 1;
constexpr int filterListHeight = 78;
constexpr int tableGap = 8;
constexpr int pageLabelHeight = 16;
constexpr int pageLabelWidth = 120;
constexpr int pageButtonWidth = 24;
constexpr int pageButtonHeight = 16;
constexpr int generateButtonWidth = 78;
constexpr int latestButtonWidth = 170;
constexpr int reportGeneratorButtonWidth = 110;
constexpr int hourStepButtonWidth = 14;

struct ReportColumnDefinition {
    const char* key;
    const wchar_t* label;
    int widthWeight;
    bool selectedByDefault;
    bool hasMultiselect = true;
};

struct SummaryPart {
    std::wstring label;
    std::wstring value;
    COLORREF valueColor;
};

constexpr COLORREF summary20MinuteColor = RGB(0, 191, 255);
constexpr COLORREF summary60MinuteColor = RGB(0, 31, 63);
constexpr COLORREF defaultSummaryColor = RGB(139, 69, 19);
constexpr COLORREF signalIdLinkColor = RGB(0, 0, 255);

// Front
const std::array<ReportColumnDefinition, 30> reportColumns{{
    {"product", L"Instrument", 2, true},
    {"algorithm_name", L"Algorytm", 4, true},
    {"signal_status", L"Status sygnału", 2, false},
    {"saldo_20_aggr_candles",
     L"Najw. saldo sygn. (20 min)", 2, false},
    {"best_candle_20_minute", L"Która minuta z 20", 1, false},
    {"deal_20", L"Najwyższa wartość sygnału (20 min)", 2, true},
    {"saldo_60_aggr_candles", L"Najw. saldo sygn. (60 min)", 2, false},
    {"best_candle_60_minute", L"Która minuta z 60", 1, false},
    {"deal_60", L"Najwyższa wartość sygnału (60 min)", 2, false},
    {"ai_name", L"Nazwa AI weryfikującego", 4, true},
    {"mode", L"Mode", 2, false},
    {"ai_decision_status", L"Status według AI", 2, false},
    {"ai_pts", L"Punkty AI", 1, false},
    {"ai_decision", L"Decyzja AI", 2, true},
    {"verification_prompt_version", L"Wersja promptu", 1, false},
    {"ai_decision_reason_msg", L"Argumenty AI", 4, false},
    {"transaction_saldo", L"Saldo transakcji", 4, false},
    {"transaction_100zl_deal", L"Wartość transakcji", 2, true},
    {"time_to_open", L"Czas do otwarcia", 1, false},
    {"time_from_open_to_close", L"Czas od otwarcia do zamknięcia", 1, false},
    {"transaction_status", L"Status transakcji", 2, false},
    {"signal_id", L"ID sygnału", 2, false, false},
    {"transaction_id", L"ID transakcji", 2, false, false},
    {"spread", L"Spread", 4, false, false},
    {averageSaldo20ColumnKey, L"Średnie saldo 20 min", 4, false, false},
    {averageSaldo60ColumnKey, L"Średnie saldo 60 min", 4, false, false},
    {averageSaldo20ValueColumnKey,
     L"Wartość średniego salda (20 min)", 2, true, false},
    {averageSaldo60ValueColumnKey,
     L"Wartość średniego salda (60 min)", 2, false, false},
    {selectedCandleBalanceColumnKey, L"Saldo wybranej minuty", 4, false, false},
    {"tp_sl_distance", L"TP / SL / TP-SL", 8, false, false},
}};

constexpr std::size_t reportColumnCount = reportColumns.size();
constexpr std::size_t legacyButtonIndex = reportColumnCount;
constexpr std::size_t filterButtonCount = reportColumnCount + 1;

/**
 * Sprawdza, czy klucz wskazuje jedną z nowych kolumn wartości średniego salda.
 * @param columnKey Klucz kolumny raportu.
 * @return true dla wartości 20- lub 60-minutowej.
 */
bool isAverageSaldoValueColumn(std::string_view columnKey) {
    return columnKey == averageSaldo20ValueColumnKey ||
        columnKey == averageSaldo60ValueColumnKey;
}

// Front
/**
 * Zwraca nazwę algorytmu do pokazania bez dokładnego prefiksu „Cloud-”.
 * @param algorithmName Oryginalna nazwa z API.
 * @return Widok nazwy przeznaczonej wyłącznie do prezentacji.
 */
std::string_view displayAlgorithmName(std::string_view algorithmName) {
    constexpr std::string_view cloudPrefix = "Cloud-";
    if (algorithmName.substr(0, cloudPrefix.size()) == cloudPrefix) {
        algorithmName.remove_prefix(cloudPrefix.size());
    }
    return algorithmName;
}

/**
 * Zwraca indeks konfiguracji kolumny o wskazanym kluczu.
 * @param columnKey Klucz kolumny lub filtra.
 * @return Indeks kolumny albo reportColumnCount, jeśli jej brak.
 */
std::size_t findReportColumnIndex(std::string_view columnKey) {
    for (std::size_t index = 0; index < reportColumnCount; ++index) {
        if (columnKey == reportColumns[index].key) {
            return index;
        }
    }
    return reportColumnCount;
}

/**
 * Liczy kolumny wartości średniego salda w aktualnie zastosowanym raporcie.
 * Tyle samo pól podsumowania zajmują sumy, a po nich procenty ŚREDNIO.
 * @param columnKeys Klucze kolumn zastosowanych w raporcie.
 * @return Liczba kolumn wartości średniego salda.
 */
std::size_t countAverageSaldoValueColumns(
    const std::vector<std::string>& columnKeys) {
    return static_cast<std::size_t>(std::count_if(
        columnKeys.begin(), columnKeys.end(),
        [](const std::string& key) { return isAverageSaldoValueColumn(key); }));
}

/**
 * Konwertuje tekst UTF-8 z API do tekstu Unicode używanego przez Windows.
 * @param text Tekst źródłowy w UTF-8.
 * @param convertedText Otrzymuje tekst Unicode.
 * @return true, jeśli tekst wejściowy był poprawnym UTF-8.
 * @throws std::bad_alloc Gdy nie można przydzielić pamięci na tekst wynikowy.
 */
bool convertUtf8ToWide(
    const std::string& text, std::wstring& convertedText) {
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
 * Zamienia datę z kontrolki kalendarza na format YYYY-MM-DD dla lokalnego API.
 * @param date Data pobrana z natywnej kontrolki Windows.
 * @return Data w formacie akceptowanym przez endpoint raportu.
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
 * Formatuje numer godziny do zapytania API i etykiety selektora.
 * @param hour Godzina z zakresu 0-23.
 * @return Godzina w formacie HH:00.
 */
std::string formatHour(int hour) {
    char formattedTime[6]{};
    std::snprintf(
        formattedTime, sizeof(formattedTime), "%02d:00", hour);
    return formattedTime;
}

/**
 * Formatuje czas sygnału do krótszej postaci używanej wyłącznie w tabeli.
 * @param value Data w formacie YYYY-MM-DD HH:MM zwrócona przez API.
 * @return Data w formacie DD.MM.RR HH:MM albo tekst wejściowy przy błędzie.
 */
std::wstring formatSignalDatetime(const std::wstring& value) {
    if (
        value.size() < 16 || value[4] != L'-' || value[7] != L'-' ||
        value[10] != L' ' || value[13] != L':') {
        return value;
    }

    const std::size_t digitPositions[] = {
        0, 1, 2, 3, 5, 6, 8, 9, 11, 12, 14, 15
    };
    for (const std::size_t position : digitPositions) {
        if (value[position] < L'0' || value[position] > L'9') {
            return value;
        }
    }

    return value.substr(8, 2) + L"." + value.substr(5, 2) + L"." +
        value.substr(2, 2) + L" " + value.substr(11, 5);
}

/**
 * Zwraca szerokość kolumny w ćwierćjednostkach standardowej szerokości.
 * @param key Klucz kolumny raportu.
 * @return Waga kolumny; data sygnału i nowe kolumny mają po 4 jednostki.
 */
int reportColumnWidthWeight(const std::string& key) {
    if (key == signalDatetimeColumnKey) {
        return 4;
    }
    const auto definition = std::find_if(
        reportColumns.begin(), reportColumns.end(),
        [&key](const ReportColumnDefinition& column) {
            return key == column.key;
        });
    return definition == reportColumns.end() ? 4 : definition->widthWeight;
}

/**
 * Rysuje tekst w komórce tabeli z przycięciem dłuższych wartości.
 * @param deviceContext Kontekst używany do rysowania tekstu.
 * @param text Tekst UTF-16 wyświetlany w komórce.
 * @param bounds Położenie i rozmiar komórki.
 * @return Brak.
 */
void drawCell(HDC deviceContext, const std::wstring& text, RECT bounds) {
    DrawTextW(
        deviceContext, text.c_str(), static_cast<int>(text.size()),
        &bounds, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
}

/**
 * Sprawdza, czy tekst jest dodatnim ID sygnału zapisywanym w bazie.
 */
bool isValidSignalId(const std::string& signalId) {
    return !signalId.empty() && signalId.size() <= 20 &&
        std::all_of(
            signalId.begin(), signalId.end(), [](char character) {
                return character >= '0' && character <= '9';
            }) &&
        std::any_of(
            signalId.begin(), signalId.end(), [](char character) {
                return character != '0';
            });
}

/**
 * Wyznacza początek tabeli z uwzględnieniem filtrów i nawigacji stron.
 * @param parent Okno, którego skalowanie określa położenie tabeli.
 * @return Wysokość górnego obszaru filtrów i nawigacji w pikselach.
 */
int calculateTableTop(
    HWND parent,
    const std::vector<bool>& openFilterLists) {
    const int top = WindowScale::size(parent, formTop);
    const int margin = WindowScale::size(parent, formMargin);
    const int gap = WindowScale::size(parent, formGap);
    const int labelHeightScaled =
        WindowScale::size(parent, labelHeight / datePickerSizeDivisor);
    const int pickerHeightScaled =
        WindowScale::size(parent, pickerHeight / datePickerSizeDivisor);
    const int generateButtonHeightScaled =
        WindowScale::size(parent, pickerHeight);
    const int filterFieldRowHeight =
        labelHeightScaled + pickerHeightScaled;
    const int buttonHeight = WindowScale::size(parent, filterButtonHeight);
    const int buttonGap = WindowScale::size(parent, filterButtonGap);
    const int filterListHeightScaled = WindowScale::size(
        parent, filterListHeight / filterListHeightDivisor);
    const int formHeight = std::max(
        generateButtonHeightScaled,
        filterFieldRowHeight * 2 + gap);
    const int gridTop = top + formHeight + gap;
    const int rowCount = static_cast<int>(
        (filterButtonCount + filterButtonColumns - 1) /
        filterButtonColumns);
    const int buttonGridBottom =
        gridTop + rowCount * (buttonHeight + buttonGap) - buttonGap;
    int expandedRowCount = 0;
    for (std::size_t row = 0; row < static_cast<std::size_t>(rowCount); ++row) {
        const std::size_t firstIndex =
            row * static_cast<std::size_t>(filterButtonColumns);
        const std::size_t lastIndex = std::min(
            openFilterLists.size(),
            firstIndex + static_cast<std::size_t>(filterButtonColumns));
        if (std::any_of(
                openFilterLists.begin() + firstIndex,
                openFilterLists.begin() + lastIndex,
                [](bool isOpen) { return isOpen; })) {
            ++expandedRowCount;
        }
    }
    return buttonGridBottom + gap +
           expandedRowCount * (filterListHeightScaled + buttonGap) +
           WindowScale::size(parent, tableGap) + margin +
           std::max(
               WindowScale::size(parent, pageButtonHeight),
               WindowScale::size(parent, pageLabelHeight)) +
           gap;
}

} // namespace

/**
 * Zwalnia czcionki i podpowiedzi utworzone dla widoku transakcji.
 */
TransactionsPage::~TransactionsPage() {
    if (spreadTooltip_ != nullptr) {
        DestroyWindow(spreadTooltip_);
    }
    if (controlFont_ != nullptr) {
        DeleteObject(controlFont_);
    }
    if (buttonFont_ != nullptr) {
        DeleteObject(buttonFont_);
    }
    if (filterButtonFont_ != nullptr) {
        DeleteObject(filterButtonFont_);
    }
    if (variantFont_ != nullptr) {
        DeleteObject(variantFont_);
    }
}

/**
 * Tworzy filtry daty, przyciski kolumn, listy wielokrotnego wyboru i nawigację.
 * @param instance Instancja aplikacji Windows.
 * @param parent Okno nadrzędne dla utworzonych kontrolek.
 * @return true, jeśli wszystkie kontrolki utworzono poprawnie.
 */
bool TransactionsPage::create(HINSTANCE instance, HWND parent) {
    parent_ = parent;
    filterButtons_.resize(filterButtonCount, nullptr);
    filterLists_.resize(filterButtonCount, nullptr);
    openFilterLists_.resize(filterButtonCount, false);
    filterOptionValues_.resize(filterButtonCount);
    selectedFilterValues_.resize(filterButtonCount);
    filterSelected_.resize(filterButtonCount, false);

    INITCOMMONCONTROLSEX commonControls{};
    commonControls.dwSize = sizeof(commonControls);
    commonControls.dwICC = ICC_DATE_CLASSES | ICC_WIN95_CLASSES;
    if (!InitCommonControlsEx(&commonControls)) {
        return false;
    }

    spreadTooltip_ = CreateWindowExW(
        WS_EX_TOPMOST, TOOLTIPS_CLASSW, nullptr,
        WS_POPUP | TTS_ALWAYSTIP | TTS_NOPREFIX,
        CW_USEDEFAULT, CW_USEDEFAULT, CW_USEDEFAULT, CW_USEDEFAULT,
        parent_, nullptr, instance, nullptr);
    if (spreadTooltip_ == nullptr) {
        ErrorLogger::error(
            "Nie udało się utworzyć podpowiedzi źródła spreadu.");
        return false;
    }
    spreadTooltipTexts_.resize(spreadTooltipRowCount);
    for (std::size_t rowIndex = 0;
         rowIndex < spreadTooltipRowCount; ++rowIndex) {
        TOOLINFOW toolInfo{};
        // Backend: bez Common Controls 6 Windows przyjmuje tylko rozmiar V2.
        toolInfo.cbSize = TTTOOLINFOW_V2_SIZE;
        toolInfo.uFlags = TTF_SUBCLASS;
        toolInfo.hwnd = parent_;
        toolInfo.uId = static_cast<UINT_PTR>(
            spreadTooltipFirstId + static_cast<int>(rowIndex));
        toolInfo.rect = RECT{0, 0, 1, 1};
        toolInfo.lpszText = const_cast<LPWSTR>(L"");
        if (!SendMessageW(
                spreadTooltip_, TTM_ADDTOOLW, 0,
                reinterpret_cast<LPARAM>(&toolInfo))) {
            ErrorLogger::error(
                "Nie udało się zarejestrować podpowiedzi źródła spreadu.");
            return false;
        }
    }

    fromDateLabel_ = CreateWindowExW(
        0, L"STATIC", L"Data od",
        WS_CHILD | SS_LEFT,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(fromDateLabelId)),
        instance, nullptr);
    fromDatePicker_ = CreateWindowExW(
        0, DATETIMEPICK_CLASSW, L"",
        WS_CHILD | WS_TABSTOP | DTS_SHORTDATECENTURYFORMAT,
        0, 0, 0, 0, parent_, nullptr, instance, nullptr);
    toDateLabel_ = CreateWindowExW(
        0, L"STATIC", L"Data do",
        WS_CHILD | SS_LEFT,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(toDateLabelId)),
        instance, nullptr);
    toDatePicker_ = CreateWindowExW(
        0, DATETIMEPICK_CLASSW, L"",
        WS_CHILD | WS_TABSTOP | DTS_SHORTDATECENTURYFORMAT,
        0, 0, 0, 0, parent_, nullptr, instance, nullptr);
    fromTimeLabel_ = CreateWindowExW(
        0, L"STATIC", L"Godzina od",
        WS_CHILD | SS_LEFT,
        0, 0, 0, 0, parent_, nullptr, instance, nullptr);
    fromTimeSelector_ = CreateWindowExW(
        0, L"COMBOBOX", L"",
        WS_CHILD | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(fromTimeSelectorId)),
        instance, nullptr);
    fromTimeIncreaseButton_ = CreateWindowExW(
        0, L"BUTTON", L"↑",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(fromTimeIncreaseButtonId)),
        instance, nullptr);
    fromTimeDecreaseButton_ = CreateWindowExW(
        0, L"BUTTON", L"↓",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(fromTimeDecreaseButtonId)),
        instance, nullptr);
    toTimeLabel_ = CreateWindowExW(
        0, L"STATIC", L"Godzina do",
        WS_CHILD | SS_LEFT,
        0, 0, 0, 0, parent_, nullptr, instance, nullptr);
    toTimeSelector_ = CreateWindowExW(
        0, L"COMBOBOX", L"",
        WS_CHILD | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(toTimeSelectorId)),
        instance, nullptr);
    toTimeIncreaseButton_ = CreateWindowExW(
        0, L"BUTTON", L"↑",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(toTimeIncreaseButtonId)),
        instance, nullptr);
    toTimeDecreaseButton_ = CreateWindowExW(
        0, L"BUTTON", L"↓",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(toTimeDecreaseButtonId)),
        instance, nullptr);
    previousPageButton_ = CreateWindowExW(
        0, L"BUTTON", L"←",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(previousPageButtonId)),
        instance, nullptr);
    nextPageButton_ = CreateWindowExW(
        0, L"BUTTON", L"→",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(nextPageButtonId)),
        instance, nullptr);
    generateButton_ = CreateWindowExW(
        0, L"BUTTON", L"Generuj",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(generateButtonId)),
        instance, nullptr);
    latestTransactionsButton_ = CreateWindowExW(
        0, L"BUTTON", L"Pokaż najnowsze transakcje",
        WS_CHILD | WS_TABSTOP | BS_AUTOCHECKBOX | BS_PUSHLIKE,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(latestTransactionsButtonId)),
        instance, nullptr);
    selectedCandleMinuteInput_ = CreateWindowExW(
        WS_EX_CLIENTEDGE, L"EDIT", L"",
        WS_CHILD | WS_TABSTOP | ES_NUMBER | ES_AUTOHSCROLL,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(selectedCandleMinuteInputId)),
        instance, nullptr);
    selectedCandleMinuteConfirmButton_ = CreateWindowExW(
        0, L"BUTTON", L"Zatwierdź",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(
            selectedCandleMinuteConfirmButtonId)),
        instance, nullptr);
    reportGeneratorButton_ = CreateWindowExW(
        0, L"BUTTON", L"Generuj raport",
        WS_CHILD | WS_TABSTOP | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(
            static_cast<INT_PTR>(reportGeneratorButtonId)),
        instance, nullptr);
    instance_ = instance;
    // Front: lista rozwijana wyboru wariantu TP/SL (bez kolejnych przycisków kolumn).
    variantLabel_ = CreateWindowExW(
        0, L"STATIC", L"Wariant TP/SL:",
        WS_CHILD | SS_LEFT | SS_CENTERIMAGE,
        0, 0, 0, 0, parent_, nullptr, instance, nullptr);
    variantSelector_ = CreateWindowExW(
        0, L"COMBOBOX", L"",
        WS_CHILD | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(variantSelectorId)),
        instance, nullptr);
    if (variantLabel_ == nullptr || variantSelector_ == nullptr) {
        return false;
    }
    for (const VariantOption& option : variantOptions) {
        SendMessageW(
            variantSelector_, CB_ADDSTRING, 0,
            reinterpret_cast<LPARAM>(option.label));
    }
    SendMessageW(variantSelector_, CB_SETCURSEL, 0, 0);
    if (fromDateLabel_ == nullptr || fromDatePicker_ == nullptr ||
        reportGeneratorButton_ == nullptr ||
        toDateLabel_ == nullptr || toDatePicker_ == nullptr ||
        fromTimeLabel_ == nullptr || fromTimeSelector_ == nullptr ||
        fromTimeIncreaseButton_ == nullptr ||
        fromTimeDecreaseButton_ == nullptr ||
        toTimeLabel_ == nullptr || toTimeSelector_ == nullptr ||
        toTimeIncreaseButton_ == nullptr ||
        toTimeDecreaseButton_ == nullptr ||
        previousPageButton_ == nullptr || nextPageButton_ == nullptr ||
        generateButton_ == nullptr || latestTransactionsButton_ == nullptr ||
        selectedCandleMinuteInput_ == nullptr ||
        selectedCandleMinuteConfirmButton_ == nullptr) {
        return false;
    }
    SendMessageW(selectedCandleMinuteInput_, EM_SETLIMITTEXT, 2, 0);

    for (int hour = 0; hour < hoursPerDay; ++hour) {
        const std::string option = formatHour(hour);
        const std::wstring wideOption(option.begin(), option.end());
        for (HWND selector : {fromTimeSelector_, toTimeSelector_}) {
            const LRESULT itemIndex = SendMessageW(
                selector, CB_ADDSTRING, 0,
                reinterpret_cast<LPARAM>(wideOption.c_str()));
            if (itemIndex == CB_ERR || itemIndex == CB_ERRSPACE) {
                return false;
            }
        }
    }
    for (HWND selector : {fromTimeSelector_, toTimeSelector_}) {
        // Backend: CB_SETMINVISIBLE działa tylko z Common Controls 6.
        // Bez manifestu zwraca 0, co jest jedynie kosmetyczne, więc
        // nie przerywamy tworzenia widoku.
        SendMessageW(selector, CB_SETMINVISIBLE, hoursPerDay, 0);
    }
    if (
        SendMessageW(fromTimeSelector_, CB_SETCURSEL, defaultHour, 0) ==
            CB_ERR ||
        SendMessageW(toTimeSelector_, CB_SETCURSEL, defaultHour, 0) ==
            CB_ERR) {
        return false;
    }

    for (std::size_t index = 0; index < filterButtonCount; ++index) {
        const bool isLegacy = index == legacyButtonIndex;
        const bool isCandleMinuteButton =
            !isLegacy &&
            reportColumns[index].key == selectedCandleBalanceColumnKey;
        const wchar_t* label = isLegacy
            ? L"Legacy (12 Data)"
            : reportColumns[index].label;
        const DWORD buttonStyle = isCandleMinuteButton
            ? BS_PUSHBUTTON | BS_MULTILINE
            : BS_AUTOCHECKBOX | BS_PUSHLIKE | BS_MULTILINE;
        filterButtons_[index] = CreateWindowExW(
            0, L"BUTTON", label,
            WS_CHILD | WS_TABSTOP | buttonStyle,
            0, 0, 0, 0, parent_,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(
                firstFilterButtonId + static_cast<int>(index))),
            instance, nullptr);
        if (filterButtons_[index] == nullptr) {
            return false;
        }

        if (isLegacy) {
            filterSelected_[index] = false;
            SendMessageW(
                filterButtons_[index], BM_SETCHECK, BST_UNCHECKED, 0);
        } else {
            filterSelected_[index] =
                reportColumns[index].selectedByDefault;
            SendMessageW(
                filterButtons_[index], BM_SETCHECK,
                filterSelected_[index] ? BST_CHECKED : BST_UNCHECKED, 0);
        }

        if (!isLegacy && !reportColumns[index].hasMultiselect) {
            continue;
        }

        filterLists_[index] = CreateWindowExW(
            0, L"LISTBOX", L"",
            WS_CHILD | WS_VSCROLL | WS_HSCROLL | WS_BORDER | LBS_MULTIPLESEL |
                LBS_NOTIFY | LBS_HASSTRINGS,
            0, 0, 0, 0, parent_,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(
                firstFilterListId + static_cast<int>(index))),
            instance, nullptr);
        if (filterLists_[index] == nullptr) {
            return false;
        }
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

    positionControls();
    updateControls();
    return true;
}

/**
 * Otwiera widok i pokazuje listy opcji dla zaznaczonych kolumn.
 */
void TransactionsPage::open() {
    visible_ = true;
    if (spreadTooltip_ != nullptr) {
        SendMessageW(spreadTooltip_, TTM_ACTIVATE, TRUE, 0);
    }
    selectedCandleMinuteInputVisible_ = false;
    std::fill(openFilterLists_.begin(), openFilterLists_.end(), false);
    filterOptionsLoaded_ = false;
    positionControls();
    updateControls();
    for (std::size_t index = 0; index < reportColumnCount; ++index) {
        if (filterSelected_[index] &&
            reportColumns[index].hasMultiselect &&
            !showFilterOptions(index)) {
            break;
        }
    }
}

/**
 * Ukrywa widok, pozostawiając stan raportu do następnego otwarcia.
 */
void TransactionsPage::close() {
    visible_ = false;
    if (spreadTooltip_ != nullptr) {
        SendMessageW(spreadTooltip_, TTM_POP, 0, 0);
        SendMessageW(spreadTooltip_, TTM_ACTIVATE, FALSE, 0);
    }
    selectedCandleMinuteInputVisible_ = false;
    std::fill(openFilterLists_.begin(), openFilterLists_.end(), false);
    filterOptionsLoaded_ = false;
    positionControls();
    updateControls();
}

/**
 * Informuje, czy widok transakcji jest aktualnie widoczny.
 */
bool TransactionsPage::isVisible() const {
    return visible_;
}

/**
 * Obsługuje przyciski raportu, wybór opcji i zmianę strony tabeli.
 * @param controlId Identyfikator klikniętej kontrolki.
 * @param notificationCode Kod powiadomienia Windows.
 * @return true, jeśli komunikat należał do tego widoku.
 */
bool TransactionsPage::handleCommand(
    int controlId, int notificationCode) {
    if (
        notificationCode == CBN_SELCHANGE &&
        (controlId == fromTimeSelectorId ||
         controlId == toTimeSelectorId)) {
        status_.clear();
        return true;
    }

    if (notificationCode == LBN_SELCHANGE) {
        const int filterIndex = controlId - firstFilterListId;
        if (filterIndex >= 0 &&
            static_cast<std::size_t>(filterIndex) < filterButtonCount) {
            status_.clear();
            const std::size_t selectedFilterIndex =
                static_cast<std::size_t>(filterIndex);
            storeFilterSelection(selectedFilterIndex);
            if (!status_.empty()) {
                updateControls();
                InvalidateRect(parent_, nullptr, TRUE);
                return true;
            }
            if (
                selectedFilterIndex == findReportColumnIndex(productFilterKey) &&
                !refreshAlgorithmOptionsForSelectedProducts()) {
                updateControls();
                InvalidateRect(parent_, nullptr, TRUE);
                return true;
            }
            generateReport(false);
            return true;
        }
    }

    if (notificationCode == CBN_SELCHANGE && controlId == variantSelectorId) {
        // Backend: zmiana wariantu przeładowuje stronę raportu z tymi samymi filtrami.
        const LRESULT selected =
            SendMessageW(variantSelector_, CB_GETCURSEL, 0, 0);
        if (selected == CB_ERR || selected < 0 ||
            static_cast<std::size_t>(selected) >=
                std::size(variantOptions)) {
            return true;
        }
        selectedVariant_ = variantOptions[selected].key;
        if (generated_) {
            currentPage_ = 0;
            loadCurrentPage();
            updateControls();
            InvalidateRect(parent_, nullptr, TRUE);
        }
        return true;
    }

    if (notificationCode != BN_CLICKED) {
        return false;
    }

    HWND timeSelector = nullptr;
    int hourStep = 0;
    switch (controlId) {
    case fromTimeIncreaseButtonId:
        timeSelector = fromTimeSelector_;
        hourStep = 1;
        break;
    case fromTimeDecreaseButtonId:
        timeSelector = fromTimeSelector_;
        hourStep = -1;
        break;
    case toTimeIncreaseButtonId:
        timeSelector = toTimeSelector_;
        hourStep = 1;
        break;
    case toTimeDecreaseButtonId:
        timeSelector = toTimeSelector_;
        hourStep = -1;
        break;
    default:
        break;
    }
    if (timeSelector != nullptr) {
        const LRESULT selectedHour =
            SendMessageW(timeSelector, CB_GETCURSEL, 0, 0);
        if (selectedHour < 0 || selectedHour >= hoursPerDay) {
            status_ = "Nie udało się odczytać wybranej godziny.";
            ErrorLogger::error(status_);
            InvalidateRect(parent_, nullptr, TRUE);
            return true;
        }

        const int nextHour =
            (static_cast<int>(selectedHour) + hourStep + hoursPerDay) %
            hoursPerDay;
        if (SendMessageW(
                timeSelector, CB_SETCURSEL,
                static_cast<WPARAM>(nextHour), 0) == CB_ERR) {
            status_ = "Nie udało się zmienić wybranej godziny.";
            ErrorLogger::error(status_);
            InvalidateRect(parent_, nullptr, TRUE);
            return true;
        }

        status_.clear();
        if (generated_) {
            generateReport(false);
        } else {
            InvalidateRect(parent_, nullptr, TRUE);
        }
        return true;
    }

    if (controlId == selectedCandleMinuteConfirmButtonId) {
        wchar_t inputText[3]{};
        const int textLength = GetWindowTextW(
            selectedCandleMinuteInput_, inputText,
            3);
        int selectedMinute = 0;
        bool isValidMinute = textLength > 0;
        for (int index = 0; index < textLength; ++index) {
            const wchar_t character = inputText[index];
            if (character < L'0' || character > L'9') {
                isValidMinute = false;
                break;
            }
            selectedMinute =
                selectedMinute * 10 + static_cast<int>(character - L'0');
        }
        if (!isValidMinute || selectedMinute < 1 || selectedMinute > 60) {
            status_ = "Podaj numer świecy będący liczbą całkowitą od 1 do 60.";
            InvalidateRect(parent_, nullptr, TRUE);
            return true;
        }

        std::size_t selectedCandleColumn = reportColumnCount;
        for (std::size_t index = 0; index < reportColumnCount; ++index) {
            if (reportColumns[index].key == selectedCandleBalanceColumnKey) {
                selectedCandleColumn = index;
                break;
            }
        }
        if (selectedCandleColumn == reportColumnCount) {
            status_ = "Nie odnaleziono kolumny salda wybranej minuty.";
            ErrorLogger::error(status_);
            InvalidateRect(parent_, nullptr, TRUE);
            return true;
        }
        if (!filterSelected_[selectedCandleColumn]) {
            int selectedWidth = 0;
            for (std::size_t index = 0; index < reportColumnCount; ++index) {
                if (filterSelected_[index]) {
                    selectedWidth += reportColumns[index].widthWeight;
                }
            }
            if (
                selectedWidth +
                    reportColumns[selectedCandleColumn].widthWeight >
                maximumSelectedFilterWidthUnits) {
                status_ =
                    "Można wybrać najwyżej 7 jednostek kolumn; "
                    "data sygnału jest zawsze uwzględniona.";
                InvalidateRect(parent_, nullptr, TRUE);
                return true;
            }
        }
        selectedCandleMinute_ = selectedMinute;
        filterSelected_[selectedCandleColumn] = true;
        selectedCandleMinuteInputVisible_ = false;
        generateReport(false);
        return true;
    }

    if (controlId == generateButtonId) {
        generateReport();
        return true;
    }
    if (controlId == reportGeneratorButtonId) {
        openReportGenerator();
        return true;
    }
    if (controlId == latestTransactionsButtonId) {
        // Backend: przełącznik pokazuje lub ukrywa transakcje bez wyniku 20 min.
        showLatestTransactions_ = !showLatestTransactions_;
        SendMessageW(
            latestTransactionsButton_, BM_SETCHECK,
            showLatestTransactions_ ? BST_CHECKED : BST_UNCHECKED, 0);
        generateReport(false);
        return true;
    }
    if (controlId == previousPageButtonId && currentPage_ > 0) {
        --currentPage_;
    } else if (controlId == nextPageButtonId && hasNextPage_) {
        ++currentPage_;
    } else if (controlId == previousPageButtonId ||
               controlId == nextPageButtonId) {
        return true;
    } else if (controlId >= firstFilterButtonId &&
               controlId <
                   firstFilterButtonId +
                       static_cast<int>(filterButtonCount)) {
        const std::size_t filterIndex =
            static_cast<std::size_t>(controlId - firstFilterButtonId);
        if (filterIndex == legacyButtonIndex) {
            const bool isChecked =
                SendMessageW(filterButtons_[filterIndex], BM_GETCHECK, 0, 0) ==
                BST_CHECKED;
            if (
                filterSelected_[filterIndex] &&
                !openFilterLists_[filterIndex] && !isChecked) {
                SendMessageW(
                    filterButtons_[filterIndex], BM_SETCHECK,
                    BST_CHECKED, 0);
                status_.clear();
                showFilterOptions(filterIndex);
            } else if (isChecked && !filterSelected_[filterIndex]) {
                filterSelected_[filterIndex] = true;
                status_.clear();
                const bool filterOptionsShown =
                    showFilterOptions(filterIndex);
                const std::string filterOptionsError =
                    filterOptionsShown ? "" : status_;
                generateReport(false);
                if (!filterOptionsShown) {
                    status_ = filterOptionsError;
                    updateControls();
                    InvalidateRect(parent_, nullptr, TRUE);
                }
            } else if (!isChecked && filterSelected_[filterIndex]) {
                status_.clear();
                storeFilterSelection(filterIndex);
                const std::string selectionError = status_;
                filterSelected_[filterIndex] = false;
                openFilterLists_[filterIndex] = false;
                generateReport(false);
                if (!selectionError.empty()) {
                    status_ = selectionError;
                    updateControls();
                    InvalidateRect(parent_, nullptr, TRUE);
                }
            }
            return true;
        }

        const bool isChecked =
            SendMessageW(filterButtons_[filterIndex], BM_GETCHECK, 0, 0) ==
            BST_CHECKED;
        if (
            reportColumns[filterIndex].key ==
            selectedCandleBalanceColumnKey) {
            const std::wstring currentMinute = selectedCandleMinute_
                ? std::to_wstring(*selectedCandleMinute_)
                : L"";
            SetWindowTextW(
                selectedCandleMinuteInput_, currentMinute.c_str());
            selectedCandleMinuteInputVisible_ = true;
            status_.clear();
            positionControls();
            updateControls();
            SendMessageW(selectedCandleMinuteInput_, EM_SETSEL, 0, -1);
            SetFocus(selectedCandleMinuteInput_);
            InvalidateRect(parent_, nullptr, TRUE);
            return true;
        }
        if (reportColumns[filterIndex].hasMultiselect &&
            filterSelected_[filterIndex] &&
            !openFilterLists_[filterIndex] && !isChecked) {
            SendMessageW(
                filterButtons_[filterIndex], BM_SETCHECK, BST_CHECKED, 0);
            status_.clear();
            showFilterOptions(filterIndex);
            return true;
        }
        if (isChecked && !filterSelected_[filterIndex]) {
            int selectedWeight = 0;
            for (std::size_t index = 0; index < reportColumnCount; ++index) {
                if (filterSelected_[index]) {
                    selectedWeight += reportColumns[index].widthWeight;
                }
            }
            if (
                selectedWeight + reportColumns[filterIndex].widthWeight >
                maximumSelectedFilterWidthUnits) {
                SendMessageW(
                    filterButtons_[filterIndex], BM_SETCHECK,
                    BST_UNCHECKED, 0);
                status_ =
                    "Można wybrać najwyżej 7 jednostek kolumn; "
                    "data sygnału jest zawsze uwzględniona.";
                InvalidateRect(parent_, nullptr, TRUE);
                return true;
            }
            filterSelected_[filterIndex] = true;
        } else if (!isChecked && filterSelected_[filterIndex]) {
            status_.clear();
            if (reportColumns[filterIndex].hasMultiselect) {
                storeFilterSelection(filterIndex);
            }
            const std::string selectionError = status_;
            filterSelected_[filterIndex] = false;
            openFilterLists_[filterIndex] = false;
            std::string filterUpdateError = selectionError;
            if (
                filterIndex == findReportColumnIndex(productFilterKey) &&
                !refreshAlgorithmOptionsForSelectedProducts() &&
                filterUpdateError.empty()) {
                filterUpdateError = status_;
            }
            positionControls();
            status_.clear();
            generateReport(false);
            if (!filterUpdateError.empty()) {
                status_ = std::move(filterUpdateError);
                updateControls();
                InvalidateRect(parent_, nullptr, TRUE);
            }
            return true;
        }

        status_.clear();
        bool filterOptionsShown = true;
        if (filterSelected_[filterIndex] &&
            reportColumns[filterIndex].hasMultiselect) {
            filterOptionsShown = showFilterOptions(filterIndex);
            if (
                filterOptionsShown &&
                filterIndex == findReportColumnIndex(productFilterKey)) {
                filterOptionsShown =
                    refreshAlgorithmOptionsForSelectedProducts();
            }
        }
        const std::string filterOptionsError =
            filterOptionsShown ? "" : status_;
        generateReport(false);
        if (!filterOptionsShown) {
            status_ = filterOptionsError;
            updateControls();
            InvalidateRect(parent_, nullptr, TRUE);
        }
        return true;
    } else {
        return false;
    }

    loadCurrentPage();
    updateControls();
    InvalidateRect(parent_, nullptr, TRUE);
    return true;
}

/**
 * Sprawdza kliknięcie w komórkę zawierającą klikalne ID sygnału.
 */
bool TransactionsPage::handleSignalIdClick(
    POINT point, std::string& signalId) const {
    std::string clickedSignalId;
    if (!findIdLink(point, "signal_id", clickedSignalId)) {
        return false;
    }
    signalId = std::move(clickedSignalId);
    return true;
}

/**
 * Sprawdza kliknięcie w komórkę zawierającą klikalne ID transakcji.
 */
bool TransactionsPage::handleTransactionIdClick(
    POINT point, std::string& transactionId) const {
    std::string clickedTransactionId;
    if (!findIdLink(point, "transaction_id", clickedTransactionId)) {
        return false;
    }
    transactionId = std::move(clickedTransactionId);
    return true;
}

/**
 * Ustawia kursor dłoni, gdy znajduje się nad komórką linku ID sygnału.
 */
bool TransactionsPage::handleSignalIdSetCursor() const {
    if (parent_ == nullptr) {
        return false;
    }
    POINT cursorPosition{};
    if (!GetCursorPos(&cursorPosition) ||
        !ScreenToClient(parent_, &cursorPosition)) {
        return false;
    }
    std::string linkedId;
    if (!findIdLink(cursorPosition, "signal_id", linkedId) &&
        !findIdLink(cursorPosition, "transaction_id", linkedId)) {
        return false;
    }
    HCURSOR handCursor =
        LoadCursorW(nullptr, MAKEINTRESOURCEW(32649));
    if (handCursor == nullptr) {
        return false;
    }
    SetCursor(handCursor);
    return true;
}

/**
 * Wyznacza komórkę z ID (sygnału lub transakcji) pod kursorem na podstawie
 * geometrii tabeli.
 * @param point Punkt w obszarze klienta okna.
 * @param columnKey Klucz kolumny: "signal_id" albo "transaction_id".
 * @param signalId Otrzymuje ID z klikniętej komórki.
 * @return true, gdy punkt leży nad poprawnym ID w wybranej kolumnie.
 */
bool TransactionsPage::findIdLink(
    POINT point, const std::string& columnKey,
    std::string& signalId) const {
    if (
        parent_ == nullptr || !visible_ || !generated_ || !status_.empty() ||
        report_.rows.empty() || appliedColumns_.empty()) {
        return false;
    }

    const auto signalIdColumn = std::find(
        appliedColumns_.begin(), appliedColumns_.end(), columnKey);
    if (signalIdColumn == appliedColumns_.end()) {
        return false;
    }
    const std::size_t signalIdColumnIndex =
        static_cast<std::size_t>(
            std::distance(appliedColumns_.begin(), signalIdColumn));
    const std::vector<std::size_t> visibleIndexes =
        visibleColumnIndexes();
    const auto visibleSignalIdColumn = std::find(
        visibleIndexes.begin(), visibleIndexes.end(), signalIdColumnIndex);
    if (visibleSignalIdColumn == visibleIndexes.end()) {
        return false;
    }
    const std::size_t visibleSignalIdColumnIndex =
        static_cast<std::size_t>(
            std::distance(visibleIndexes.begin(), visibleSignalIdColumn));

    RECT clientArea{};
    if (!GetClientRect(parent_, &clientArea)) {
        return false;
    }
    RECT tableArea = clientArea;
    tableArea.top += calculateTableTop(parent_, openFilterLists_);
    tableArea.bottom = std::max(
        tableArea.top,
        static_cast<LONG>(
            clientArea.bottom - WindowScale::size(parent_, formMargin)));

    std::size_t summaryPartCount = 0;
    std::size_t additionalSummaryIndex = 0;
    for (std::size_t index = 0; index < appliedColumns_.size(); ++index) {
        if (index < report_.summary.size() &&
            !report_.summary[index].empty()) {
            ++summaryPartCount;
        }
        const std::string& currentColumnKey = appliedColumns_[index];
        if (isAverageSaldoValueColumn(currentColumnKey)) {
            const std::size_t summaryIndex =
                appliedColumns_.size() + 3 + additionalSummaryIndex;
            if (
                summaryIndex < report_.summary.size() &&
                !report_.summary[summaryIndex].empty()) {
                ++summaryPartCount;
            }
            const std::size_t percentageIndex =
                appliedColumns_.size() + 3 +
                countAverageSaldoValueColumns(appliedColumns_) +
                additionalSummaryIndex;
            if (
                percentageIndex < report_.summary.size() &&
                !report_.summary[percentageIndex].empty()) {
                ++summaryPartCount;
            }
            ++additionalSummaryIndex;
        }
        if (
            (currentColumnKey == "deal_20" &&
             !report_.signalStatusSummary.empty()) ||
            (currentColumnKey == "deal_60" &&
             !report_.signalStatus60Summary.empty()) ||
            (currentColumnKey == "transaction_100zl_deal" &&
             !report_.transactionStatusSummary.empty())) {
            ++summaryPartCount;
        }
    }
    const std::size_t summaryLineCount = std::max<std::size_t>(
        1, (summaryPartCount + 2) / 3);
    const LONG rowHeight = std::max<LONG>(
        1, (tableArea.bottom - tableArea.top) /
               static_cast<LONG>(11 + summaryLineCount));
    const LONG firstDataRowTop = tableArea.top + rowHeight;
    if (point.y < firstDataRowTop) {
        return false;
    }
    const std::size_t rowIndex = static_cast<std::size_t>(
        (point.y - firstDataRowTop) / rowHeight);
    if (rowIndex >= 10 || rowIndex >= report_.rows.size() ||
        signalIdColumnIndex >= report_.rows[rowIndex].size()) {
        return false;
    }

    int totalWeight = 0;
    for (const std::size_t columnIndex : visibleIndexes) {
        totalWeight += reportColumnWidthWeight(appliedColumns_[columnIndex]);
    }
    if (totalWeight <= 0) {
        return false;
    }

    const LONG totalWidth = tableArea.right - tableArea.left;
    LONG assignedWidth = 0;
    LONG signalIdCellLeft = tableArea.left;
    LONG signalIdCellWidth = 0;
    for (std::size_t index = 0; index < visibleIndexes.size(); ++index) {
        const std::size_t sourceColumnIndex = visibleIndexes[index];
        const LONG width = index + 1 == visibleIndexes.size()
            ? totalWidth - assignedWidth
            : totalWidth *
                reportColumnWidthWeight(
                    appliedColumns_[sourceColumnIndex]) / totalWeight;
        if (index == visibleSignalIdColumnIndex) {
            signalIdCellWidth = width;
            break;
        }
        signalIdCellLeft += width;
        assignedWidth += width;
    }
    const LONG padding = WindowScale::size(parent_, 4);
    RECT linkCell{
        signalIdCellLeft + padding,
        firstDataRowTop + static_cast<LONG>(rowIndex) * rowHeight,
        signalIdCellLeft + signalIdCellWidth - padding,
        firstDataRowTop + static_cast<LONG>(rowIndex + 1) * rowHeight};
    const std::string& value =
        report_.rows[rowIndex][signalIdColumnIndex];
    if (!isValidSignalId(value) || !PtInRect(&linkCell, point)) {
        return false;
    }
    signalId = value;
    return true;
}

/**
 * Rozmieszcza daty, siatkę filtrów, otwarte listy opcji i przyciski nawigacji.
 */
void TransactionsPage::positionControls() {
    if (parent_ == nullptr) {
        return;
    }

    RECT clientArea{};
    GetClientRect(parent_, &clientArea);
    const int clientWidth = clientArea.right - clientArea.left;
    const int scaledMargin = WindowScale::size(parent_, formMargin);
    const int scaledGap = WindowScale::size(parent_, formGap);
    const int generateWidth =
        WindowScale::size(parent_, generateButtonWidth);
    const int minuteInputWidth = WindowScale::size(parent_, 48);
    const int minuteConfirmWidth = WindowScale::size(parent_, 76);
    const int fieldWidth = std::min(
        WindowScale::size(parent_, 145),
        std::max(
            1, (clientWidth - scaledMargin * 2 - generateWidth -
                scaledGap * 3) /
                   2));
    const int firstX = scaledMargin;
    const int datePickerWidth =
        std::max(1, fieldWidth / datePickerSizeDivisor);
    const int hourStepButtonWidthScaled =
        WindowScale::size(parent_, hourStepButtonWidth);
    const int timeSelectorWidth =
        std::max(1, datePickerWidth - hourStepButtonWidthScaled);
    const int secondX = firstX + datePickerWidth + scaledGap;
    const int generateX = secondX + datePickerWidth + scaledGap;
    const int labelY = WindowScale::size(parent_, formTop);
    const int labelHeightScaled =
        WindowScale::size(parent_, labelHeight / datePickerSizeDivisor);
    const int pickerHeightScaled =
        WindowScale::size(parent_, pickerHeight / datePickerSizeDivisor);
    const int generateButtonHeightScaled =
        WindowScale::size(parent_, pickerHeight);
    const int pickerY = labelY + labelHeightScaled;
    const int timeLabelY = pickerY + pickerHeightScaled + scaledGap;
    const int timePickerY = timeLabelY + labelHeightScaled;
    const int formHeight = std::max(
        generateButtonHeightScaled,
        labelHeightScaled + pickerHeightScaled + scaledGap +
            labelHeightScaled + pickerHeightScaled);
    const int filterTop = labelY + formHeight + scaledGap;
    const int buttonHeight =
        WindowScale::size(parent_, filterButtonHeight);
    const int buttonGap =
        WindowScale::size(parent_, filterButtonGap);
    const int filterListHeightScaled =
        WindowScale::size(
            parent_, filterListHeight / filterListHeightDivisor);
    const int contentWidth =
        std::max(1, clientWidth - scaledMargin * 2);
    const int buttonWidth = std::max(
        1, (contentWidth -
            buttonGap * (filterButtonColumns - 1)) /
               filterButtonColumns);
    const int buttonRowCount = static_cast<int>(
        (filterButtonCount + filterButtonColumns - 1) /
        filterButtonColumns);
    std::vector<bool> rowHasOpenList(
        static_cast<std::size_t>(buttonRowCount), false);
    for (std::size_t index = 0; index < openFilterLists_.size(); ++index) {
        if (openFilterLists_[index]) {
            const std::size_t row =
                index / static_cast<std::size_t>(filterButtonColumns);
            rowHasOpenList[row] = true;
        }
    }
    std::vector<int> expandedRowsBefore(
        static_cast<std::size_t>(buttonRowCount), 0);
    int expandedRowCount = 0;
    for (int row = 0; row < buttonRowCount; ++row) {
        expandedRowsBefore[static_cast<std::size_t>(row)] = expandedRowCount;
        if (rowHasOpenList[static_cast<std::size_t>(row)]) {
            ++expandedRowCount;
        }
    }
    const int pageButtonWidthScaled =
        WindowScale::size(parent_, pageButtonWidth);
    const int pageButtonHeightScaled =
        WindowScale::size(parent_, pageButtonHeight);
    const int pageLabelWidthScaled =
        WindowScale::size(parent_, pageLabelWidth);
    const int pageLabelHeightScaled =
        WindowScale::size(parent_, pageLabelHeight);
    const int paginationRowHeight =
        std::max(pageButtonHeightScaled, pageLabelHeightScaled);
    const int paginationGap = scaledGap;
    const int paginationGroupWidth =
        pageButtonWidthScaled * 2 + pageLabelWidthScaled +
        paginationGap * 2;
    const int paginationGroupX =
        std::max(0, (clientWidth - paginationGroupWidth) / 2);
    const int paginationY = std::max(
        0, calculateTableTop(parent_, openFilterLists_) -
               paginationRowHeight - paginationGap);

    WindowScale::updateFont(
        parent_, controlFont_, controlFontHeight_, 4,
        {fromDateLabel_, fromDatePicker_, toDateLabel_, toDatePicker_,
         fromTimeLabel_, fromTimeSelector_, fromTimeIncreaseButton_,
         fromTimeDecreaseButton_, toTimeLabel_, toTimeSelector_,
         toTimeIncreaseButton_, toTimeDecreaseButton_});
    WindowScale::updateFont(
        parent_, buttonFont_, buttonFontHeight_, 14,
        {previousPageButton_, nextPageButton_, generateButton_,
         latestTransactionsButton_, reportGeneratorButton_,
         selectedCandleMinuteInput_, selectedCandleMinuteConfirmButton_});
    // Front: selektor wariantu używa mniejszej czcionki niż przyciski.
    WindowScale::updateFont(
        parent_, variantFont_, variantFontHeight_, variantControlFontHeight,
        {variantLabel_, variantSelector_});
    WindowScale::updateFont(
        parent_, filterButtonFont_, filterButtonFontHeight_,
        filterButtonFontHeight, filterButtons_);
    for (HWND list : filterLists_) {
        if (list != nullptr) {
            SendMessageW(
                list, WM_SETFONT,
                reinterpret_cast<WPARAM>(controlFont_), TRUE);
        }
    }

    MoveWindow(
        fromDateLabel_, firstX, labelY, datePickerWidth, labelHeightScaled, TRUE);
    MoveWindow(
        fromDatePicker_, firstX, pickerY, datePickerWidth,
        pickerHeightScaled, TRUE);
    MoveWindow(
        toDateLabel_, secondX, labelY, datePickerWidth, labelHeightScaled, TRUE);
    MoveWindow(
        toDatePicker_, secondX, pickerY, datePickerWidth,
        pickerHeightScaled, TRUE);
    MoveWindow(
        fromTimeLabel_, firstX, timeLabelY, datePickerWidth,
        labelHeightScaled, TRUE);
    MoveWindow(
        fromTimeSelector_, firstX, timePickerY, timeSelectorWidth,
        pickerHeightScaled, TRUE);
    const int hourStepButtonHeight =
        std::max(1, pickerHeightScaled / 2);
    const int firstHourStepX = firstX + timeSelectorWidth;
    const int secondHourStepX = secondX + timeSelectorWidth;
    MoveWindow(
        fromTimeIncreaseButton_, firstHourStepX, timePickerY,
        hourStepButtonWidthScaled, hourStepButtonHeight, TRUE);
    MoveWindow(
        fromTimeDecreaseButton_, firstHourStepX,
        timePickerY + hourStepButtonHeight,
        hourStepButtonWidthScaled, hourStepButtonHeight, TRUE);
    MoveWindow(
        toTimeLabel_, secondX, timeLabelY, datePickerWidth,
        labelHeightScaled, TRUE);
    MoveWindow(
        toTimeSelector_, secondX, timePickerY, timeSelectorWidth,
        pickerHeightScaled, TRUE);
    MoveWindow(
        toTimeIncreaseButton_, secondHourStepX, timePickerY,
        hourStepButtonWidthScaled, hourStepButtonHeight, TRUE);
    MoveWindow(
        toTimeDecreaseButton_, secondHourStepX,
        timePickerY + hourStepButtonHeight,
        hourStepButtonWidthScaled, hourStepButtonHeight, TRUE);
    MoveWindow(
        generateButton_, generateX, labelY, generateWidth,
        generateButtonHeightScaled, TRUE);
    const int latestWidth = WindowScale::size(parent_, latestButtonWidth);
    MoveWindow(
        latestTransactionsButton_, generateX + generateWidth + scaledGap,
        labelY, latestWidth, generateButtonHeightScaled, TRUE);
    const int minuteInputX =
        generateX + generateWidth + scaledGap + latestWidth + scaledGap;
    MoveWindow(
        selectedCandleMinuteInput_, minuteInputX, labelY,
        minuteInputWidth, generateButtonHeightScaled, TRUE);
    MoveWindow(
        selectedCandleMinuteConfirmButton_,
        minuteInputX + minuteInputWidth + scaledGap, labelY,
        minuteConfirmWidth, generateButtonHeightScaled, TRUE);
    MoveWindow(
        reportGeneratorButton_,
        minuteInputX + minuteInputWidth + scaledGap + minuteConfirmWidth +
            scaledGap,
        labelY, WindowScale::size(parent_, reportGeneratorButtonWidth),
        generateButtonHeightScaled, TRUE);

    for (std::size_t index = 0; index < filterButtonCount; ++index) {
        const int column = static_cast<int>(index % filterButtonColumns);
        const int row = static_cast<int>(index / filterButtonColumns);
        const int x = scaledMargin + column * (buttonWidth + buttonGap);
        const int y =
            filterTop + row * (buttonHeight + buttonGap) +
            expandedRowsBefore[static_cast<std::size_t>(row)] *
                (filterListHeightScaled + buttonGap);
        MoveWindow(filterButtons_[index], x, y, buttonWidth, buttonHeight, TRUE);
        if (index < filterLists_.size() &&
            filterLists_[index] != nullptr && openFilterLists_[index]) {
            const int listY = y + buttonHeight + buttonGap;
            MoveWindow(
                filterLists_[index], x, listY, buttonWidth,
                filterListHeightScaled, TRUE);
        }
    }

    // Front: szerokość selektora zależy od wolnego miejsca przed lewą strzałką.
    const int variantLabelWidth =
        WindowScale::size(parent_, variantLabelBaseWidth);
    const int variantSelectorX =
        scaledMargin + variantLabelWidth + scaledGap;
    const int variantSelectorWidth = std::max(
        WindowScale::size(parent_, variantSelectorMinWidth),
        std::min(
            WindowScale::size(parent_, variantSelectorMaxWidth),
            paginationGroupX - variantSelectorX - scaledGap));
    MoveWindow(
        variantLabel_, scaledMargin, paginationY, variantLabelWidth,
        pageButtonHeightScaled, TRUE);
    // Wysokość pola obejmuje rozwiniętą listę pięciu wariantów.
    MoveWindow(
        variantSelector_, variantSelectorX, paginationY,
        variantSelectorWidth, WindowScale::size(parent_, 160), TRUE);
    MoveWindow(
        previousPageButton_, paginationGroupX, paginationY,
        pageButtonWidthScaled, pageButtonHeightScaled, TRUE);
    const int pageLabelX =
        paginationGroupX + pageButtonWidthScaled + paginationGap;
    MoveWindow(
        nextPageButton_, pageLabelX + pageLabelWidthScaled + paginationGap,
        paginationY,
        pageButtonWidthScaled, pageButtonHeightScaled, TRUE);
}

/**
 * Rysuje kolumny, maksymalnie dziesięć rekordów i tekstowe podsumowanie.
 * @param deviceContext Kontekst używany do rysowania.
 * @param clientArea Obszar dostępny dla widoku.
 */
void TransactionsPage::draw(HDC deviceContext, RECT& clientArea) const {
    if (spreadTooltip_ != nullptr) {
        const bool showReport = generated_ && status_.empty();
        SendMessageW(spreadTooltip_, TTM_ACTIVATE, showReport, 0);
        if (!showReport) {
            SendMessageW(spreadTooltip_, TTM_POP, 0, 0);
        }
    }

    RECT tableArea = clientArea;
    tableArea.top += calculateTableTop(parent_, openFilterLists_);
    tableArea.bottom = std::max(
        tableArea.top,
        static_cast<LONG>(
            clientArea.bottom - WindowScale::size(parent_, formMargin)));

    if (generated_) {
        const int pageButtonWidthScaled =
            WindowScale::size(parent_, pageButtonWidth);
        const int pageLabelWidthScaled =
            WindowScale::size(parent_, pageLabelWidth);
        const int pageLabelHeightScaled =
            WindowScale::size(parent_, pageLabelHeight);
        const int paginationGap = WindowScale::size(parent_, formGap);
        const int paginationGroupWidth =
            pageButtonWidthScaled * 2 + pageLabelWidthScaled +
            paginationGap * 2;
        const int clientWidth =
            static_cast<int>(clientArea.right - clientArea.left);
        const int paginationGroupX = std::max(
            0, (clientWidth - paginationGroupWidth) / 2);
        const int paginationLabelX =
            paginationGroupX + pageButtonWidthScaled + paginationGap;
        RECT pageBounds{
            paginationLabelX,
            tableArea.top - paginationGap - pageLabelHeightScaled,
            paginationLabelX + pageLabelWidthScaled,
            tableArea.top - paginationGap};
        const std::wstring pageLabel =
            L"Strona " + std::to_wstring(currentPage_ + 1) + L" z " +
            std::to_wstring(std::max<std::size_t>(1, report_.pageCount));
        WindowScale::drawText(
            deviceContext, parent_, pageLabel, pageBounds,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    }

    if (!generated_) {
        const std::string message = !status_.empty()
            ? status_
            : "Ustaw daty, wybierz kolumny i kliknij „Generuj”.";
        std::wstring wideMessage;
        if (!convertUtf8ToWide(message, wideMessage)) {
            wideMessage = L"Nie można wyświetlić instrukcji raportu.";
        }
        WindowScale::drawText(
            deviceContext, parent_, wideMessage, tableArea,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
        return;
    }

    if (!status_.empty()) {
        std::wstring wideStatus;
        if (!convertUtf8ToWide(status_, wideStatus)) {
            wideStatus = L"Nie można wyświetlić tabeli transakcji.";
        }
        WindowScale::drawText(
            deviceContext, parent_, wideStatus, tableArea,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
        return;
    }
    if (appliedColumns_.empty()) {
        return;
    }

    HFONT tableFont = CreateFontW(
        -WindowScale::size(parent_, 10), 0, 0, 0, FW_NORMAL,
        FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    if (tableFont == nullptr) {
        DrawTextW(
            deviceContext, L"Nie można utworzyć tabeli transakcji.", -1,
            &tableArea, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
        return;
    }
    HFONT emphasizedFont = CreateFontW(
        -WindowScale::size(parent_, 10), 0, 0, 0, FW_BOLD,
        FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    if (emphasizedFont == nullptr) {
        ErrorLogger::warning(
            "Nie udało się utworzyć pogrubionej czcionki tabeli.");
    }
    HFONT signalIdLinkFont = CreateFontW(
        -WindowScale::size(parent_, 10), 0, 0, 0, FW_NORMAL,
        FALSE, TRUE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    if (signalIdLinkFont == nullptr) {
        ErrorLogger::warning(
            "Nie udało się utworzyć czcionki linku ID sygnału.");
    }
    HFONT argumentsFont = CreateFontW(
        -WindowScale::size(parent_, 8), 0, 0, 0, FW_NORMAL,
        FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    if (argumentsFont == nullptr) {
        ErrorLogger::warning(
            "Nie udało się utworzyć mniejszej czcionki argumentów AI.");
    }

    std::vector<SummaryPart> summaryParts;
    std::size_t additionalSummaryIndex = 0;
    for (std::size_t columnIndex = 0;
         columnIndex < appliedColumns_.size(); ++columnIndex) {
        const std::string value =
            columnIndex < report_.summary.size()
                ? report_.summary[columnIndex]
                : "";
        std::wstring wideValue;
        if (!convertUtf8ToWide(value, wideValue)) {
            wideValue = L"Nieprawidłowy tekst";
        }

        const std::string& columnKey = appliedColumns_[columnIndex];
        if (!wideValue.empty()) {
            std::wstring label;
            if (columnKey == "signal_status") {
                label = L"Procent dodatnich sygnałów (20 min)";
            } else if (columnKey == "transaction_status") {
                label = L"Procent dodatnich transakcji";
            } else if (columnKey == "deal_20") {
                label = L"Najw. wart. sygn. (20 min)";
            } else if (columnKey == "deal_60") {
                label = L"Najw. wart. sygn. (60 min)";
            } else if (columnKey == averageSaldo20ValueColumnKey) {
                label = L"Wart. średni. salda (20 min)";
            } else if (columnKey == averageSaldo60ValueColumnKey) {
                label = L"Wart. średni. salda (60 min)";
            } else if (columnKey == signalDatetimeColumnKey) {
                label = signalDatetimeColumnLabel;
            } else if (
                columnKey == selectedCandleBalanceColumnKey &&
                selectedCandleMinute_) {
                label = L"Saldo – minuta " +
                    std::to_wstring(*selectedCandleMinute_);
            } else {
                const auto definition = std::find_if(
                    reportColumns.begin(), reportColumns.end(),
                    [&columnKey](const ReportColumnDefinition& column) {
                        return columnKey == column.key;
                    });
                if (definition != reportColumns.end()) {
                    label = definition->label;
                } else {
                    label = L"Podsumowanie";
                }
            }

            if (columnKey == "signal_status" ||
                columnKey == "transaction_status") {
                const std::size_t percentPosition = wideValue.find(L'%');
                if (percentPosition != std::wstring::npos) {
                    wideValue = wideValue.substr(0, percentPosition);
                    if (!wideValue.empty() && wideValue.front() == L'+') {
                        wideValue.erase(wideValue.begin());
                    }
                    wideValue += L'%';
                }
            } else {
                const std::size_t separatorPosition = wideValue.find(L':');
                if (separatorPosition != std::wstring::npos) {
                    const std::wstring operation =
                        wideValue.substr(0, separatorPosition);
                    if (operation == L"Średnia" || operation == L"Suma") {
                        label += operation == L"Średnia"
                            ? L" (średnia)"
                            : L" (suma)";
                        wideValue.erase(0, separatorPosition + 1);
                        const std::size_t firstValueCharacter =
                            wideValue.find_first_not_of(L' ');
                        wideValue = firstValueCharacter == std::wstring::npos
                            ? L""
                            : wideValue.substr(firstValueCharacter);
                    }
                }
            }
            COLORREF valueColor = defaultSummaryColor;
            if (
                columnKey == "saldo_20_aggr_candles" ||
                columnKey == "best_candle_20_minute" ||
                columnKey == "deal_20" ||
                columnKey == averageSaldo20ColumnKey ||
                columnKey == averageSaldo20ValueColumnKey) {
                valueColor = summary20MinuteColor;
            } else if (
                columnKey == "saldo_60_aggr_candles" ||
                columnKey == "best_candle_60_minute" ||
                columnKey == "deal_60" ||
                columnKey == averageSaldo60ColumnKey ||
                columnKey == averageSaldo60ValueColumnKey) {
                valueColor = summary60MinuteColor;
            }
            summaryParts.push_back({
                std::move(label), std::move(wideValue), valueColor});
        }

        if (isAverageSaldoValueColumn(columnKey)) {
            const std::size_t summaryIndex =
                appliedColumns_.size() + 3 + additionalSummaryIndex;
            const std::size_t averagePercentageIndex =
                appliedColumns_.size() + 3 +
                countAverageSaldoValueColumns(appliedColumns_) +
                additionalSummaryIndex;
            ++additionalSummaryIndex;
            const bool isTwentyMinuteValue =
                columnKey == averageSaldo20ValueColumnKey;
            if (
                summaryIndex < report_.summary.size() &&
                !report_.summary[summaryIndex].empty()) {
                std::wstring extraValue;
                if (!convertUtf8ToWide(
                        report_.summary[summaryIndex], extraValue)) {
                    extraValue = L"Nieprawidłowy tekst";
                }
                const std::size_t separatorPosition =
                    extraValue.find(L':');
                if (separatorPosition != std::wstring::npos) {
                    extraValue.erase(0, separatorPosition + 1);
                    const std::size_t firstValueCharacter =
                        extraValue.find_first_not_of(L' ');
                    extraValue = firstValueCharacter == std::wstring::npos
                        ? L""
                        : extraValue.substr(firstValueCharacter);
                }
                summaryParts.push_back({
                    isTwentyMinuteValue
                        ? L"Wart. średni. salda (20 min) (suma)"
                        : L"Wart. średni. salda (60 min) (suma)",
                    std::move(extraValue),
                    isTwentyMinuteValue
                        ? summary20MinuteColor
                        : summary60MinuteColor});
            }

            // Front: procent dodatnich sygnałów ŚREDNIO (znak średniego salda).
            if (
                averagePercentageIndex < report_.summary.size() &&
                !report_.summary[averagePercentageIndex].empty()) {
                std::wstring percentageValue;
                if (!convertUtf8ToWide(
                        report_.summary[averagePercentageIndex],
                        percentageValue)) {
                    percentageValue = L"Nieprawidłowy tekst";
                }
                const std::size_t percentPosition =
                    percentageValue.find(L'%');
                if (percentPosition != std::wstring::npos) {
                    percentageValue =
                        percentageValue.substr(0, percentPosition);
                    if (!percentageValue.empty() &&
                        percentageValue.front() == L'+') {
                        percentageValue.erase(percentageValue.begin());
                    }
                    percentageValue += L'%';
                }
                summaryParts.push_back({
                    isTwentyMinuteValue
                        ? L"Procent dodatnich sygnałów ŚREDNIO (20 min)"
                        : L"Procent dodatnich sygnałów ŚREDNIO (60 min)",
                    std::move(percentageValue),
                    isTwentyMinuteValue
                        ? summary20MinuteColor
                        : summary60MinuteColor});
            }
        }

        const std::string* profitabilitySummary = nullptr;
        const wchar_t* profitabilityLabel = nullptr;
        COLORREF profitabilityColor = defaultSummaryColor;
        if (columnKey == "deal_20") {
            profitabilitySummary = &report_.signalStatusSummary;
            profitabilityLabel = L"Procent dodatnich sygnałów MAX (20 min)";
            profitabilityColor = summary20MinuteColor;
        } else if (columnKey == "deal_60") {
            profitabilitySummary = &report_.signalStatus60Summary;
            profitabilityLabel = L"Procent dodatnich sygnałów MAX (60 min)";
            profitabilityColor = summary60MinuteColor;
        } else if (columnKey == "transaction_100zl_deal") {
            profitabilitySummary = &report_.transactionStatusSummary;
            profitabilityLabel = L"Procent dodatnich transakcji";
        }
        if (profitabilitySummary != nullptr &&
            !profitabilitySummary->empty()) {
            std::wstring profitabilityValue;
            if (!convertUtf8ToWide(
                    *profitabilitySummary, profitabilityValue)) {
                profitabilityValue = L"Nieprawidłowy tekst";
            }
            const std::size_t percentPosition =
                profitabilityValue.find(L'%');
            if (percentPosition != std::wstring::npos) {
                profitabilityValue =
                    profitabilityValue.substr(0, percentPosition);
                if (!profitabilityValue.empty() &&
                    profitabilityValue.front() == L'+') {
                    profitabilityValue.erase(profitabilityValue.begin());
                }
                profitabilityValue += L'%';
            }
            summaryParts.emplace_back(
                SummaryPart{
                    profitabilityLabel,
                    std::move(profitabilityValue),
                    profitabilityColor});
        }
    }

    // Każdy wiersz podsumowania zawiera najwyżej trzy pozycje.
    const std::size_t summaryLineCount = std::max<std::size_t>(
        1, (summaryParts.size() + 2) / 3);
    const HGDIOBJ previousFont = SelectObject(deviceContext, tableFont);
    const LONG totalWidth = tableArea.right - tableArea.left;
    const LONG padding = WindowScale::size(parent_, 4);
    const LONG rowHeight = std::max<LONG>(
        1, (tableArea.bottom - tableArea.top) /
               static_cast<LONG>(11 + summaryLineCount));
    const int headerHeight = static_cast<int>(rowHeight);
    RECT headerBackground{
        tableArea.left, tableArea.top,
        tableArea.right, tableArea.top + headerHeight};
    HBRUSH headerBrush = CreateSolidBrush(RGB(230, 235, 242));
    HBRUSH summaryBrush = CreateSolidBrush(RGB(240, 240, 240));
    if (headerBrush != nullptr) {
        FillRect(deviceContext, &headerBackground, headerBrush);
        DeleteObject(headerBrush);
    }

    const std::vector<std::size_t> visibleIndexes =
        visibleColumnIndexes();
    std::vector<int> columnWidths;
    columnWidths.reserve(visibleIndexes.size());
    int totalWeight = 0;
    for (const std::size_t columnIndex : visibleIndexes) {
        totalWeight +=
            reportColumnWidthWeight(appliedColumns_[columnIndex]);
    }
    LONG assignedWidth = 0;
    for (std::size_t index = 0; index < visibleIndexes.size(); ++index) {
        const std::size_t sourceColumnIndex = visibleIndexes[index];
        const int weight =
            reportColumnWidthWeight(appliedColumns_[sourceColumnIndex]);
        const LONG width = index + 1 == visibleIndexes.size()
            ? totalWidth - assignedWidth
            : totalWidth * weight / totalWeight;
        columnWidths.push_back(static_cast<int>(width));
        assignedWidth += width;
    }

    LONG rowTop = tableArea.top;
    LONG columnLeft = tableArea.left;
    SetTextColor(deviceContext, RGB(0, 0, 0));
    SetBkMode(deviceContext, TRANSPARENT);

    for (std::size_t visibleIndex = 0;
         visibleIndex < visibleIndexes.size(); ++visibleIndex) {
        const std::size_t columnIndex = visibleIndexes[visibleIndex];
        const auto definition = std::find_if(
            reportColumns.begin(), reportColumns.end(),
            [this, columnIndex](const ReportColumnDefinition& column) {
                return appliedColumns_[columnIndex] == column.key;
            });
        std::wstring title;
        if (definition != reportColumns.end()) {
            title = definition->label;
        } else if (appliedColumns_[columnIndex] ==
                   signalDatetimeColumnKey) {
            title = signalDatetimeColumnLabel;
        }
        if (
            appliedColumns_[columnIndex] ==
                selectedCandleBalanceColumnKey &&
            selectedCandleMinute_) {
            title = L"Saldo – minuta " +
                std::to_wstring(*selectedCandleMinute_);
        }
        RECT cell{
            columnLeft + padding, rowTop,
            columnLeft + columnWidths[visibleIndex] - padding,
            rowTop + rowHeight};
        drawCell(deviceContext, title, cell);
        columnLeft += columnWidths[visibleIndex];
    }

    const LONG firstDataRowTop = tableArea.top + rowHeight;
    // Front: źródło pozostaje w podpowiedzi, bez dodatkowej kolumny tabeli.
    if (spreadTooltip_ != nullptr) {
        std::size_t spreadVisibleIndex = visibleIndexes.size();
        for (std::size_t visibleIndex = 0;
             visibleIndex < visibleIndexes.size(); ++visibleIndex) {
            if (
                appliedColumns_[visibleIndexes[visibleIndex]] == "spread") {
                spreadVisibleIndex = visibleIndex;
                break;
            }
        }
        LONG spreadColumnLeft = tableArea.left;
        for (std::size_t index = 0;
             index < spreadVisibleIndex; ++index) {
            spreadColumnLeft += columnWidths[index];
        }
        const bool spreadIsVisible =
            spreadVisibleIndex < visibleIndexes.size();
        for (std::size_t rowIndex = 0;
             rowIndex < spreadTooltipRowCount; ++rowIndex) {
            std::wstring& tooltipText = spreadTooltipTexts_[rowIndex];
            tooltipText.clear();
            if (
                spreadIsVisible &&
                rowIndex < report_.spreadSources.size()) {
                const std::string& source =
                    report_.spreadSources[rowIndex];
                if (source == "transactions") {
                    tooltipText =
                        L"Transactions – spread rzeczywisty";
                } else if (source == "signal_potential") {
                    tooltipText =
                        L"Signal Potential – wartość użyta jako fallback";
                } else if (source == "missing") {
                    tooltipText = L"Brak danych";
                }
            }

            TOOLINFOW toolInfo{};
            // Backend: bez Common Controls 6 Windows przyjmuje tylko rozmiar V2.
            toolInfo.cbSize = TTTOOLINFOW_V2_SIZE;
            toolInfo.uFlags = TTF_SUBCLASS;
            toolInfo.hwnd = parent_;
            toolInfo.uId = static_cast<UINT_PTR>(
                spreadTooltipFirstId + static_cast<int>(rowIndex));
            toolInfo.rect = spreadIsVisible
                ? RECT{
                      spreadColumnLeft,
                      firstDataRowTop +
                          static_cast<LONG>(rowIndex) * rowHeight,
                      spreadColumnLeft + columnWidths[spreadVisibleIndex],
                      firstDataRowTop +
                          static_cast<LONG>(rowIndex + 1) * rowHeight}
                : RECT{0, 0, 0, 0};
            toolInfo.lpszText =
                const_cast<LPWSTR>(tooltipText.c_str());
            SendMessageW(
                spreadTooltip_, TTM_UPDATETIPTEXTW, 0,
                reinterpret_cast<LPARAM>(&toolInfo));
            SendMessageW(
                spreadTooltip_, TTM_NEWTOOLRECTW, 0,
                reinterpret_cast<LPARAM>(&toolInfo));
        }
    }
    if (report_.rows.empty()) {
        RECT emptyBounds{
            tableArea.left + padding, firstDataRowTop,
            tableArea.right - padding, firstDataRowTop + rowHeight};
        DrawTextW(
            deviceContext, L"Brak transakcji spełniających filtry.", -1,
            &emptyBounds,
            DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
    }

    for (std::size_t rowIndex = 0; rowIndex < 10; ++rowIndex) {
        rowTop = firstDataRowTop +
                 static_cast<LONG>(rowIndex) * rowHeight;
        columnLeft = tableArea.left;
        for (std::size_t visibleIndex = 0;
             visibleIndex < visibleIndexes.size(); ++visibleIndex) {
            const std::size_t columnIndex = visibleIndexes[visibleIndex];
            std::string value;
            if (rowIndex < report_.rows.size() &&
                columnIndex < report_.rows[rowIndex].size()) {
                value = report_.rows[rowIndex][columnIndex];
            }
            const std::string& columnKey = appliedColumns_[columnIndex];
            const std::string displayValue =
                columnKey == algorithmFilterKey
                    ? std::string(displayAlgorithmName(value))
                    : value;
            std::wstring wideValue;
            if (!convertUtf8ToWide(displayValue, wideValue)) {
                wideValue = L"Nieprawidłowy tekst";
            }
            if (
                appliedColumns_[columnIndex] == signalDatetimeColumnKey) {
                wideValue = formatSignalDatetime(wideValue);
            }
            RECT cell{
                columnLeft + padding, rowTop,
                columnLeft + columnWidths[visibleIndex] - padding,
                rowTop + rowHeight};
            COLORREF valueColor = RGB(0, 0, 0);
            const bool signalIdLink =
                (columnKey == "signal_id" ||
                 columnKey == "transaction_id") &&
                isValidSignalId(value);
            if (signalIdLink) {
                valueColor = signalIdLinkColor;
            } else if (
                columnKey == "saldo_20_aggr_candles" ||
                columnKey == "best_candle_20_minute" ||
                columnKey == "deal_20" ||
                columnKey == averageSaldo20ColumnKey ||
                columnKey == averageSaldo20ValueColumnKey) {
                valueColor = summary20MinuteColor;
            } else if (
                columnKey == "saldo_60_aggr_candles" ||
                columnKey == "best_candle_60_minute" ||
                columnKey == "deal_60" ||
                columnKey == averageSaldo60ColumnKey ||
                columnKey == averageSaldo60ValueColumnKey) {
                valueColor = summary60MinuteColor;
            } else if (
                columnKey == "transaction_saldo" ||
                columnKey == "transaction_100zl_deal") {
                valueColor = defaultSummaryColor;
            } else if (columnKey == "ai_decision") {
                if (value == "accept" || value == "ACCEPT") {
                    valueColor = RGB(0, 128, 0);
                } else if (value == "decline" || value == "DECLINE") {
                    valueColor = RGB(200, 0, 0);
                }
            }
            SetTextColor(deviceContext, valueColor);
            const bool emphasizeValue =
                columnKey == "saldo_20_aggr_candles" ||
                columnKey == "best_candle_20_minute" ||
                columnKey == "deal_20" ||
                columnKey == averageSaldo20ColumnKey ||
                columnKey == averageSaldo20ValueColumnKey ||
                columnKey == "saldo_60_aggr_candles" ||
                columnKey == "best_candle_60_minute" ||
                columnKey == "deal_60" ||
                columnKey == averageSaldo60ColumnKey ||
                columnKey == averageSaldo60ValueColumnKey ||
                columnKey == "transaction_saldo" ||
                columnKey == "transaction_100zl_deal";
            if (signalIdLink && signalIdLinkFont != nullptr) {
                SelectObject(deviceContext, signalIdLinkFont);
            } else if (emphasizeValue && emphasizedFont != nullptr) {
                SelectObject(deviceContext, emphasizedFont);
            }
            if (
                appliedColumns_[columnIndex] ==
                    "ai_decision_reason_msg" &&
                argumentsFont != nullptr) {
                const HGDIOBJ previousCellFont =
                    SelectObject(deviceContext, argumentsFont);
                DrawTextW(
                    deviceContext, wideValue.c_str(),
                    static_cast<int>(wideValue.size()), &cell,
                    DT_LEFT | DT_VCENTER | DT_WORDBREAK);
                SelectObject(deviceContext, previousCellFont);
            } else {
                drawCell(deviceContext, wideValue, cell);
            }
            SelectObject(deviceContext, tableFont);
            SetTextColor(deviceContext, RGB(0, 0, 0));
            columnLeft += columnWidths[visibleIndex];
        }
    }

    const LONG summaryTop = firstDataRowTop + rowHeight * 10;
    RECT summaryBackground{
        tableArea.left, summaryTop,
        tableArea.right, tableArea.bottom};
    if (summaryBrush != nullptr) {
        FillRect(deviceContext, &summaryBackground, summaryBrush);
        DeleteObject(summaryBrush);
    }

    if (!summaryParts.empty()) {
        HFONT summaryValueFont = CreateFontW(
            -WindowScale::size(parent_, 10), 0, 0, 0, FW_BOLD,
            FALSE, FALSE, FALSE, DEFAULT_CHARSET,
            OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
            DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
        if (summaryValueFont == nullptr) {
            ErrorLogger::warning(
                "Nie udało się utworzyć pogrubionej czcionki podsumowania.");
        }
        SetTextColor(deviceContext, RGB(0, 0, 0));
        for (std::size_t line = 0; line < summaryLineCount; ++line) {
            LONG textX = tableArea.left + padding;
            const LONG lineTop =
                summaryTop + static_cast<LONG>(line) * rowHeight;
            const LONG textY = lineTop +
                std::max<LONG>(
                    0, (rowHeight - WindowScale::size(parent_, 12)) / 2);
            const std::size_t firstPart = line * 3;
            const std::size_t lineEnd =
                std::min(firstPart + 3, summaryParts.size());
            for (std::size_t index = firstPart; index < lineEnd; ++index) {
                const std::wstring label =
                    summaryParts[index].label + L": ";
                SIZE textSize{};
                GetTextExtentPoint32W(
                    deviceContext, label.c_str(),
                    static_cast<int>(label.size()), &textSize);
                TextOutW(
                    deviceContext, textX, textY, label.c_str(),
                    static_cast<int>(label.size()));
                textX += textSize.cx;

                if (summaryValueFont != nullptr) {
                    SelectObject(deviceContext, summaryValueFont);
                }
                SetTextColor(deviceContext, summaryParts[index].valueColor);
                const std::wstring& value = summaryParts[index].value;
                GetTextExtentPoint32W(
                    deviceContext, value.c_str(),
                    static_cast<int>(value.size()), &textSize);
                TextOutW(
                    deviceContext, textX, textY, value.c_str(),
                    static_cast<int>(value.size()));
                textX += textSize.cx;
                SelectObject(deviceContext, tableFont);
                SetTextColor(deviceContext, RGB(0, 0, 0));

                if (index + 1 < lineEnd) {
                    constexpr wchar_t separator[] = L"; ";
                    GetTextExtentPoint32W(
                        deviceContext, separator, 2, &textSize);
                    TextOutW(deviceContext, textX, textY, separator, 2);
                    textX += textSize.cx;
                }
            }
        }
        if (summaryValueFont != nullptr) {
            DeleteObject(summaryValueFont);
        }
    }

    SelectObject(deviceContext, previousFont);
    if (argumentsFont != nullptr) {
        DeleteObject(argumentsFont);
    }
    if (emphasizedFont != nullptr) {
        DeleteObject(emphasizedFont);
    }
    if (signalIdLinkFont != nullptr) {
        DeleteObject(signalIdLinkFont);
    }
    DeleteObject(tableFont);
}

/**
 * Pobiera bieżącą stronę raportu z zapamiętanym zakresem dat i filtrami.
 */
void TransactionsPage::loadCurrentPage() {
    TransactionReportPage receivedReport;
    std::string error;
    if (!CandleHistoryClient::fetchTransactionReportPage(
            appliedStartDate_, appliedEndDate_, currentPage_,
            appliedColumns_, appliedFilters_,
            selectedCandleMinute_.value_or(0), showLatestTransactions_,
            receivedReport, error, selectedVariant_,
            appliedStartTime_, appliedEndTime_)) {
        report_ = {};
        hasNextPage_ = false;
        ErrorLogger::error(error);
        status_ = std::move(error);
        return;
    }

    report_ = std::move(receivedReport);
    hasNextPage_ = report_.hasNextPage;
    status_.clear();
}

// Backend: przekazuje do generatora zakres dat i filtry z formularza (wszystkie strony).
/**
 * Odczytuje zakres dat i filtry formularza i otwiera okno generatora raportów.
 * Raport nie zależy od strony tabeli ani od przełącznika najnowszych transakcji.
 */
void TransactionsPage::openReportGenerator() {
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

    TransactionExportConfig config;
    config.startDate = formatDate(startDate);
    config.endDate = formatDate(endDate);
    if (config.endDate < config.startDate) {
        status_ = "Data „do” nie może być wcześniejsza niż data „od”.";
        InvalidateRect(parent_, nullptr, TRUE);
        return;
    }
    config.filters = selectedFilterValues();
    config.variants = {selectedVariant_};
    status_.clear();
    TransactionReportDialog::show(instance_, parent_, config);
    InvalidateRect(parent_, nullptr, TRUE);
}

/**
 * Odczytuje zakres, wybrane kolumny i filtry oraz generuje nowy raport.
 * @param closeFilterLists Czy zamknąć listy opcji po wygenerowaniu raportu.
 */
void TransactionsPage::generateReport(bool closeFilterLists) {
    generated_ = false;
    currentPage_ = 0;
    hasNextPage_ = false;
    report_ = {};
    status_.clear();

    SYSTEMTIME startDate{};
    SYSTEMTIME endDate{};
    if (SendMessageW(
            fromDatePicker_, DTM_GETSYSTEMTIME, 0,
            reinterpret_cast<LPARAM>(&startDate)) != GDT_VALID ||
        SendMessageW(
            toDatePicker_, DTM_GETSYSTEMTIME, 0,
            reinterpret_cast<LPARAM>(&endDate)) != GDT_VALID) {
        status_ = "Nie udało się odczytać wybranego zakresu dat.";
    } else {
        const LRESULT startHour =
            SendMessageW(fromTimeSelector_, CB_GETCURSEL, 0, 0);
        const LRESULT endHour =
            SendMessageW(toTimeSelector_, CB_GETCURSEL, 0, 0);
        if (
            startHour < 0 || startHour >= hoursPerDay ||
            endHour < 0 || endHour >= hoursPerDay) {
            status_ = "Nie udało się odczytać wybranego zakresu godzin.";
        } else {
            appliedStartDate_ = formatDate(startDate);
            appliedEndDate_ = formatDate(endDate);
            appliedStartTime_ = startHour == endHour
                ? ""
                : formatHour(static_cast<int>(startHour));
            appliedEndTime_ = startHour == endHour
                ? ""
                : formatHour(static_cast<int>(endHour));
            if (appliedEndDate_ < appliedStartDate_) {
                status_ = "Data „do” nie może być wcześniejsza niż data „od”.";
            } else if (startHour > endHour) {
                status_ =
                    "Godzina „od” nie może być późniejsza niż godzina „do”.";
            } else {
                appliedColumns_ = selectedColumnKeys();
                appliedFilters_ = selectedFilterValues();
                generated_ = true;
                if (closeFilterLists) {
                    std::fill(
                        openFilterLists_.begin(),
                        openFilterLists_.end(), false);
                }
                positionControls();
                loadCurrentPage();
            }
        }
    }

    updateControls();
    InvalidateRect(parent_, nullptr, TRUE);
}

/**
 * Pobiera świeże opcje z API i pokazuje listę dla wskazanego przycisku.
 * @param filterIndex Indeks pola w konfiguracji przycisków raportu.
 * @return true, jeśli pobrano i pokazano listę opcji.
 * @throws std::bad_alloc Gdy nie można przydzielić pamięci na opcje.
 */
bool TransactionsPage::showFilterOptions(std::size_t filterIndex) {
    if (filterIndex >= filterButtonCount ||
        (filterIndex != legacyButtonIndex &&
         !reportColumns[filterIndex].hasMultiselect) ||
        filterLists_[filterIndex] == nullptr) {
        return false;
    }

    if (!filterOptionsLoaded_) {
        std::map<std::string, std::vector<TransactionReportFilterOption>>
            receivedOptions;
        std::string error;
        if (!CandleHistoryClient::fetchTransactionReportOptions(
                receivedOptions, error)) {
            ErrorLogger::error(error);
            status_ = std::move(error);
            updateControls();
            InvalidateRect(parent_, nullptr, TRUE);
            return false;
        }
        filterOptions_ = std::move(receivedOptions);
        filterOptionsLoaded_ = true;
    }

    const std::string filterKey = filterIndex == legacyButtonIndex
        ? "signal_era"
        : reportColumns[filterIndex].key;
    std::vector<TransactionReportFilterOption> filteredAlgorithmOptions;
    const std::vector<TransactionReportFilterOption>* optionsToShow = nullptr;
    if (filterKey == algorithmFilterKey) {
        const std::size_t productIndex =
            findReportColumnIndex(productFilterKey);
        const auto allProductOptions = filterOptions_.find(
            std::string(productFilterKey));
        const bool restrictToProducts =
            productIndex < reportColumnCount &&
            filterSelected_[productIndex] &&
            !selectedFilterValues_[productIndex].empty() &&
            allProductOptions != filterOptions_.end() &&
            std::any_of(
                allProductOptions->second.begin(),
                allProductOptions->second.end(),
                [this, productIndex](const TransactionReportFilterOption& option) {
                    return std::find(
                        selectedFilterValues_[productIndex].begin(),
                        selectedFilterValues_[productIndex].end(),
                        option.value) ==
                        selectedFilterValues_[productIndex].end();
                });
        filteredAlgorithmOptions = algorithmOptionsForProducts(
            productIndex < reportColumnCount
                ? selectedFilterValues_[productIndex]
                : std::vector<std::string>{},
            restrictToProducts);
        optionsToShow = &filteredAlgorithmOptions;
    } else {
        const auto foundOptions = filterOptions_.find(filterKey);
        if (foundOptions != filterOptions_.end()) {
            optionsToShow = &foundOptions->second;
        }
    }
    const std::vector<TransactionReportFilterOption> emptyOptions;
    const std::vector<TransactionReportFilterOption>& filterOptions =
        optionsToShow == nullptr ? emptyOptions : *optionsToShow;
    const std::vector<std::string>& previousValues =
        selectedFilterValues_[filterIndex];
    std::vector<std::string> optionValues;
    std::vector<std::string> validSelectedValues;
    optionValues.reserve(filterOptions.size());
    validSelectedValues.reserve(previousValues.size());

    SendMessageW(
        filterLists_[filterIndex], LB_RESETCONTENT, 0, 0);
    for (const TransactionReportFilterOption& option : filterOptions) {
        const std::string_view optionLabel =
            filterKey == algorithmFilterKey
                ? displayAlgorithmName(option.label)
                : std::string_view(option.label);
        const std::string displayLabel(optionLabel);
        std::wstring wideLabel;
        if (!convertUtf8ToWide(displayLabel, wideLabel)) {
            status_ = "API zwróciło nieprawidłowy tekst opcji filtra.";
            ErrorLogger::error(status_);
            updateControls();
            InvalidateRect(parent_, nullptr, TRUE);
            return false;
        }
        const LRESULT itemIndex = SendMessageW(
            filterLists_[filterIndex], LB_ADDSTRING, 0,
            reinterpret_cast<LPARAM>(wideLabel.c_str()));
        if (itemIndex == LB_ERR || itemIndex == LB_ERRSPACE) {
            status_ = "Nie udało się wypełnić listy opcji filtra.";
            ErrorLogger::error(status_);
            updateControls();
            InvalidateRect(parent_, nullptr, TRUE);
            return false;
        }
        optionValues.push_back(option.value);
        if (std::find(
                previousValues.begin(), previousValues.end(),
                option.value) != previousValues.end()) {
            validSelectedValues.push_back(option.value);
            SendMessageW(
                filterLists_[filterIndex], LB_SETSEL, TRUE, itemIndex);
        }
    }
    SendMessageW(
        filterLists_[filterIndex], LB_SETHORIZONTALEXTENT,
        static_cast<WPARAM>(WindowScale::size(parent_, 1200)), 0);

    filterOptionValues_[filterIndex] = std::move(optionValues);
    selectedFilterValues_[filterIndex] = std::move(validSelectedValues);
    openFilterLists_[filterIndex] = true;
    status_.clear();
    positionControls();
    updateControls();
    InvalidateRect(parent_, nullptr, TRUE);
    return true;
}

// Backend
/**
 * Zwraca algorytmy mające przypisanie do przynajmniej jednego wybranego instrumentu.
 */
std::vector<TransactionReportFilterOption>
TransactionsPage::algorithmOptionsForProducts(
    const std::vector<std::string>& products,
    bool restrictToProducts) const {
    const auto allAlgorithms = filterOptions_.find(
        std::string(algorithmFilterKey));
    if (allAlgorithms == filterOptions_.end()) {
        return {};
    }
    if (!restrictToProducts) {
        return allAlgorithms->second;
    }

    std::vector<TransactionReportFilterOption> matchingAlgorithms;
    for (const TransactionReportFilterOption& algorithm :
         allAlgorithms->second) {
        const bool matchesSelectedProduct = std::any_of(
            products.begin(), products.end(),
            [this, &algorithm](const std::string& product) {
                const std::string optionKey =
                    std::string(algorithmProductOptionPrefix) + product;
                const auto productAlgorithms =
                    filterOptions_.find(optionKey);
                return productAlgorithms != filterOptions_.end() &&
                    std::any_of(
                        productAlgorithms->second.begin(),
                        productAlgorithms->second.end(),
                        [&algorithm](
                            const TransactionReportFilterOption& option) {
                            return option.value == algorithm.value;
                        });
            });
        if (matchesSelectedProduct) {
            matchingAlgorithms.push_back(algorithm);
        }
    }
    return matchingAlgorithms;
}

/**
 * Aktualizuje wybór algorytmów po zmianie instrumentów.
 */
bool TransactionsPage::refreshAlgorithmOptionsForSelectedProducts() {
    const std::size_t productIndex =
        findReportColumnIndex(productFilterKey);
    const std::size_t algorithmIndex =
        findReportColumnIndex(algorithmFilterKey);
    if (
        productIndex >= reportColumnCount ||
        algorithmIndex >= reportColumnCount) {
        return true;
    }

    const auto allProductOptions = filterOptions_.find(
        std::string(productFilterKey));
    const bool restrictToProducts =
        filterSelected_[productIndex] &&
        !selectedFilterValues_[productIndex].empty() &&
        allProductOptions != filterOptions_.end() &&
        std::any_of(
            allProductOptions->second.begin(),
            allProductOptions->second.end(),
            [this, productIndex](const TransactionReportFilterOption& option) {
                return std::find(
                    selectedFilterValues_[productIndex].begin(),
                    selectedFilterValues_[productIndex].end(),
                    option.value) ==
                    selectedFilterValues_[productIndex].end();
            });
    const std::vector<TransactionReportFilterOption> availableAlgorithms =
        algorithmOptionsForProducts(
            selectedFilterValues_[productIndex], restrictToProducts);
    auto& selectedAlgorithms = selectedFilterValues_[algorithmIndex];
    selectedAlgorithms.erase(
        std::remove_if(
            selectedAlgorithms.begin(), selectedAlgorithms.end(),
            [&availableAlgorithms](
                const std::string& selectedAlgorithm) {
                return std::none_of(
                    availableAlgorithms.begin(), availableAlgorithms.end(),
                    [&selectedAlgorithm](
                        const TransactionReportFilterOption& option) {
                        return option.value == selectedAlgorithm;
                    });
            }),
        selectedAlgorithms.end());

    if (openFilterLists_[algorithmIndex]) {
        return showFilterOptions(algorithmIndex);
    }
    return true;
}

// Front
/**
 * Zwraca indeksy kolumn poza kolumną Instrument, gdy oba filtry zawężają wyniki.
 */
std::vector<std::size_t> TransactionsPage::visibleColumnIndexes() const {
    std::vector<std::size_t> visibleIndexes;
    visibleIndexes.reserve(appliedColumns_.size());
    const bool hideInstrument = shouldHideInstrumentColumn();
    for (std::size_t index = 0; index < appliedColumns_.size(); ++index) {
        if (hideInstrument && appliedColumns_[index] == productFilterKey) {
            continue;
        }
        visibleIndexes.push_back(index);
    }
    return visibleIndexes;
}

/**
 * Ukrywa Instrument tylko dla konkretnych, niepełnych wyborów obu filtrów.
 */
bool TransactionsPage::shouldHideInstrumentColumn() const {
    const auto selectedProducts = appliedFilters_.find(
        std::string(productFilterKey));
    const auto selectedAlgorithms = appliedFilters_.find(
        std::string(algorithmFilterKey));
    if (
        selectedProducts == appliedFilters_.end() ||
        selectedProducts->second.empty() ||
        selectedAlgorithms == appliedFilters_.end() ||
        selectedAlgorithms->second.empty()) {
        return false;
    }

    const auto allProductOptions = filterOptions_.find(
        std::string(productFilterKey));
    if (allProductOptions == filterOptions_.end()) {
        return false;
    }
    const bool allProductsSelected = std::all_of(
        allProductOptions->second.begin(), allProductOptions->second.end(),
        [&selectedProducts](const TransactionReportFilterOption& option) {
            return std::find(
                selectedProducts->second.begin(),
                selectedProducts->second.end(),
                option.value) != selectedProducts->second.end();
        });
    if (allProductsSelected) {
        return false;
    }

    const std::vector<TransactionReportFilterOption> availableAlgorithms =
        algorithmOptionsForProducts(selectedProducts->second, true);
    if (availableAlgorithms.empty()) {
        return false;
    }
    const bool allAlgorithmsSelected = std::all_of(
        availableAlgorithms.begin(), availableAlgorithms.end(),
        [&selectedAlgorithms](
            const TransactionReportFilterOption& option) {
            return std::find(
                selectedAlgorithms->second.begin(),
                selectedAlgorithms->second.end(),
                option.value) != selectedAlgorithms->second.end();
        });
    return !allAlgorithmsSelected;
}

/**
 * Zapisuje zaznaczone wartości aktualnie widocznej listy.
 */
void TransactionsPage::storeFilterSelection(std::size_t filterIndex) {
    if (filterIndex >= filterButtonCount ||
        (filterIndex != legacyButtonIndex &&
         !reportColumns[filterIndex].hasMultiselect) ||
        filterLists_[filterIndex] == nullptr) {
        return;
    }

    const LRESULT selectedCount = SendMessageW(
        filterLists_[filterIndex], LB_GETSELCOUNT, 0, 0);
    if (selectedCount == LB_ERR || selectedCount <= 0) {
        selectedFilterValues_[filterIndex].clear();
        return;
    }

    std::vector<int> selectedItems(
        static_cast<std::size_t>(selectedCount));
    const LRESULT receivedCount = SendMessageW(
        filterLists_[filterIndex], LB_GETSELITEMS,
        static_cast<WPARAM>(selectedItems.size()),
        reinterpret_cast<LPARAM>(selectedItems.data()));
    if (receivedCount == LB_ERR ||
        static_cast<std::size_t>(receivedCount) != selectedItems.size()) {
        status_ = "Nie udało się odczytać wybranych opcji filtra.";
        ErrorLogger::error(status_);
        return;
    }

    std::vector<std::string> selectedValues;
    selectedValues.reserve(selectedItems.size());
    for (const int itemIndex : selectedItems) {
        if (itemIndex < 0 ||
            static_cast<std::size_t>(itemIndex) >=
                filterOptionValues_[filterIndex].size()) {
            status_ = "Lista filtra zawiera nieprawidłowy indeks.";
            ErrorLogger::error(status_);
            return;
        }
        selectedValues.push_back(
            filterOptionValues_[filterIndex][
                static_cast<std::size_t>(itemIndex)]);
    }
    selectedFilterValues_[filterIndex] = std::move(selectedValues);
}

/**
 * Zwraca datę sygnału, a następnie zaznaczone kolumny formularza.
 */
std::vector<std::string> TransactionsPage::selectedColumnKeys() const {
    std::vector<std::string> columns;
    columns.emplace_back(signalDatetimeColumnKey);
    for (std::size_t index = 0; index < reportColumnCount; ++index) {
        if (filterSelected_[index]) {
            columns.emplace_back(reportColumns[index].key);
        }
    }
    return columns;
}

/**
 * Zwraca wybrane wartości filtrów aktywnych kolumn.
 */
std::map<std::string, std::vector<std::string>>
TransactionsPage::selectedFilterValues() const {
    std::map<std::string, std::vector<std::string>> filters;
    for (std::size_t index = 0; index < reportColumnCount; ++index) {
        if (filterSelected_[index] &&
            !selectedFilterValues_[index].empty()) {
            filters.emplace(
                reportColumns[index].key, selectedFilterValues_[index]);
        }
    }
    if (
        filterSelected_[legacyButtonIndex] &&
        !selectedFilterValues_[legacyButtonIndex].empty()) {
        filters.emplace(
            "signal_era", selectedFilterValues_[legacyButtonIndex]);
    }
    return filters;
}

/**
 * Pokazuje lub ukrywa kontrolki i ustawia ich aktywność.
 */
void TransactionsPage::updateControls() {
    const int visibility = visible_ ? SW_SHOW : SW_HIDE;
    for (HWND control : {
             fromDateLabel_, fromDatePicker_, toDateLabel_, toDatePicker_,
             fromTimeLabel_, fromTimeSelector_, fromTimeIncreaseButton_,
             fromTimeDecreaseButton_, toTimeLabel_, toTimeSelector_,
             toTimeIncreaseButton_, toTimeDecreaseButton_,
             generateButton_, latestTransactionsButton_,
             reportGeneratorButton_, variantLabel_, variantSelector_}) {
        if (control != nullptr) {
            ShowWindow(control, visibility);
        }
    }
    for (HWND control : {
             selectedCandleMinuteInput_,
             selectedCandleMinuteConfirmButton_}) {
        if (control != nullptr) {
            ShowWindow(
                control,
                visible_ && selectedCandleMinuteInputVisible_
                    ? SW_SHOW
                    : SW_HIDE);
        }
    }
    for (HWND button : filterButtons_) {
        if (button != nullptr) {
            ShowWindow(button, visibility);
        }
    }
    for (std::size_t index = 0; index < filterLists_.size(); ++index) {
        if (filterLists_[index] != nullptr) {
            const bool showList = visible_ && openFilterLists_[index];
            ShowWindow(filterLists_[index], showList ? SW_SHOW : SW_HIDE);
        }
    }

    const int paginationVisibility =
        visible_ && generated_ ? SW_SHOW : SW_HIDE;
    if (previousPageButton_ != nullptr) {
        ShowWindow(previousPageButton_, paginationVisibility);
        EnableWindow(previousPageButton_, currentPage_ > 0);
    }
    if (nextPageButton_ != nullptr) {
        ShowWindow(nextPageButton_, paginationVisibility);
        EnableWindow(nextPageButton_, hasNextPage_);
    }
}
