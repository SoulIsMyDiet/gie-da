#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "RealTradeFilterEditorDialog.h"
#include "TextConversion.h"
#include "../WindowScale.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <system_error>

namespace {

constexpr wchar_t dialogClassName[] = L"GieDaRealTradeFilterEditor";
constexpr int columnComboId = 4301;
constexpr int valueListId = 4302;
constexpr int saveButtonId = 4303;
constexpr int cancelButtonId = 4304;
constexpr int dialogWidth = 720;
constexpr int dialogHeight = 640;
constexpr int margin = 14;

struct ColumnLabel {
    const char* key;
    const wchar_t* label;
};

// Front: kolumny dostępne w edytorze, nazwy takie jak w widoku „Transakcje”.
constexpr std::array<ColumnLabel, 9> availableColumns{{
    {"product", L"Instrument"},
    {"algorithm_name", L"Algorytm"},
    {"signal_status", L"Status sygnału"},
    {"ai_name", L"Nazwa AI weryfikującego"},
    {"mode", L"Mode"},
    {"ai_decision_status", L"Status według AI"},
    {"ai_decision", L"Decyzja AI"},
    {"ai_pts", L"Punkty AI"},
    {"verification_prompt_version", L"Wersja promptu"},
}};

/**
 * Zwraca polską etykietę kolumny albo jej klucz, gdy etykiety nie znamy.
 */
std::wstring columnLabel(const std::string& key) {
    for (const ColumnLabel& column : availableColumns) {
        if (key == column.key) {
            return column.label;
        }
    }
    return TextConversion::utf8ToWide(key);
}

/**
 * Tworzy kontrolkę potomną z domyślną czcionką systemową.
 */
HWND createChild(
    HWND window, HINSTANCE instance, const wchar_t* className,
    const wchar_t* text, DWORD style, DWORD exStyle, int x, int y, int width,
    int height, int id = 0) {
    HWND control = CreateWindowExW(
        exStyle, className, text, WS_CHILD | WS_VISIBLE | style,
        WindowScale::size(window, x), WindowScale::size(window, y),
        WindowScale::size(window, width), WindowScale::size(window, height),
        window, reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)), instance,
        nullptr);
    if (control != nullptr) {
        SendMessageW(
            control, WM_SETFONT,
            reinterpret_cast<WPARAM>(GetStockObject(DEFAULT_GUI_FONT)), TRUE);
    }
    return control;
}

/**
 * Sprawdza kwotę w PLN (maks. 2 miejsca po przecinku, od 0,01 do 1 000 000).
 * @param text Tekst z pola, z przecinkiem lub kropką.
 * @param normalized Otrzymuje kwotę z kropką dziesiętną.
 * @return true, jeśli kwota jest poprawna.
 */
bool normalizeAmount(const std::string& text, std::string& normalized) {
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

} // namespace

RealTradeFilterEditorDialog::RealTradeFilterEditorDialog(
    HWND parent,
    const std::map<std::string, std::vector<TransactionReportFilterOption>>&
        options,
    RealTradeFilter& filter)
    : parent_(parent), options_(options), filter_(filter) {
    for (const ColumnLabel& column : availableColumns) {
        const auto found = options_.find(column.key);
        if (found != options_.end() && !found->second.empty()) {
            columnKeys_.push_back(column.key);
        }
    }
    workingCriteria_ = filter_.criteria;
}

