#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "RealTradeFilterEditorDialog.h"
#include "TextConversion.h"
#include "AmountParser.h"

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
constexpr int addButtonId = 4305;
constexpr int editGroupButtonId = 4306;
constexpr int removeGroupButtonId = 4307;
constexpr int previewListId = 4308;
// Rozmiar obszaru roboczego okna (bez ramki i paska tytułu) w pikselach 96 DPI.
constexpr int clientWidth = 720;
constexpr int clientHeight = 640;
constexpr int margin = 14;
constexpr int contentWidth = clientWidth - 2 * margin;

struct ColumnLabel {
    const char* key;
    const wchar_t* label;
};

// Front: kryteria dostępne w edytorze, nazwy takie jak w widoku „Transakcje”.
constexpr std::array<ColumnLabel, 6> availableColumns{{
    {"product", L"Instrument"},
    {"algorithm_name", L"Algorytm"},
    {"ai_name", L"Nazwa AI weryfikującego"},
    {"mode", L"Mode"},
    {"ai_decision", L"Decyzja AI"},
    {"ai_pts", L"Punkty AI"},
}};

// Kryteria ukryte w edytorze. Stare zapisane filtry mogą ich nadal używać,
// więc są wyświetlane w podglądzie i można je usunąć, ale nie dodać na nowo.
constexpr std::array<ColumnLabel, 3> hiddenColumns{{
    {"signal_status", L"Status sygnału"},
    {"ai_decision_status", L"Status według AI"},
    {"verification_prompt_version", L"Wersja promptu"},
}};

/**
 * Zwraca polską etykietę kolumny albo jej klucz, gdy etykiety nie znamy.
 * Uwzględnia także kryteria ukryte (ze starych filtrów).
 */
std::wstring columnLabel(const std::string& key) {
    for (const ColumnLabel& column : availableColumns) {
        if (key == column.key) {
            return column.label;
        }
    }
    for (const ColumnLabel& column : hiddenColumns) {
        if (key == column.key) {
            return column.label;
        }
    }
    return TextConversion::utf8ToWide(key);
}

/**
 * Fabryka kontrolek potomnych; skaluje współrzędne według DPI ekranu.
 * Skala nie zależy od rozmiaru okna, więc przyciski zawsze mieszczą się
 * w obszarze roboczym (Front).
 */
struct ChildFactory {
    HWND window;
    HINSTANCE instance;
    int dpi;
    HFONT font;

    int scaled(int value) const { return MulDiv(value, dpi, 96); }

    HWND create(
        const wchar_t* className, const wchar_t* text, DWORD style,
        DWORD exStyle, int x, int y, int width, int height,
        int id = 0) const {
        HWND control = CreateWindowExW(
            exStyle, className, text, WS_CHILD | WS_VISIBLE | style,
            scaled(x), scaled(y), scaled(width), scaled(height), window,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)), instance,
            nullptr);
        if (control != nullptr) {
            SendMessageW(control, WM_SETFONT,
                         reinterpret_cast<WPARAM>(font), TRUE);
        }
        return control;
    }
};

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
    criteria_.load(filter_.criteria);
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

    HDC screen = GetDC(nullptr);
    dialog.dpi_ = screen != nullptr ? GetDeviceCaps(screen, LOGPIXELSY) : 96;
    if (screen != nullptr) {
        ReleaseDC(nullptr, screen);
    }
    if (dialog.dpi_ <= 0) {
        dialog.dpi_ = 96;
    }

    // Rozmiar okna liczymy z rozmiaru obszaru roboczego, aby ramka i pasek
    // tytułu nie zasłaniały dolnych przycisków (w tym „Zapisz”).
    constexpr DWORD windowStyle = WS_POPUP | WS_CAPTION | WS_SYSMENU;
    RECT frame{0, 0, MulDiv(clientWidth, dialog.dpi_, 96),
               MulDiv(clientHeight, dialog.dpi_, 96)};
    AdjustWindowRectEx(&frame, windowStyle, FALSE, WS_EX_DLGMODALFRAME);
    const int width = frame.right - frame.left;
    const int height = frame.bottom - frame.top;

    RECT parentBounds{};
    GetWindowRect(parent, &parentBounds);
    const int left = parentBounds.left + std::max<LONG>(
        0, (parentBounds.right - parentBounds.left - width) / 2);
    const int top = parentBounds.top + std::max<LONG>(
        0, (parentBounds.bottom - parentBounds.top - height) / 2);
    EnableWindow(parent, FALSE);
    const std::wstring title = filter.id == 0
        ? L"Nowy filtr rzeczywistych transakcji"
        : L"Edycja filtra rzeczywistych transakcji";
    HWND window = CreateWindowExW(
        WS_EX_DLGMODALFRAME, dialogClassName, title.c_str(), windowStyle,
        left, top, width, height, parent, nullptr, instance, &dialog);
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
    if (dialog.font_ != nullptr) {
        DeleteObject(dialog.font_);
    }
    EnableWindow(parent, TRUE);
    SetActiveWindow(parent);
    return dialog.confirmed_;
}

