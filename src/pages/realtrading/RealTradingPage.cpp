#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>

#include "RealTradingPage.h"
#include "RealTradeFilterCodec.h"
#include "RealTradeFilterEditorDialog.h"
#include "RealTradingClient.h"
#include "TextConversion.h"
#include "CandleHistoryClient.h"
#include "ErrorLogger.h"
#include "../WindowScale.h"

#include <algorithm>
#include <array>
#include <map>

namespace {

constexpr int addButtonId = 4401;
constexpr int editButtonId = 4402;
constexpr int toggleButtonId = 4403;
constexpr int refreshButtonId = 4404;

/**
 * Pokazuje błąd użytkownikowi i zapisuje go w dzienniku aplikacji.
 */
void reportError(HWND owner, const std::string& error) {
    ErrorLogger::error("Rzeczywisty handel: " + error);
    MessageBoxW(
        owner, TextConversion::utf8ToWide(error).c_str(),
        L"Rzeczywisty handel", MB_ICONERROR);
}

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

} // namespace

bool RealTradingPage::create(HINSTANCE instance, HWND parent) {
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
    titleLabel_ = makeChild(
        L"STATIC", L"Rzeczywisty handel – filtry sygnałów", SS_LEFT, 0, 0);
    infoLabel_ = makeChild(
        L"STATIC",
        L"Aktywny filtr obejmuje wyłącznie NOWE sygnały pojawiające się po "
        L"jego włączeniu lub edycji. Żadne zlecenie nie zostanie wysłane "
        L"bez Twojej zgody w oknie potwierdzenia.",
        SS_LEFT, 0, 0);
    addButton_ = makeChild(
        L"BUTTON", L"Dodaj filtr", BS_PUSHBUTTON, 0, addButtonId);
    editButton_ = makeChild(
        L"BUTTON", L"Edytuj zaznaczony", BS_PUSHBUTTON, 0, editButtonId);
    toggleButton_ = makeChild(
        L"BUTTON", L"Włącz / wyłącz zaznaczony", BS_PUSHBUTTON, 0,
        toggleButtonId);
    refreshButton_ = makeChild(
        L"BUTTON", L"Odśwież", BS_PUSHBUTTON, 0, refreshButtonId);
    statusLabel_ = makeChild(L"STATIC", L"", SS_LEFT, 0, 0);
    filterList_ = makeChild(
        WC_LISTVIEWW, L"",
        LVS_REPORT | LVS_SINGLESEL | LVS_SHOWSELALWAYS, WS_EX_CLIENTEDGE, 0);
    if (titleLabel_ == nullptr || infoLabel_ == nullptr ||
        addButton_ == nullptr || editButton_ == nullptr ||
        toggleButton_ == nullptr || refreshButton_ == nullptr ||
        statusLabel_ == nullptr || filterList_ == nullptr) {
        return false;
    }

    // Front: nagłówki tabeli filtrów.
    const std::array<const wchar_t*, 6> headers{{
        L"ID", L"Nazwa filtra", L"Stan", L"Kryteria",
        L"Ważność propozycji [s]", L"Domyślna kwota [PLN]",
    }};
    for (int index = 0; index < static_cast<int>(headers.size()); ++index) {
        LVCOLUMNW column{};
        column.mask = LVCF_TEXT | LVCF_WIDTH | LVCF_SUBITEM;
        column.pszText = const_cast<wchar_t*>(
            headers[static_cast<std::size_t>(index)]);
        column.cx = 100;
        column.iSubItem = index;
        if (SendMessageW(
                filterList_, LVM_INSERTCOLUMNW, index,
                reinterpret_cast<LPARAM>(&column)) == -1) {
            return false;
        }
    }
    ListView_SetExtendedListViewStyle(
        filterList_,
        LVS_EX_FULLROWSELECT | LVS_EX_GRIDLINES | LVS_EX_DOUBLEBUFFER);
    positionControls();
    return true;
}

void RealTradingPage::open() {
    visible_ = true;
    for (HWND control : {titleLabel_, infoLabel_, addButton_, editButton_,
                         toggleButton_, refreshButton_, statusLabel_,
                         filterList_}) {
        ShowWindow(control, SW_SHOW);
    }
    positionControls();
    refreshFilters();
}