bool RealTradeFilterEditorDialog::run(
    HINSTANCE instance, HWND parent,
    const std::map<std::string, std::vector<TransactionReportFilterOption>>&
        options,
    RealTradeFilter& filter) {
    WNDCLASSW windowClass{};
    windowClass.lpfnWndProc = windowProcedure;
    windowClass.hInstance = instance;
    windowClass.lpszClassName = dialogClassName;
    windowClass.hCursor = LoadCursor(nullptr, IDC_ARROW);
    windowClass.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_BTNFACE + 1);
    if (RegisterClassW(&windowClass) == 0 &&
        GetLastError() != ERROR_CLASS_ALREADY_EXISTS) {
        return false;
    }

    RealTradeFilterEditorDialog dialog(parent, options, filter);
    if (dialog.columnKeys_.empty()) {
        MessageBoxW(
            parent,
            L"Nie pobrano opcji filtrów z lokalnego API, więc nie można "
            L"zdefiniować kryteriów. Sprawdź, czy API działa.",
            L"Rzeczywisty handel", MB_ICONERROR);
        return false;
    }

    RECT parentBounds{};
    GetWindowRect(parent, &parentBounds);
    const int width = WindowScale::size(parent, dialogWidth);
    const int height = WindowScale::size(parent, dialogHeight);
    const int left = parentBounds.left + std::max<LONG>(
        0, (parentBounds.right - parentBounds.left - width) / 2);
    const int top = parentBounds.top + std::max<LONG>(
        0, (parentBounds.bottom - parentBounds.top - height) / 2);
    EnableWindow(parent, FALSE);
    const std::wstring title = filter.id == 0
        ? L"Nowy filtr rzeczywistych transakcji"
        : L"Edycja filtra rzeczywistych transakcji";
    HWND window = CreateWindowExW(
        WS_EX_DLGMODALFRAME, dialogClassName, title.c_str(),
        WS_POPUP | WS_CAPTION | WS_SYSMENU, left, top, width, height,
        parent, nullptr, instance, &dialog);
    if (window == nullptr) {
        EnableWindow(parent, TRUE);
        SetActiveWindow(parent);
        return false;
    }
    ShowWindow(window, SW_SHOW);
    UpdateWindow(window);

    MSG message{};
    while (!dialog.finished_) {
        const BOOL received = GetMessageW(&message, nullptr, 0, 0);
        if (received <= 0) {
            if (received == 0) {
                PostQuitMessage(static_cast<int>(message.wParam));
            }
            break;
        }
        if (!IsDialogMessageW(window, &message)) {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
    if (IsWindow(window)) {
        DestroyWindow(window);
    }
    EnableWindow(parent, TRUE);
    SetActiveWindow(parent);
    return dialog.confirmed_;
}

bool RealTradeFilterEditorDialog::createControls(
    HWND window, HINSTANCE instance) {
    window_ = window;
    createChild(window, instance, L"STATIC", L"Nazwa filtra:", SS_LEFT, 0,
        margin, 14, 200, 18);
    nameEdit_ = createChild(window, instance, L"EDIT",
        TextConversion::utf8ToWide(filter_.name).c_str(),
        WS_TABSTOP | ES_AUTOHSCROLL, WS_EX_CLIENTEDGE, margin, 34, 680, 24);

    createChild(window, instance, L"STATIC",
        L"Ważność propozycji (s, 30–3600):", SS_LEFT, 0, margin, 70, 300, 18);
    ageEdit_ = createChild(window, instance, L"EDIT",
        std::to_wstring(filter_.maxSignalAgeSeconds).c_str(),
        WS_TABSTOP | ES_NUMBER, WS_EX_CLIENTEDGE, margin, 90, 140, 24);
    createChild(window, instance, L"STATIC",
        L"Domyślna kwota (PLN):", SS_LEFT, 0, 350, 70, 300, 18);
    std::wstring amountText =
        TextConversion::utf8ToWide(filter_.defaultAmountPln);
    std::replace(amountText.begin(), amountText.end(), L'.', L',');
    amountEdit_ = createChild(window, instance, L"EDIT", amountText.c_str(),
        WS_TABSTOP | ES_AUTOHSCROLL, WS_EX_CLIENTEDGE, 350, 90, 140, 24);

    createChild(window, instance, L"STATIC",
        L"Kryterium (wartości z widoku „Transakcje”):", SS_LEFT, 0, margin,
        130, 400, 18);
    columnCombo_ = createChild(window, instance, L"COMBOBOX", L"",
        WS_TABSTOP | CBS_DROPDOWNLIST | WS_VSCROLL, 0, margin, 150, 330, 300,
        columnComboId);
    valueList_ = createChild(window, instance, L"LISTBOX", L"",
        WS_TABSTOP | WS_VSCROLL | LBS_MULTIPLESEL | LBS_NOTIFY |
            LBS_NOINTEGRALHEIGHT,
        WS_EX_CLIENTEDGE, margin, 182, 680, 190, valueListId);
    createChild(window, instance, L"STATIC",
        L"Zaznacz jedną lub więcej wartości. Sygnał musi pasować do każdej "
        L"wybranej kolumny (wartości w jednej kolumnie łączy „lub”).",
        SS_LEFT, 0, margin, 378, 680, 34);
    createChild(window, instance, L"STATIC", L"Wybrane kryteria:", SS_LEFT, 0,
        margin, 418, 300, 18);
    summaryLabel_ = createChild(window, instance, L"EDIT", L"",
        ES_MULTILINE | ES_READONLY | WS_VSCROLL, WS_EX_CLIENTEDGE, margin,
        438, 680, 100);
    createChild(window, instance, L"BUTTON", L"Zapisz",
        WS_TABSTOP | BS_DEFPUSHBUTTON, 0, 480, 556, 100, 30, saveButtonId);
    createChild(window, instance, L"BUTTON", L"Anuluj",
        WS_TABSTOP | BS_PUSHBUTTON, 0, 594, 556, 100, 30, cancelButtonId);
    if (nameEdit_ == nullptr || ageEdit_ == nullptr ||
        amountEdit_ == nullptr || columnCombo_ == nullptr ||
        valueList_ == nullptr || summaryLabel_ == nullptr) {
        return false;
    }
    SendMessageW(nameEdit_, EM_SETLIMITTEXT, 100, 0);
    for (const std::string& key : columnKeys_) {
        SendMessageW(
            columnCombo_, CB_ADDSTRING, 0,
            reinterpret_cast<LPARAM>(columnLabel(key).c_str()));
    }
    SendMessageW(columnCombo_, CB_SETCURSEL, 0, 0);
    showColumnOptions(0);
    refreshSummary();
    return true;
}

void RealTradeFilterEditorDialog::storeCurrentSelection() {
    if (shownColumn_ >= columnKeys_.size()) {
        return;
    }
    const std::string& key = columnKeys_[shownColumn_];
    const std::vector<TransactionReportFilterOption>& choices =
        options_.at(key);
    std::vector<std::string> selected;
    const int itemCount =
        static_cast<int>(SendMessageW(valueList_, LB_GETCOUNT, 0, 0));
    for (int index = 0; index < itemCount; ++index) {
        if (SendMessageW(valueList_, LB_GETSEL, index, 0) > 0 &&
            static_cast<std::size_t>(index) < choices.size()) {
            selected.push_back(choices[static_cast<std::size_t>(index)].value);
        }
    }
    if (selected.empty()) {
        workingCriteria_.erase(key);
    } else {
        workingCriteria_[key] = std::move(selected);
    }
}

void RealTradeFilterEditorDialog::showColumnOptions(std::size_t columnIndex) {
    shownColumn_ = columnIndex;
    SendMessageW(valueList_, LB_RESETCONTENT, 0, 0);
    const std::string& key = columnKeys_[columnIndex];
    const auto saved = workingCriteria_.find(key);
    const std::vector<TransactionReportFilterOption>& choices =
        options_.at(key);
    for (std::size_t index = 0; index < choices.size(); ++index) {
        const std::wstring label =
            TextConversion::utf8ToWide(choices[index].label);
        SendMessageW(
            valueList_, LB_ADDSTRING, 0,
            reinterpret_cast<LPARAM>(label.c_str()));
        if (saved != workingCriteria_.end() &&
            std::find(saved->second.begin(), saved->second.end(),
                      choices[index].value) != saved->second.end()) {
            SendMessageW(
                valueList_, LB_SETSEL, TRUE, static_cast<LPARAM>(index));
        }
    }
}

void RealTradeFilterEditorDialog::refreshSummary() {
    std::wstring summary;
    for (const auto& [key, values] : workingCriteria_) {
        const auto found = options_.find(key);
        summary += columnLabel(key) + L": ";
        for (std::size_t index = 0; index < values.size(); ++index) {
            std::string label = values[index];
            if (found != options_.end()) {
                for (const TransactionReportFilterOption& option :
                     found->second) {
                    if (option.value == values[index]) {
                        label = option.label;
                        break;
                    }
                }
            }
            summary += (index > 0 ? L", " : L"") +
                TextConversion::utf8ToWide(label);
        }
        summary += L"\r\n";
    }
    if (summary.empty()) {
        summary = L"(brak – wybierz co najmniej jedno kryterium)";
    }
    SetWindowTextW(summaryLabel_, summary.c_str());
}

bool RealTradeFilterEditorDialog::applyForm() {
    storeCurrentSelection();
    const std::string name = TextConversion::readControlText(nameEdit_);
    if (name.empty()) {
        MessageBoxW(window_, L"Podaj nazwę filtra.", L"Rzeczywisty handel",
                    MB_ICONWARNING);
        return false;
    }
    int ageSeconds = 0;
    const std::string ageText = TextConversion::readControlText(ageEdit_);
    const auto ageResult = std::from_chars(
        ageText.data(), ageText.data() + ageText.size(), ageSeconds);
    if (ageResult.ec != std::errc{} || ageSeconds < 30 || ageSeconds > 3600) {
        MessageBoxW(
            window_, L"Ważność propozycji musi być liczbą od 30 do 3600 s.",
            L"Rzeczywisty handel", MB_ICONWARNING);
        return false;
    }
    std::string amount;
    if (!normalizeAmount(TextConversion::readControlText(amountEdit_), amount)) {
        MessageBoxW(
            window_,
            L"Kwota musi być dodatnia, maksymalnie z dwoma miejscami po "
            L"przecinku i nie większa niż 1 000 000 PLN.",
            L"Rzeczywisty handel", MB_ICONWARNING);
        return false;
    }
    if (workingCriteria_.empty()) {
        MessageBoxW(
            window_,
            L"Filtr bez kryteriów dopasowałby każdy sygnał. Wybierz co "
            L"najmniej jedno kryterium.",
            L"Rzeczywisty handel", MB_ICONWARNING);
        return false;
    }
    filter_.name = name;
    filter_.maxSignalAgeSeconds = ageSeconds;
    filter_.defaultAmountPln = amount;
    filter_.criteria = workingCriteria_;
    return true;
}

LRESULT CALLBACK RealTradeFilterEditorDialog::windowProcedure(
    HWND window, UINT message, WPARAM wParam, LPARAM lParam) {
    auto* dialog = reinterpret_cast<RealTradeFilterEditorDialog*>(
        GetWindowLongPtrW(window, GWLP_USERDATA));
    if (message == WM_NCCREATE) {
        dialog = static_cast<RealTradeFilterEditorDialog*>(
            reinterpret_cast<const CREATESTRUCTW*>(lParam)->lpCreateParams);
        SetWindowLongPtrW(
            window, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(dialog));
    }
    if (dialog == nullptr) {
        return DefWindowProcW(window, message, wParam, lParam);
    }
    switch (message) {
        case WM_CREATE:
            return dialog->createControls(
                       window,
                       reinterpret_cast<const CREATESTRUCTW*>(lParam)
                           ->hInstance)
                ? 0 : -1;
        case WM_COMMAND: {
            const int id = LOWORD(wParam);
            const int code = HIWORD(wParam);
            if (id == columnComboId && code == CBN_SELCHANGE) {
                dialog->storeCurrentSelection();
                const LRESULT selected =
                    SendMessageW(dialog->columnCombo_, CB_GETCURSEL, 0, 0);
                if (selected >= 0) {
                    dialog->showColumnOptions(
                        static_cast<std::size_t>(selected));
                }
                dialog->refreshSummary();
                return 0;
            }
            if (id == valueListId && code == LBN_SELCHANGE) {
                dialog->storeCurrentSelection();
                dialog->refreshSummary();
                return 0;
            }
            if (id == saveButtonId && code == BN_CLICKED) {
                if (dialog->applyForm()) {
                    dialog->confirmed_ = true;
                    dialog->finished_ = true;
                }
                return 0;
            }
            if ((id == cancelButtonId && code == BN_CLICKED) ||
                id == IDCANCEL) {
                dialog->finished_ = true;
                return 0;
            }
            break;
        }
        case WM_CLOSE:
            dialog->finished_ = true;
            return 0;
        default:
            break;
    }
    return DefWindowProcW(window, message, wParam, lParam);
}