bool RealTradeFilterEditorDialog::createControls(
    HWND window, HINSTANCE instance) {
    window_ = window;
    font_ = CreateFontW(
        -MulDiv(9, dpi_, 72), 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
        CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_DONTCARE, L"Segoe UI");
    const ChildFactory factory{
        window, instance, dpi_,
        font_ != nullptr
            ? font_
            : static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT))};

    factory.create(L"STATIC", L"Nazwa filtra:", SS_LEFT, 0, margin, 14, 200,
                   18);
    nameEdit_ = factory.create(L"EDIT",
        TextConversion::utf8ToWide(filter_.name).c_str(),
        WS_TABSTOP | ES_AUTOHSCROLL, WS_EX_CLIENTEDGE, margin, 34,
        contentWidth, 24);

    factory.create(L"STATIC", L"Ważność propozycji (s, 30–3600):", SS_LEFT, 0,
                   margin, 70, 300, 18);
    ageEdit_ = factory.create(L"EDIT",
        std::to_wstring(filter_.maxSignalAgeSeconds).c_str(),
        WS_TABSTOP | ES_NUMBER, WS_EX_CLIENTEDGE, margin, 90, 140, 24);
    factory.create(L"STATIC", L"Domyślna kwota (PLN):", SS_LEFT, 0, 350, 70,
                   300, 18);
    std::wstring amountText =
        TextConversion::utf8ToWide(filter_.defaultAmountPln);
    std::replace(amountText.begin(), amountText.end(), L'.', L',');
    amountEdit_ = factory.create(L"EDIT", amountText.c_str(),
        WS_TABSTOP | ES_AUTOHSCROLL, WS_EX_CLIENTEDGE, 350, 90, 140, 24);

    factory.create(L"STATIC",
        L"1. Wybierz kryterium, 2. zaznacz wartości, 3. kliknij „Dodaj”:",
        SS_LEFT, 0, margin, 130, contentWidth, 18);
    columnCombo_ = factory.create(L"COMBOBOX", L"",
        WS_TABSTOP | CBS_DROPDOWNLIST | WS_VSCROLL, 0, margin, 150, 330, 300,
        columnComboId);
    valueList_ = factory.create(L"LISTBOX", L"",
        WS_TABSTOP | WS_VSCROLL | LBS_MULTIPLESEL | LBS_NOTIFY |
            LBS_NOINTEGRALHEIGHT,
        WS_EX_CLIENTEDGE, margin, 182, contentWidth, 140, valueListId);
    factory.create(L"STATIC",
        L"Wartości w jednym kryterium łączy „LUB”, kolejne kryteria łączy "
        L"zawsze „I”.",
        SS_LEFT, 0, margin, 332, 540, 34);
    addButton_ = factory.create(L"BUTTON", L"Dodaj",
        WS_TABSTOP | BS_PUSHBUTTON, 0, clientWidth - margin - 140, 328, 140,
        30, addButtonId);

    factory.create(L"STATIC", L"Podgląd filtra:", SS_LEFT, 0, margin, 372,
                   300, 18);
    previewList_ = factory.create(L"LISTBOX", L"",
        WS_TABSTOP | WS_VSCROLL | LBS_NOTIFY | LBS_NOINTEGRALHEIGHT,
        WS_EX_CLIENTEDGE, margin, 392, contentWidth, 130, previewListId);
    factory.create(L"BUTTON", L"Edytuj zaznaczoną grupę",
        WS_TABSTOP | BS_PUSHBUTTON, 0, margin, 530, 200, 28,
        editGroupButtonId);
    factory.create(L"BUTTON", L"Usuń zaznaczoną grupę",
        WS_TABSTOP | BS_PUSHBUTTON, 0, margin + 210, 530, 200, 28,
        removeGroupButtonId);

    factory.create(L"BUTTON", L"Zapisz", WS_TABSTOP | BS_DEFPUSHBUTTON, 0,
                   clientWidth - margin - 220, 596, 100, 30, saveButtonId);
    factory.create(L"BUTTON", L"Anuluj", WS_TABSTOP | BS_PUSHBUTTON, 0,
                   clientWidth - margin - 110, 596, 110, 30, cancelButtonId);
    if (nameEdit_ == nullptr || ageEdit_ == nullptr ||
        amountEdit_ == nullptr || columnCombo_ == nullptr ||
        valueList_ == nullptr || previewList_ == nullptr ||
        addButton_ == nullptr) {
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
    refreshPreview();
    return true;
}