void RealTradingPage::close() {
    visible_ = false;
    for (HWND control : {titleLabel_, infoLabel_, addButton_, editButton_,
                         toggleButton_, refreshButton_, statusLabel_,
                         filterList_}) {
        if (control != nullptr) {
            ShowWindow(control, SW_HIDE);
        }
    }
}

bool RealTradingPage::isVisible() const {
    return visible_;
}

bool RealTradingPage::handleCommand(int controlId, int notificationCode) {
    if (!visible_ || notificationCode != BN_CLICKED) {
        return false;
    }
    switch (controlId) {
        case addButtonId:
            editFilter(nullptr);
            return true;
        case editButtonId: {
            const RealTradeFilter* filter = selectedFilter();
            if (filter == nullptr) {
                setStatus("Zaznacz filtr, który chcesz edytować.");
            } else {
                editFilter(filter);
            }
            return true;
        }
        case toggleButtonId:
            toggleSelectedFilter();
            return true;
        case refreshButtonId:
            refreshFilters();
            return true;
        default:
            return false;
    }
}

bool RealTradingPage::handleNotify(const NMHDR* notification) {
    if (!visible_ || notification == nullptr ||
        notification->hwndFrom != filterList_) {
        return false;
    }
    if (notification->code == NM_DBLCLK) {
        const RealTradeFilter* filter = selectedFilter();
        if (filter != nullptr) {
            editFilter(filter);
        }
    }
    return true;
}

void RealTradingPage::positionControls() {
    if (parent_ == nullptr || titleLabel_ == nullptr) {
        return;
    }
    RECT area{};
    GetClientRect(parent_, &area);
    const int margin = WindowScale::size(parent_, 12);
    const int titleHeight = WindowScale::size(parent_, 24);
    const int infoHeight = WindowScale::size(parent_, 38);
    const int buttonHeight = WindowScale::size(parent_, 30);
    const int statusHeight = WindowScale::size(parent_, 22);
    const int width = area.right - 2 * margin;
    int y = margin;
    SetWindowPos(titleLabel_, nullptr, margin, y, width, titleHeight,
                 SWP_NOZORDER | SWP_NOACTIVATE);
    y += titleHeight;
    SetWindowPos(infoLabel_, nullptr, margin, y, width, infoHeight,
                 SWP_NOZORDER | SWP_NOACTIVATE);
    y += infoHeight;
    int x = margin;
    const std::array<std::pair<HWND, int>, 4> buttons{{
        {addButton_, 120}, {editButton_, 160}, {toggleButton_, 200},
        {refreshButton_, 100},
    }};
    for (const auto& [button, baseWidth] : buttons) {
        const int buttonWidth = WindowScale::size(parent_, baseWidth);
        SetWindowPos(button, nullptr, x, y, buttonWidth, buttonHeight,
                     SWP_NOZORDER | SWP_NOACTIVATE);
        x += buttonWidth + margin;
    }
    y += buttonHeight + margin / 2;
    SetWindowPos(statusLabel_, nullptr, margin, y, width, statusHeight,
                 SWP_NOZORDER | SWP_NOACTIVATE);
    y += statusHeight;
    SetWindowPos(filterList_, nullptr, margin, y, width,
                 std::max<LONG>(0, area.bottom - y - margin),
                 SWP_NOZORDER | SWP_NOACTIVATE);

    // Szerokości kolumn zależą od skali ekranu; „Kryteria” zajmują resztę.
    const std::array<int, 6> baseWidths{{60, 220, 90, 0, 170, 170}};
    int fixedWidth = 0;
    for (int index = 0; index < 6; ++index) {
        fixedWidth += WindowScale::size(
            parent_, baseWidths[static_cast<std::size_t>(index)]);
    }
    for (int index = 0; index < 6; ++index) {
        const int columnWidth = index == 3
            ? std::max(WindowScale::size(parent_, 200), width - fixedWidth - 4)
            : WindowScale::size(
                  parent_, baseWidths[static_cast<std::size_t>(index)]);
        ListView_SetColumnWidth(filterList_, index, columnWidth);
    }
}

