#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>

#include "ComparisonPage.h"
#include "RealTradingClient.h"
#include "TextConversion.h"
#include "ErrorLogger.h"
#include "../WindowScale.h"

#include <algorithm>
#include <array>

namespace {

constexpr int filterButtonId = 4601;
constexpr int resetButtonId = 4602;

// Front: nagłówki kolumn w kolejności wyświetlania, razem z indeksem
// kolumny w odpowiedzi API (pomijamy tylko pole „częściowe”, które jest
// dopisywane do statusu).
struct ColumnDefinition {
    const wchar_t* title;
    std::size_t apiIndex;
    int width;
};

constexpr std::array<ColumnDefinition, 32> columns{{
    {L"ID transakcji", 0, 90}, {L"ID sygnału", 1, 80},
    {L"Data i godzina", 2, 150}, {L"Algorytm", 3, 160},
    {L"Instrument", 4, 90}, {L"Kierunek", 5, 75}, {L"Status", 6, 130},
    {L"Cena wejścia – symulacja", 8, 130},
    {L"Cena wejścia – planowana", 9, 130},
    {L"Cena wejścia – wykonanie", 10, 130},
    {L"Poślizg (cena)", 11, 100}, {L"Poślizg [%]", 12, 90},
    {L"Poślizg [pipsy]", 13, 100}, {L"Kierunek poślizgu", 14, 110},
    {L"TP – symulacja", 15, 100}, {L"SL – symulacja", 16, 100},
    {L"TP – rzeczywiste", 17, 100}, {L"SL – rzeczywiste", 18, 100},
    {L"Wielkość pozycji [PLN]", 19, 120}, {L"Ilość zlecona", 20, 90},
    {L"Ilość wykonana", 21, 90}, {L"Wartość pozycji – symulacja [PLN]", 22, 150},
    {L"Wartość pozycji – rzeczywista [PLN]", 23, 150},
    {L"Wynik – symulacja [PLN]", 24, 130},
    {L"Wynik – rzeczywisty brutto [PLN]", 25, 150},
    {L"Prowizje i koszty [PLN]", 26, 130},
    {L"Wynik – rzeczywisty netto [PLN]", 27, 150},
    {L"Różnica netto − symulacja [PLN]", 28, 160},
    {L"Status zlecenia IBKR", 29, 120},
    {L"Limit wejścia wysłany do IBKR", 30, 150},
    {L"Margines limitu (cena)", 31, 120},
    {L"Margines limitu [%]", 32, 110},
}};

/**
 * Ustawia tekst jednej komórki tabeli (Unicode).
 */
void setCell(HWND list, int row, int column, const std::wstring& text) {
    LVITEMW item{};
    item.mask = LVIF_TEXT;
    item.iItem = row;
    item.iSubItem = column;
    item.pszText = const_cast<wchar_t*>(text.c_str());
    SendMessageW(
        list, column == 0 ? LVM_INSERTITEMW : LVM_SETITEMW, 0,
        reinterpret_cast<LPARAM>(&item));
}

/**
 * Zamienia pole z API na tekst: brak danych to „-”, nigdy zero.
 */
std::wstring displayValue(const std::string& value) {
    return value.empty() ? L"-" : TextConversion::utf8ToWide(value);
}

/**
 * Tekst do podsumowania: brak danych to „-”, liczby po przecinku
 * zostają bez zmian.
 */
std::string summaryValue(const std::string& value) {
    return value.empty() ? "-" : value;
}

/**
 * Dodaje do combo listę opcji i zaznacza wskazaną.
 */
void fillCombo(
    HWND combo, const std::vector<const wchar_t*>& options, int selected) {
    for (const wchar_t* option : options) {
        SendMessageW(combo, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(option));
    }
    SendMessageW(combo, CB_SETCURSEL, selected, 0);
}

} // namespace