std::string RealTradeFilterEditorDialog::valueLabel(
    const std::string& column, const std::string& value) const {
    const auto found = options_.find(column);
    if (found != options_.end()) {
        for (const TransactionReportFilterOption& option : found->second) {
            if (option.value == value) {
                return option.label;
            }
        }
    }
    return value;
}

std::vector<std::string> RealTradeFilterEditorDialog::readSelectedValues()
    const {
    std::vector<std::string> selected;
    if (shownColumn_ >= columnKeys_.size()) {
        return selected;
    }
    const std::vector<TransactionReportFilterOption>& choices =
        options_.at(columnKeys_[shownColumn_]);
    const int itemCount =
        static_cast<int>(SendMessageW(valueList_, LB_GETCOUNT, 0, 0));
    for (int index = 0; index < itemCount; ++index) {
        if (SendMessageW(valueList_, LB_GETSEL, index, 0) > 0 &&
            static_cast<std::size_t>(index) < choices.size()) {
            selected.push_back(choices[static_cast<std::size_t>(index)].value);
        }
    }
    return selected;
}

void RealTradeFilterEditorDialog::showColumnOptions(std::size_t columnIndex) {
    shownColumn_ = columnIndex;
    SendMessageW(valueList_, LB_RESETCONTENT, 0, 0);
    const std::string& key = columnKeys_[columnIndex];
    const RealTradeCriteriaGroup* existing = criteria_.findGroup(key);
    const std::vector<TransactionReportFilterOption>& choices =
        options_.at(key);
    for (std::size_t index = 0; index < choices.size(); ++index) {
        const std::wstring label =
            TextConversion::utf8ToWide(choices[index].label);
        SendMessageW(
            valueList_, LB_ADDSTRING, 0,
            reinterpret_cast<LPARAM>(label.c_str()));
        if (existing != nullptr &&
            std::find(existing->values.begin(), existing->values.end(),
                      choices[index].value) != existing->values.end()) {
            SendMessageW(
                valueList_, LB_SETSEL, TRUE, static_cast<LPARAM>(index));
        }
    }
    // Dla kryterium już dodanego przycisk zmienia się w aktualizację grupy.
    SetWindowTextW(addButton_, existing != nullptr ? L"Zaktualizuj" : L"Dodaj");
}

bool RealTradeFilterEditorDialog::addSelectedValues() {
    const std::vector<std::string> selected = readSelectedValues();
    if (selected.empty()) {
        MessageBoxW(window_,
                    L"Zaznacz co najmniej jedną wartość kryterium.",
                    L"Rzeczywisty handel", MB_ICONWARNING);
        return false;
    }
    if (!criteria_.setGroup(columnKeys_[shownColumn_], selected)) {
        return false;
    }
    refreshPreview();
    SetWindowTextW(addButton_, L"Zaktualizuj");
    return true;
}

bool RealTradeFilterEditorDialog::hasPendingSelection() const {
    std::vector<std::string> selected = readSelectedValues();
    if (selected.empty()) {
        return false;
    }
    const RealTradeCriteriaGroup* existing =
        criteria_.findGroup(columnKeys_[shownColumn_]);
    if (existing == nullptr) {
        return true;
    }
    std::vector<std::string> saved = existing->values;
    std::sort(selected.begin(), selected.end());
    std::sort(saved.begin(), saved.end());
    return selected != saved;
}

void RealTradeFilterEditorDialog::refreshPreview() {
    SendMessageW(previewList_, LB_RESETCONTENT, 0, 0);
    previewRows_.clear();
    if (criteria_.empty()) {
        const wchar_t* hint =
            L"(brak – wybierz kryterium, zaznacz wartości i kliknij „Dodaj”)";
        SendMessageW(previewList_, LB_ADDSTRING, 0,
                     reinterpret_cast<LPARAM>(hint));
        previewRows_.push_back(-1);
        return;
    }
    const auto columnText = [](const std::string& column) {
        return TextConversion::wideToUtf8(columnLabel(column));
    };
    const auto valueText = [this](
        const std::string& column, const std::string& value) {
        return valueLabel(column, value);
    };
    const std::vector<RealTradeCriteriaGroup>& groups = criteria_.groups();
    for (std::size_t index = 0; index < groups.size(); ++index) {
        if (index > 0) {
            // Wiersz rozdzielający grupy; nie można go zaznaczyć.
            SendMessageW(previewList_, LB_ADDSTRING, 0,
                         reinterpret_cast<LPARAM>(L"I"));
            previewRows_.push_back(-1);
        }
        const std::wstring text = TextConversion::utf8ToWide(
            RealTradeCriteriaBuilder::describeGroup(
                groups[index], columnText, valueText));
        SendMessageW(previewList_, LB_ADDSTRING, 0,
                     reinterpret_cast<LPARAM>(text.c_str()));
        previewRows_.push_back(static_cast<int>(index));
    }
}