void RealTradingPage::refreshFilters() {
    std::vector<RealTradeFilter> loaded;
    std::string error;
    if (!RealTradingClient::fetchFilters(loaded, error)) {
        setStatus("Nie udało się pobrać filtrów: " + error);
        ErrorLogger::error("Rzeczywisty handel: " + error);
        return;
    }
    filters_ = std::move(loaded);
    SendMessageW(filterList_, LVM_DELETEALLITEMS, 0, 0);
    for (std::size_t index = 0; index < filters_.size(); ++index) {
        const RealTradeFilter& filter = filters_[index];
        const int row = static_cast<int>(index);
        setCell(filterList_, row, 0, std::to_wstring(filter.id));
        setCell(filterList_, row, 1, TextConversion::utf8ToWide(filter.name));
        setCell(filterList_, row, 2, filter.active ? L"AKTYWNY" : L"wyłączony");
        setCell(filterList_, row, 3, TextConversion::utf8ToWide(
                    RealTradeFilterCodec::describeCriteria(filter)));
        setCell(filterList_, row, 4,
                std::to_wstring(filter.maxSignalAgeSeconds));
        setCell(filterList_, row, 5,
                TextConversion::utf8ToWide(filter.defaultAmountPln));
    }
    setStatus(filters_.empty()
        ? "Brak filtrów – użyj „Dodaj filtr”."
        : "Wczytano filtry: " + std::to_string(filters_.size()) + ".");
}

const RealTradeFilter* RealTradingPage::selectedFilter() const {
    const int row = ListView_GetNextItem(filterList_, -1, LVNI_SELECTED);
    if (row < 0 || static_cast<std::size_t>(row) >= filters_.size()) {
        return nullptr;
    }
    return &filters_[static_cast<std::size_t>(row)];
}

void RealTradingPage::editFilter(const RealTradeFilter* existing) {
    // Kopia, bo odświeżenie tabeli unieważniłoby wskaźnik na element wektora.
    RealTradeFilter filter = existing != nullptr ? *existing : RealTradeFilter{};
    std::map<std::string, std::vector<TransactionReportFilterOption>> options;
    std::string error;
    if (!CandleHistoryClient::fetchTransactionReportOptions(options, error)) {
        reportError(parent_, "Nie udało się pobrać opcji filtrów: " + error);
        return;
    }
    if (!RealTradeFilterEditorDialog::run(instance_, parent_, options, filter)) {
        return;
    }
    if (!RealTradingClient::saveFilter(filter, error)) {
        // Komunikat API (np. zajęta nazwa) zostaje pokazany, a filtr niezapisany.
        reportError(parent_, "Nie zapisano filtra: " + error);
        return;
    }
    refreshFilters();
    setStatus(existing != nullptr
        ? "Zapisano zmiany filtra. Obejmuje on tylko nowe sygnały."
        : "Dodano filtr (domyślnie wyłączony). Włącz go, aby zaczął działać.");
}

void RealTradingPage::toggleSelectedFilter() {
    const RealTradeFilter* filter = selectedFilter();
    if (filter == nullptr) {
        setStatus("Zaznacz filtr, którego stan chcesz zmienić.");
        return;
    }
    const bool enable = !filter->active;
    const std::uint64_t filterId = filter->id;
    if (enable &&
        MessageBoxW(
            parent_,
            L"Włączony filtr będzie pokazywał propozycje rzeczywistych "
            L"transakcji dla NOWYCH sygnałów (starsze rekordy zostaną "
            L"pominięte). Zlecenie nie zostanie wysłane bez Twojej zgody.\n\n"
            L"Włączyć filtr?",
            L"Rzeczywisty handel", MB_YESNO | MB_ICONQUESTION) != IDYES) {
        return;
    }
    std::string error;
    if (!RealTradingClient::setFilterActive(filterId, enable, error)) {
        reportError(parent_, "Nie zmieniono stanu filtra: " + error);
        return;
    }
    refreshFilters();
    setStatus(enable ? "Filtr włączony." : "Filtr wyłączony.");
}

void RealTradingPage::setStatus(const std::string& text) {
    SetWindowTextW(statusLabel_, TextConversion::utf8ToWide(text).c_str());
}