bool ComparisonPage::create(HINSTANCE instance, HWND parent) {
    instance_ = instance;
    parent_ = parent;
    INITCOMMONCONTROLSEX commonControls{};
    commonControls.dwSize = sizeof(commonControls);
    commonControls.dwICC = ICC_LISTVIEW_CLASSES;
    if (!InitCommonControlsEx(&commonControls)) {
        return false;
    }
    const auto makeChild = [&](const wchar_t* className, const wchar_t* text,
                               DWORD style, DWORD exStyle, int id) {
        return CreateWindowExW(
            exStyle, className, text, WS_CHILD | style, 0, 0, 0, 0, parent_,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)), instance_,
            nullptr);
    };
    // Front: etykieta + kontrolka filtra dodawane w kolejności wyświetlania.
    bool ok = true;
    const auto addEdit = [&](const wchar_t* label, HWND& target) {
        HWND labelControl = makeChild(L"STATIC", label, SS_LEFT, 0, 0);
        target = makeChild(
            L"EDIT", L"", WS_BORDER | ES_AUTOHSCROLL, 0, 0);
        ok = ok && labelControl != nullptr && target != nullptr;
        filterControls_.emplace_back(labelControl, target);
    };
    const auto addCombo = [&](const wchar_t* label, HWND& target,
                              const std::vector<const wchar_t*>& options,
                              int selected) {
        HWND labelControl = makeChild(L"STATIC", label, SS_LEFT, 0, 0);
        target = makeChild(
            L"COMBOBOX", L"", CBS_DROPDOWNLIST | WS_VSCROLL, 0, 0);
        ok = ok && labelControl != nullptr && target != nullptr;
        if (target != nullptr) {
            fillCombo(target, options, selected);
        }
        filterControls_.emplace_back(labelControl, target);
    };
    titleLabel_ = makeChild(
        L"STATIC", L"Porównanie LIVE / Symulacja", SS_LEFT, 0, 0);
    summaryLabel_ = makeChild(L"STATIC", L"", SS_LEFT, 0, 0);
    addEdit(L"Data od (RRRR-MM-DD)", dateFromEdit_);
    addEdit(L"Data do (RRRR-MM-DD)", dateToEdit_);
    addEdit(L"Algorytm (dokładna nazwa)", algorithmEdit_);
    addEdit(L"Instrument", productEdit_);
    addCombo(L"Kierunek", directionCombo_, {L"Wszystkie", L"LONG", L"SHORT"}, 0);
    addCombo(L"Środowisko", environmentCombo_,
             {L"LIVE", L"PAPER", L"Wszystkie"}, 0);
    addCombo(L"Status transakcji", statusCombo_,
             {L"Wszystkie", L"zamknięta", L"otwarta", L"niewykonana"}, 0);
    addCombo(L"Wynik rzeczywisty", resultCombo_,
             {L"Wszystkie", L"zysk", L"strata", L"zero"}, 0);
    addCombo(L"Kierunek poślizgu", slippageCombo_,
             {L"Wszystkie", L"niekorzystny", L"korzystny", L"zerowy"}, 0);
    filterButton_ = makeChild(
        L"BUTTON", L"Filtruj / odśwież", BS_PUSHBUTTON, 0, filterButtonId);
    resetButton_ = makeChild(
        L"BUTTON", L"Wyczyść filtry", BS_PUSHBUTTON, 0, resetButtonId);
    statusLabel_ = makeChild(L"STATIC", L"", SS_LEFT, 0, 0);
    list_ = makeChild(
        WC_LISTVIEWW, L"",
        LVS_REPORT | LVS_SINGLESEL | LVS_SHOWSELALWAYS, WS_EX_CLIENTEDGE, 0);
    if (!ok || titleLabel_ == nullptr || summaryLabel_ == nullptr ||
        filterButton_ == nullptr || resetButton_ == nullptr ||
        statusLabel_ == nullptr || list_ == nullptr) {
        return false;
    }
    for (std::size_t index = 0; index < columns.size(); ++index) {
        LVCOLUMNW column{};
        column.mask = LVCF_TEXT | LVCF_WIDTH | LVCF_SUBITEM;
        column.pszText = const_cast<wchar_t*>(columns[index].title);
        column.cx = WindowScale::size(parent_, columns[index].width);
        column.iSubItem = static_cast<int>(index);
        if (SendMessageW(
                list_, LVM_INSERTCOLUMNW, static_cast<WPARAM>(index),
                reinterpret_cast<LPARAM>(&column)) == -1) {
            return false;
        }
    }
    ListView_SetExtendedListViewStyle(
        list_, LVS_EX_FULLROWSELECT | LVS_EX_GRIDLINES | LVS_EX_DOUBLEBUFFER);
    positionControls();
    return true;
}

void ComparisonPage::open() {
    visible_ = true;
    for (HWND control : {titleLabel_, summaryLabel_, filterButton_,
                         resetButton_, statusLabel_, list_}) {
        ShowWindow(control, SW_SHOW);
    }
    for (const auto& [label, control] : filterControls_) {
        ShowWindow(label, SW_SHOW);
        ShowWindow(control, SW_SHOW);
    }
    positionControls();
    refresh();
}