const RealTradeCriteriaGroup*
RealTradeFilterEditorDialog::selectedPreviewGroup() const {
    const LRESULT row = SendMessageW(previewList_, LB_GETCURSEL, 0, 0);
    if (row < 0 || static_cast<std::size_t>(row) >= previewRows_.size() ||
        previewRows_[static_cast<std::size_t>(row)] < 0) {
        return nullptr;
    }
    return &criteria_.groups()[static_cast<std::size_t>(
        previewRows_[static_cast<std::size_t>(row)])];
}

void RealTradeFilterEditorDialog::editSelectedGroup() {
    const RealTradeCriteriaGroup* group = selectedPreviewGroup();
    if (group == nullptr) {
        MessageBoxW(window_, L"Zaznacz w podglądzie grupę kryteriów.",
                    L"Rzeczywisty handel", MB_ICONINFORMATION);
        return;
    }
    const auto found =
        std::find(columnKeys_.begin(), columnKeys_.end(), group->column);
    if (found == columnKeys_.end()) {
        MessageBoxW(
            window_,
            L"To kryterium pochodzi ze starego filtra i nie można go już "
            L"edytować. Usuń je i, jeśli trzeba, dodaj inne kryteria.",
            L"Rzeczywisty handel", MB_ICONINFORMATION);
        return;
    }
    const std::size_t index =
        static_cast<std::size_t>(found - columnKeys_.begin());
    SendMessageW(columnCombo_, CB_SETCURSEL, index, 0);
    showColumnOptions(index);
}

void RealTradeFilterEditorDialog::removeSelectedGroup() {
    const RealTradeCriteriaGroup* group = selectedPreviewGroup();
    if (group == nullptr) {
        MessageBoxW(window_, L"Zaznacz w podglądzie grupę kryteriów.",
                    L"Rzeczywisty handel", MB_ICONINFORMATION);
        return;
    }
    criteria_.removeGroup(group->column);
    refreshPreview();
    showColumnOptions(shownColumn_);
}

bool RealTradeFilterEditorDialog::applyForm() {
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
    if (!AmountParser::normalizePln(TextConversion::readControlText(amountEdit_), amount)) {
        MessageBoxW(
            window_,
            L"Kwota musi być dodatnia, maksymalnie z dwoma miejscami po "
            L"przecinku i nie większa niż 1 000 000 PLN.",
            L"Rzeczywisty handel", MB_ICONWARNING);
        return false;
    }
    // Zaznaczone, ale niedodane wartości zostałyby po cichu pominięte.
    if (hasPendingSelection()) {
        const int answer = MessageBoxW(
            window_,
            L"Zaznaczone wartości nie zostały jeszcze dodane do filtra.\n\n"
            L"Czy dodać je przed zapisem?",
            L"Rzeczywisty handel", MB_YESNOCANCEL | MB_ICONQUESTION);
        if (answer == IDCANCEL) {
            return false;
        }
        if (answer == IDYES && !addSelectedValues()) {
            return false;
        }
    }
    if (criteria_.empty()) {
        MessageBoxW(
            window_,
            L"Filtr bez kryteriów dopasowałby każdy sygnał. Dodaj co "
            L"najmniej jedno kryterium przyciskiem „Dodaj”.",
            L"Rzeczywisty handel", MB_ICONWARNING);
        return false;
    }
    filter_.name = name;
    filter_.maxSignalAgeSeconds = ageSeconds;
    filter_.defaultAmountPln = amount;
    filter_.criteria = criteria_.toCriteria();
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
                const LRESULT selected =
                    SendMessageW(dialog->columnCombo_, CB_GETCURSEL, 0, 0);
                if (selected >= 0) {
                    dialog->showColumnOptions(
                        static_cast<std::size_t>(selected));
                }
                return 0;
            }
            if (id == addButtonId && code == BN_CLICKED) {
                dialog->addSelectedValues();
                return 0;
            }
            if (id == previewListId && code == LBN_SELCHANGE) {
                // Wiersze rozdzielające („I”, podpowiedź) nie są zaznaczalne.
                if (dialog->selectedPreviewGroup() == nullptr) {
                    SendMessageW(dialog->previewList_, LB_SETCURSEL,
                                 static_cast<WPARAM>(-1), 0);
                }
                return 0;
            }
            if (id == previewListId && code == LBN_DBLCLK) {
                dialog->editSelectedGroup();
                return 0;
            }
            if (id == editGroupButtonId && code == BN_CLICKED) {
                dialog->editSelectedGroup();
                return 0;
            }
            if (id == removeGroupButtonId && code == BN_CLICKED) {
                dialog->removeSelectedGroup();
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