void ComparisonPage::close() {
    visible_ = false;
    for (HWND control : {titleLabel_, summaryLabel_, filterButton_,
                         resetButton_, statusLabel_, list_}) {
        if (control != nullptr) {
            ShowWindow(control, SW_HIDE);
        }
    }
    for (const auto& [label, control] : filterControls_) {
        ShowWindow(label, SW_HIDE);
        ShowWindow(control, SW_HIDE);
    }
}

bool ComparisonPage::isVisible() const {
    return visible_;
}

bool ComparisonPage::handleCommand(int controlId, int notificationCode) {
    if (!visible_ || notificationCode != BN_CLICKED) {
        return false;
    }
    if (controlId == filterButtonId) {
        refresh();
        return true;
    }
    if (controlId == resetButtonId) {
        resetFilters();
        refresh();
        return true;
    }
    return false;
}

void ComparisonPage::positionControls() {
    if (parent_ == nullptr || titleLabel_ == nullptr) {
        return;
    }
    RECT area{};
    GetClientRect(parent_, &area);
    const int margin = WindowScale::size(parent_, 12);
    const int titleHeight = WindowScale::size(parent_, 24);
    const int summaryHeight = WindowScale::size(parent_, 76);
    const int labelHeight = WindowScale::size(parent_, 18);
    const int controlHeight = WindowScale::size(parent_, 24);
    const int cellWidth = WindowScale::size(parent_, 170);
    const int buttonHeight = WindowScale::size(parent_, 30);
    const int statusHeight = WindowScale::size(parent_, 22);
    const int width = area.right - 2 * margin;
    int y = margin;
    SetWindowPos(titleLabel_, nullptr, margin, y, width, titleHeight,
                 SWP_NOZORDER | SWP_NOACTIVATE);
    y += titleHeight;
    SetWindowPos(summaryLabel_, nullptr, margin, y, width, summaryHeight,
                 SWP_NOZORDER | SWP_NOACTIVATE);
    y += summaryHeight;

    // Filtry układają się w wiersze; po wypełnieniu szerokości zawijają się.
    int x = margin;
    const int rowHeight = labelHeight + controlHeight + margin / 2;
    const int perRow = std::max(1, width / (cellWidth + margin / 2));
    int inRow = 0;
    for (const auto& [label, control] : filterControls_) {
        if (inRow == perRow) {
            inRow = 0;
            x = margin;
            y += rowHeight;
        }
        SetWindowPos(label, nullptr, x, y, cellWidth, labelHeight,
                     SWP_NOZORDER | SWP_NOACTIVATE);
        // Rozwijana lista potrzebuje wysokości na swoje pozycje.
        SetWindowPos(control, nullptr, x, y + labelHeight, cellWidth,
                     controlHeight * 8, SWP_NOZORDER | SWP_NOACTIVATE);
        x += cellWidth + margin / 2;
        ++inRow;
    }
    y += rowHeight;
    SetWindowPos(filterButton_, nullptr, margin, y,
                 WindowScale::size(parent_, 160), buttonHeight,
                 SWP_NOZORDER | SWP_NOACTIVATE);
    SetWindowPos(resetButton_, nullptr,
                 margin + WindowScale::size(parent_, 160) + margin, y,
                 WindowScale::size(parent_, 140), buttonHeight,
                 SWP_NOZORDER | SWP_NOACTIVATE);
    y += buttonHeight + margin / 2;
    SetWindowPos(statusLabel_, nullptr, margin, y, width, statusHeight,
                 SWP_NOZORDER | SWP_NOACTIVATE);
    y += statusHeight;
    SetWindowPos(list_, nullptr, margin, y, width,
                 std::max<LONG>(0, area.bottom - y - margin),
                 SWP_NOZORDER | SWP_NOACTIVATE);
}

ComparisonFilters ComparisonPage::readFilters() const {
    const auto comboValue = [](HWND combo,
                               const std::vector<std::string>& values) {
        const LRESULT index = SendMessageW(combo, CB_GETCURSEL, 0, 0);
        return index >= 0 &&
                static_cast<std::size_t>(index) < values.size()
            ? values[static_cast<std::size_t>(index)] : std::string();
    };
    ComparisonFilters filters;
    filters.dateFrom = TextConversion::readControlText(dateFromEdit_);
    filters.dateTo = TextConversion::readControlText(dateToEdit_);
    filters.algorithm = TextConversion::readControlText(algorithmEdit_);
    filters.product = TextConversion::readControlText(productEdit_);
    filters.direction = comboValue(directionCombo_, {"", "LONG", "SHORT"});
    filters.environment = comboValue(environmentCombo_, {"live", "paper", ""});
    filters.status = comboValue(
        statusCombo_, {"", "zamknięta", "otwarta", "niewykonana"});
    filters.result = comboValue(resultCombo_, {"", "zysk", "strata", "zero"});
    filters.slippageKind = comboValue(
        slippageCombo_, {"", "niekorzystny", "korzystny", "zerowy"});
    return filters;
}

void ComparisonPage::resetFilters() {
    for (HWND edit : {dateFromEdit_, dateToEdit_, algorithmEdit_,
                      productEdit_}) {
        SetWindowTextW(edit, L"");
    }
    SendMessageW(directionCombo_, CB_SETCURSEL, 0, 0);
    SendMessageW(environmentCombo_, CB_SETCURSEL, 0, 0);
    SendMessageW(statusCombo_, CB_SETCURSEL, 0, 0);
    SendMessageW(resultCombo_, CB_SETCURSEL, 0, 0);
    SendMessageW(slippageCombo_, CB_SETCURSEL, 0, 0);
}

void ComparisonPage::refresh() {
    ComparisonTable table;
    std::string error;
    if (!RealTradingClient::fetchComparison(readFilters(), table, error)) {
        // Filtr z błędną datą lub niedostępne API: pokazujemy komunikat,
        // a poprzednie dane zostają na ekranie.
        setStatus("Nie udało się pobrać zestawienia: " + error);
        ErrorLogger::error("Porównanie LIVE / Symulacja: " + error);
        return;
    }
    showSummary(table);
    showRows(table);
    const std::string total = table.summary.fields[0];
    const std::size_t shown = table.rows.size();
    setStatus(
        "Pokazano " + std::to_string(shown) + " z " + total +
        " rekordów spełniających filtry" +
        (std::to_string(shown) != total
             ? " (tabela zawiera najnowsze; podsumowanie obejmuje wszystkie)."
             : "."));
}

void ComparisonPage::showSummary(const ComparisonTable& table) {
    const auto& f = table.summary.fields;
    const std::string text =
        "Transakcje LIVE: " + summaryValue(f[0]) +
        "   |   z odpowiednikiem symulowanym: " + summaryValue(f[1]) +
        "   |   niedopasowane: " + summaryValue(f[2]) +
        "   |   otwarte: " + summaryValue(f[3]) +
        "   |   zamknięte: " + summaryValue(f[4]) + "\r\n" +
        "Suma wyników symulowanych [PLN]: " + summaryValue(f[5]) +
        "   |   suma wyników rzeczywistych [PLN]: " + summaryValue(f[6]) +
        "   |   średni wynik symulowany: " + summaryValue(f[7]) +
        "   |   średni wynik rzeczywisty: " + summaryValue(f[8]) +
        "   |   suma różnic (rzecz. − sym.): " + summaryValue(f[15]) + "\r\n" +
        "Suma prowizji i kosztów [PLN]: " + summaryValue(f[9]) +
        "   |   średni poślizg [%]: " + summaryValue(f[10]) +
        "   |   koszt poślizgu [PLN]: " + summaryValue(f[11]) +
        "   |   poślizgi korzystne: " + summaryValue(f[12]) +
        "   |   niekorzystne: " + summaryValue(f[13]) +
        "   |   zerowe: " + summaryValue(f[14]);
    SetWindowTextW(summaryLabel_, TextConversion::utf8ToWide(text).c_str());
}

void ComparisonPage::showRows(const ComparisonTable& table) {
    SendMessageW(list_, WM_SETREDRAW, FALSE, 0);
    SendMessageW(list_, LVM_DELETEALLITEMS, 0, 0);
    for (std::size_t rowIndex = 0; rowIndex < table.rows.size(); ++rowIndex) {
        const ComparisonRow& row = table.rows[rowIndex];
        for (std::size_t column = 0; column < columns.size(); ++column) {
            std::string value = row.cells[columns[column].apiIndex];
            // Status zlecenia wykonanego częściowo oznaczamy w kolumnie statusu.
            if (columns[column].apiIndex == 6 && !value.empty() &&
                row.cells[7] == "1") {
                value += " (częściowe)";
            }
            setCell(list_, static_cast<int>(rowIndex),
                    static_cast<int>(column), displayValue(value));
        }
    }
    SendMessageW(list_, WM_SETREDRAW, TRUE, 0);
    InvalidateRect(list_, nullptr, TRUE);
}

void ComparisonPage::setStatus(const std::string& text) {
    SetWindowTextW(statusLabel_, TextConversion::utf8ToWide(text).c_str());
}
