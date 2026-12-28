#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>

#include "PromptRegistryPage.h"
#include "../WindowScale.h"
#include "ErrorLogger.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <limits>
#include <numeric>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

namespace {

constexpr wchar_t modalWindowClassName[] = L"GieDaPromptRegistryModal";
constexpr int addPromptButtonId = 4101;
constexpr int assignPromptButtonId = 4102;
constexpr int modalSaveButtonId = 4103;
constexpr int modalCancelButtonId = 4104;
constexpr int modalAssignCheckId = 4108;
constexpr int editPromptButtonId = 4109;
constexpr int modalWindowWidth = 1000;
constexpr int modalWindowHeight = 700;
constexpr int modalMargin = 12;

/**
 * Konwertuje tekst UTF-8 do postaci Unicode używanej przez kontrolki Windows.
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
 * Konwertuje całą treść edytora z Unicode Windows do UTF-8 dla lokalnego API.
 */
bool convertWideToUtf8(
    const std::wstring& text, std::string& convertedText) {
    if (text.empty()) {
        convertedText.clear();
        return true;
    }
    if (text.size() > static_cast<std::size_t>(
                          std::numeric_limits<int>::max())) {
        return false;
    }
    const int requiredBytes = WideCharToMultiByte(
        CP_UTF8, WC_ERR_INVALID_CHARS, text.data(),
        static_cast<int>(text.size()), nullptr, 0, nullptr, nullptr);
    if (requiredBytes == 0) {
        return false;
    }
    convertedText.resize(static_cast<std::size_t>(requiredBytes));
    return WideCharToMultiByte(
               CP_UTF8, WC_ERR_INVALID_CHARS, text.data(),
               static_cast<int>(text.size()), convertedText.data(),
               requiredBytes, nullptr, nullptr) == requiredBytes;
}

/**
 * Pokazuje opis błędu i zapisuje go w standardowym dzienniku aplikacji.
 */
void showPromptError(HWND owner, const std::string& error) {
    ErrorLogger::error(error);
    std::wstring wideError;
    if (!convertUtf8ToWide(error, wideError)) {
        wideError = L"Nie udało się wykonać operacji na rejestrze promptów.";
    }
    MessageBoxW(owner, wideError.c_str(), L"Rejestr promptów", MB_ICONERROR);
}

/**
 * Odczytuje dodatnie ID z tekstu UTF-8 bez akceptowania częściowej liczby.
 */
bool parsePositiveId(
    const std::string& text, std::uint64_t& value) {
    if (text.empty()) {
        return false;
    }
    const auto result = std::from_chars(
        text.data(), text.data() + text.size(), value);
    return result.ec == std::errc{} &&
        result.ptr == text.data() + text.size() && value > 0;
}

/**
 * Ujednolica końce linii, aby ich normalizacja przez kontrolkę Windows
 * nie powodowała utworzenia wersji mimo niezmienionej treści.
 */
std::string normalizeLineEndings(const std::string& text) {
    std::string normalized;
    normalized.reserve(text.size());
    for (std::size_t index = 0; index < text.size(); ++index) {
        if (text[index] == '\r') {
            normalized.push_back('\n');
            if (index + 1 < text.size() && text[index + 1] == '\n') {
                ++index;
            }
        } else {
            normalized.push_back(text[index]);
        }
    }
    return normalized;
}

} // namespace

PromptRegistryPage::PromptRegistryPage(
    std::string promptType, std::wstring title)
    : promptType_(std::move(promptType)),
      title_(std::move(title)) {}

bool PromptRegistryPage::create(HINSTANCE instance, HWND parent) {
    instance_ = instance;
    parent_ = parent;
    INITCOMMONCONTROLSEX commonControls{};
    commonControls.dwSize = sizeof(commonControls);
    commonControls.dwICC = ICC_LISTVIEW_CLASSES;
    if (!InitCommonControlsEx(&commonControls)) {
        return false;
    }

    WNDCLASSW modalClass{};
    modalClass.lpfnWndProc = modalWindowProcedure;
    modalClass.hInstance = instance_;
    modalClass.lpszClassName = modalWindowClassName;
    modalClass.hCursor = LoadCursor(nullptr, IDC_ARROW);
    modalClass.hbrBackground =
        reinterpret_cast<HBRUSH>(COLOR_WINDOW + 1);
    if (RegisterClassW(&modalClass) == 0 &&
        GetLastError() != ERROR_CLASS_ALREADY_EXISTS) {
        return false;
    }

    titleLabel_ = CreateWindowExW(
        0, L"STATIC", title_.c_str(), WS_CHILD | SS_LEFT,
        0, 0, 0, 0, parent_, nullptr, instance_, nullptr);
    addPromptButton_ = CreateWindowExW(
        0, L"BUTTON", L"Dodaj nowy prompt", WS_CHILD | BS_PUSHBUTTON,
        0, 0, 0, 0, parent_,
        reinterpret_cast<HMENU>(addPromptButtonId), instance_, nullptr);
    if (promptType_ == "verification") {
        editPromptButton_ = CreateWindowExW(
            0, L"BUTTON", L"Edytuj", WS_CHILD | BS_PUSHBUTTON,
            0, 0, 0, 0, parent_,
            reinterpret_cast<HMENU>(editPromptButtonId), instance_,
            nullptr);
        assignPromptButton_ = CreateWindowExW(
            0, L"BUTTON", L"Przypisz wersję do pary",
            WS_CHILD | BS_PUSHBUTTON, 0, 0, 0, 0, parent_,
            reinterpret_cast<HMENU>(assignPromptButtonId), instance_,
            nullptr);
    }
    algorithmList_ = CreateWindowExW(
        WS_EX_CLIENTEDGE, WC_LISTVIEWW, L"",
        WS_CHILD | LVS_REPORT | LVS_SINGLESEL | LVS_SHOWSELALWAYS,
        0, 0, 0, 0, parent_, nullptr, instance_, nullptr);
    if (titleLabel_ == nullptr || addPromptButton_ == nullptr ||
        algorithmList_ == nullptr ||
        (promptType_ == "verification" && editPromptButton_ == nullptr) ||
        (promptType_ == "verification" && assignPromptButton_ == nullptr)) {
        return false;
    }

    // Front: nagłówki tabeli zależą od rodzaju rejestru.
    const std::array<const wchar_t*, 6> algorithmHeaders{{
        L"Identyfikator algorytmu", L"Nazwa algorytmu",
        L"Dostawca modelu AI", L"Instrument finansowy",
        L"Typ algorytmu", L"Identyfikator przypisanego promptu",
    }};
    const std::array<const wchar_t*, 4> verificationHeaders{{
        L"Identyfikator algorytmu", L"Nazwa algorytmu",
        L"AI weryfikujące", L"Wersja promptu",
    }};
    const bool verificationView = promptType_ == "verification";
    const int columnCount = verificationView
        ? static_cast<int>(verificationHeaders.size())
        : static_cast<int>(algorithmHeaders.size());
    for (int index = 0; index < columnCount; ++index) {
        const wchar_t* headerText = verificationView
            ? verificationHeaders[static_cast<std::size_t>(index)]
            : algorithmHeaders[static_cast<std::size_t>(index)];
        LVCOLUMNW column{};
        column.mask = LVCF_TEXT | LVCF_WIDTH | LVCF_SUBITEM;
        column.pszText = const_cast<wchar_t*>(headerText);
        column.cx = 100;
        column.iSubItem = index;
        // Makro ListView_InsertColumn wysyła wariant ANSI, więc używamy wersji Unicode.
        if (SendMessageW(
                algorithmList_, LVM_INSERTCOLUMNW, index,
                reinterpret_cast<LPARAM>(&column)) == -1) {
            return false;
        }
    }
    // Front: podwójne buforowanie usuwa migotanie i zacinanie przy przewijaniu.
    ListView_SetExtendedListViewStyle(
        algorithmList_,
        LVS_EX_FULLROWSELECT | LVS_EX_GRIDLINES | LVS_EX_DOUBLEBUFFER);
    positionControls();
    return true;
}

void PromptRegistryPage::open() {
    visible_ = true;
    ShowWindow(titleLabel_, SW_SHOW);
    ShowWindow(addPromptButton_, SW_SHOW);
    if (editPromptButton_ != nullptr) {
        ShowWindow(editPromptButton_, SW_SHOW);
    }
    if (assignPromptButton_ != nullptr) {
        ShowWindow(assignPromptButton_, SW_SHOW);
    }
    ShowWindow(algorithmList_, SW_SHOW);
    refreshRegistry();
    positionControls();
}

void PromptRegistryPage::close() {
    visible_ = false;
    if (modalWindow_ != nullptr) {
        closeModalWindow();
    }
    if (titleLabel_ != nullptr) {
        ShowWindow(titleLabel_, SW_HIDE);
        ShowWindow(addPromptButton_, SW_HIDE);
        if (editPromptButton_ != nullptr) {
            ShowWindow(editPromptButton_, SW_HIDE);
        }
        if (assignPromptButton_ != nullptr) {
            ShowWindow(assignPromptButton_, SW_HIDE);
        }
        ShowWindow(algorithmList_, SW_HIDE);
    }
}

bool PromptRegistryPage::isVisible() const {
    return visible_;
}

bool PromptRegistryPage::handleCommand(
    int controlId, int notificationCode) {
    if (!visible_ || notificationCode != BN_CLICKED) {
        return false;
    }
    if (controlId == addPromptButtonId) {
        openPromptEditor(0);
        return true;
    }
    if (controlId == editPromptButtonId &&
        promptType_ == "verification") {
        editSelectedVerificationPrompt();
        return true;
    }
    if (controlId == assignPromptButtonId &&
        promptType_ == "verification") {
        assignSelectedVersion();
        return true;
    }
    return false;
}

bool PromptRegistryPage::handleNotify(const NMHDR* notification) {
    if (!visible_ || notification == nullptr ||
        notification->hwndFrom != algorithmList_ ||
        (notification->code != NM_CLICK &&
         notification->code != NM_DBLCLK)) {
        return false;
    }
    const auto* item = reinterpret_cast<const NMITEMACTIVATE*>(notification);
    if (promptType_ == "verification") {
        if (item->iItem >= 0 && item->iSubItem == 3 &&
            static_cast<std::size_t>(item->iItem) <
                registry_.verificationRows.size() &&
            registry_.verificationRows[
                static_cast<std::size_t>(item->iItem)].assigned) {
            openVerificationVersionEditor(
                registry_.verificationRows[
                    static_cast<std::size_t>(item->iItem)]);
        }
        return true;
    }
    if (item->iItem < 0 || item->iSubItem != 5 ||
        static_cast<std::size_t>(item->iItem) >=
            registry_.algorithms.size()) {
        return true;
    }
    std::uint64_t promptId = 0;
    if (parsePositiveId(
            registry_.algorithms[static_cast<std::size_t>(item->iItem)]
                .promptId,
            promptId)) {
        openPromptEditor(promptId);
    }
    return true;
}

void PromptRegistryPage::positionControls() {
    if (parent_ == nullptr || titleLabel_ == nullptr) {
        return;
    }
    RECT clientArea{};
    GetClientRect(parent_, &clientArea);
    const int margin = WindowScale::size(parent_, 12);
    const int top = WindowScale::size(parent_, 12);
    const int titleHeight = WindowScale::size(parent_, 24);
    const int buttonHeight = WindowScale::size(parent_, 30);
    const int buttonWidth = WindowScale::size(parent_, 150);
    const int listTop = top + titleHeight + buttonHeight + margin;
    SetWindowPos(
        titleLabel_, nullptr, margin, top,
        clientArea.right - 2 * margin, titleHeight,
        SWP_NOZORDER | SWP_NOACTIVATE);
    SetWindowPos(
        addPromptButton_, nullptr, margin, top + titleHeight,
        buttonWidth, buttonHeight, SWP_NOZORDER | SWP_NOACTIVATE);
    if (editPromptButton_ != nullptr) {
        SetWindowPos(
            editPromptButton_, nullptr,
            margin + buttonWidth + margin, top + titleHeight,
            buttonWidth, buttonHeight, SWP_NOZORDER | SWP_NOACTIVATE);
    }
    if (assignPromptButton_ != nullptr) {
        SetWindowPos(
            assignPromptButton_, nullptr,
            margin + 2 * (buttonWidth + margin), top + titleHeight,
            buttonWidth, buttonHeight,
            SWP_NOZORDER | SWP_NOACTIVATE);
    }
    SetWindowPos(
        algorithmList_, nullptr, margin, listTop,
        clientArea.right - 2 * margin,
        clientArea.bottom - listTop - margin,
        SWP_NOZORDER | SWP_NOACTIVATE);

    const int availableWidth = static_cast<int>(std::max<LONG>(
        0, clientArea.right - 2 * margin));
    std::vector<int> columnWidths = promptType_ == "verification"
        ? std::vector<int>{
              WindowScale::size(parent_, 200),
              WindowScale::size(parent_, 300),
              WindowScale::size(parent_, 220),
              WindowScale::size(parent_, 190)}
        : std::vector<int>{
              WindowScale::size(parent_, 200),
              WindowScale::size(parent_, 300),
              WindowScale::size(parent_, 180),
              WindowScale::size(parent_, 190),
              WindowScale::size(parent_, 160),
              WindowScale::size(parent_, 280)};
    const int minimumTableWidth = std::accumulate(
        columnWidths.begin(), columnWidths.end(), 0);
    if (availableWidth > minimumTableWidth) {
        columnWidths[1] += availableWidth - minimumTableWidth;
    }
    for (int columnIndex = 0;
         columnIndex < static_cast<int>(columnWidths.size());
         ++columnIndex) {
        ListView_SetColumnWidth(
            algorithmList_, columnIndex, columnWidths[columnIndex]);
    }
}

void PromptRegistryPage::refreshRegistry() {
    PromptRegistryData receivedRegistry;
    std::string error;
    if (!CandleHistoryClient::fetchPromptRegistry(
            promptType_, receivedRegistry, error)) {
        showPromptError(parent_, error);
        return;
    }
    registry_ = std::move(receivedRegistry);
    ListView_DeleteAllItems(algorithmList_);
    const bool verificationView = promptType_ == "verification";
    const std::size_t rowCount = verificationView
        ? registry_.verificationRows.size() : registry_.algorithms.size();
    for (std::size_t index = 0; index < rowCount; ++index) {
        std::array<std::string, 6> fields;
        std::size_t fieldCount = 6;
        if (verificationView) {
            // Front: jeden wiersz na parę; wersja albo "Brak przypisania".
            const VerificationPromptRow& row =
                registry_.verificationRows[index];
            fieldCount = 4;
            fields = {{
                std::to_string(row.algorithmId),
                row.algorithmName,
                row.providerLabel + " (" + row.providerId + ")",
                row.assigned ? row.version : "Brak przypisania",
                "", "",
            }};
        } else {
            const PromptRegistryAlgorithm& algorithm =
                registry_.algorithms[index];
            fields = {{
                std::to_string(algorithm.id),
                algorithm.name,
                algorithm.provider,
                algorithm.instrument.empty() ? "-" : algorithm.instrument,
                algorithm.type,
                algorithm.promptId.empty() ? "-" : algorithm.promptId,
            }};
        }
        std::array<std::wstring, 6> wideFields;
        bool converted = true;
        for (std::size_t fieldIndex = 0;
             fieldIndex < fields.size(); ++fieldIndex) {
            converted = convertUtf8ToWide(fields[fieldIndex], wideFields[fieldIndex]) &&
                converted;
        }
        if (!converted) {
            showPromptError(
                parent_, "Rejestr zawiera tekst o nieprawidłowym kodowaniu UTF-8.");
            return;
        }
        LVITEMW item{};
        item.mask = LVIF_TEXT;
        item.iItem = static_cast<int>(index);
        item.iSubItem = 0;
        item.pszText = wideFields[0].data();
        const int insertedIndex = static_cast<int>(SendMessageW(
            algorithmList_, LVM_INSERTITEMW, 0,
            reinterpret_cast<LPARAM>(&item)));
        if (insertedIndex < 0) {
            showPromptError(
                parent_, "Nie udało się wyświetlić algorytmów w tabeli.");
            return;
        }
        for (int subItem = 1; subItem < static_cast<int>(fieldCount);
             ++subItem) {
            LVITEMW subItemData{};
            subItemData.mask = LVIF_TEXT;
            subItemData.iItem = insertedIndex;
            subItemData.iSubItem = subItem;
            subItemData.pszText =
                wideFields[static_cast<std::size_t>(subItem)].data();
            SendMessageW(
                algorithmList_, LVM_SETITEMW, 0,
                reinterpret_cast<LPARAM>(&subItemData));
        }
    }
    positionControls();
}

void PromptRegistryPage::openPromptEditor(std::uint64_t promptId) {
    modalMode_ = ModalMode::EditPrompt;
    modalPromptId_ = promptId;
    modalHasBaseVersion_ = false;
    modalInitialContent_.clear();
    if (promptId != 0) {
        std::string error;
        if (!CandleHistoryClient::fetchPromptContent(
                promptType_, promptId, modalInitialContent_, error)) {
            showPromptError(parent_, error);
            modalMode_ = ModalMode::None;
            return;
        }
    }
    modalTitle_ = promptId == 0
        ? L"Dodaj nowy prompt"
        : L"Edytuj prompt ID " + std::to_wstring(promptId);
    modalConfirmed_ = false;
    runModalWindow();
    modalMode_ = ModalMode::None;
    modalInitialContent_.clear();
    if (modalConfirmed_) {
        refreshRegistry();
    }
}

void PromptRegistryPage::openVerificationVersionEditor(
    const VerificationPromptRow& row) {
    // Backend: treść wersji jest pobierana z bazy; zapis zawsze tworzy nową wersję.
    modalInitialContent_.clear();
    std::string error;
    if (!CandleHistoryClient::fetchVerificationVersionContent(
            row.versionId, modalInitialContent_, error)) {
        showPromptError(parent_, error);
        return;
    }
    modalMode_ = ModalMode::EditPrompt;
    modalPromptId_ = row.promptId;
    modalBaseRow_ = row;
    modalHasBaseVersion_ = true;
    modalAssignToPair_ = true;
    std::wstring wideVersion;
    convertUtf8ToWide(row.version, wideVersion);
    modalTitle_ = L"Edytuj prompt — bieżąca wersja " + wideVersion +
        L" (zapis utworzy nową wersję MINOR)";
    modalConfirmed_ = false;
    runModalWindow();
    modalMode_ = ModalMode::None;
    modalHasBaseVersion_ = false;
    modalInitialContent_.clear();
    if (modalConfirmed_) {
        refreshRegistry();
    }
}

void PromptRegistryPage::editSelectedVerificationPrompt() {
    const int selectedRow = ListView_GetNextItem(
        algorithmList_, -1, LVNI_SELECTED);
    if (selectedRow < 0 ||
        static_cast<std::size_t>(selectedRow) >=
            registry_.verificationRows.size()) {
        MessageBoxW(
            parent_,
            L"Zaznacz wiersz promptu, który chcesz edytować.",
            L"Rejestr promptów", MB_ICONINFORMATION);
        return;
    }
    const VerificationPromptRow& row =
        registry_.verificationRows[static_cast<std::size_t>(selectedRow)];
    if (!row.assigned) {
        MessageBoxW(
            parent_,
            L"Zaznaczona para nie ma przypisanej wersji promptu.",
            L"Rejestr promptów", MB_ICONINFORMATION);
        return;
    }
    openVerificationVersionEditor(row);
}

void PromptRegistryPage::assignSelectedVersion() {
    // Backend: wybór dotyczy wyłącznie pary z zaznaczonego wiersza.
    const int selectedRow = ListView_GetNextItem(
        algorithmList_, -1, LVNI_SELECTED);
    if (selectedRow < 0 ||
        static_cast<std::size_t>(selectedRow) >=
            registry_.verificationRows.size()) {
        MessageBoxW(
            parent_,
            L"Zaznacz wiersz pary algorytm + AI, której chcesz przypisać wersję.",
            L"Rejestr promptów", MB_ICONINFORMATION);
        return;
    }
    const VerificationPromptRow row =
        registry_.verificationRows[static_cast<std::size_t>(selectedRow)];
    std::vector<VerificationPromptVersionChoice> choices;
    std::string error;
    if (!CandleHistoryClient::fetchVerificationPairVersions(
            row.algorithmId, row.providerId, choices, error)) {
        showPromptError(parent_, error);
        return;
    }
    if (choices.empty()) {
        MessageBoxW(
            parent_,
            L"Dla tej pary nie ma żadnych dostępnych wersji promptu.",
            L"Rejestr promptów", MB_ICONINFORMATION);
        return;
    }
    modalChoices_ = std::move(choices);
    modalBaseRow_ = row;
    modalMode_ = ModalMode::AssignVersion;
    std::wstring wideAlgorithm;
    std::wstring wideProvider;
    convertUtf8ToWide(row.algorithmName, wideAlgorithm);
    convertUtf8ToWide(row.providerLabel, wideProvider);
    modalTitle_ = L"Przypisz wersję: " + wideAlgorithm + L" + " + wideProvider;
    modalConfirmed_ = false;
    runModalWindow();
    modalMode_ = ModalMode::None;
    modalChoices_.clear();
    if (modalConfirmed_) {
        refreshRegistry();
    }
}

void PromptRegistryPage::runModalWindow() {
    EnableWindow(parent_, FALSE);
    RECT parentBounds{};
    GetWindowRect(parent_, &parentBounds);
    const bool assignMode = modalMode_ == ModalMode::AssignVersion;
    const int width = WindowScale::size(
        parent_, assignMode ? 460 : modalWindowWidth);
    const int height = WindowScale::size(
        parent_, assignMode ? 380 : modalWindowHeight);
    const int left = static_cast<int>(
        parentBounds.left +
        std::max<LONG>(
            0, (parentBounds.right - parentBounds.left - width) / 2));
    const int top = static_cast<int>(
        parentBounds.top +
        std::max<LONG>(
            0, (parentBounds.bottom - parentBounds.top - height) / 2));
    modalWindow_ = CreateWindowExW(
        WS_EX_DLGMODALFRAME,
        modalWindowClassName,
        modalTitle_.c_str(),
        WS_POPUP | WS_CAPTION | WS_SYSMENU | WS_THICKFRAME,
        left, top, width, height, parent_, nullptr, instance_, this);
    if (modalWindow_ == nullptr) {
        EnableWindow(parent_, TRUE);
        SetActiveWindow(parent_);
        showPromptError(parent_, "Nie udało się otworzyć okna promptu.");
        return;
    }
    ShowWindow(modalWindow_, SW_SHOW);
    UpdateWindow(modalWindow_);
    MSG message{};
    while (modalWindow_ != nullptr) {
        const BOOL received = GetMessageW(&message, nullptr, 0, 0);
        if (received <= 0) {
            if (received == 0) {
                PostQuitMessage(static_cast<int>(message.wParam));
            }
            closeModalWindow();
            break;
        }
        if (modalWindow_ == nullptr ||
            !IsDialogMessageW(modalWindow_, &message)) {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
    EnableWindow(parent_, TRUE);
    SetActiveWindow(parent_);
}

LRESULT CALLBACK PromptRegistryPage::modalWindowProcedure(
    HWND window, UINT message, WPARAM wParam, LPARAM lParam) {
    PromptRegistryPage* page = reinterpret_cast<PromptRegistryPage*>(
        GetWindowLongPtrW(window, GWLP_USERDATA));
    if (message == WM_NCCREATE) {
        const auto* creation =
            reinterpret_cast<const CREATESTRUCTW*>(lParam);
        page = static_cast<PromptRegistryPage*>(creation->lpCreateParams);
        SetWindowLongPtrW(
            window, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(page));
        page->modalWindow_ = window;
    }
    if (page == nullptr) {
        return DefWindowProcW(window, message, wParam, lParam);
    }

    switch (message) {
        case WM_CREATE:
            if (page->modalMode_ == ModalMode::AssignVersion) {
                // Front: lista wersji wyłącznie dla wybranej pary.
                CreateWindowExW(
                    0, L"STATIC",
                    L"Wybierz wersję promptu dostępną dla tej pary:",
                    WS_CHILD | WS_VISIBLE | SS_LEFT,
                    modalMargin, modalMargin, 420, 24, window, nullptr,
                    page->instance_, nullptr);
                page->modalVersionList_ = CreateWindowExW(
                    WS_EX_CLIENTEDGE, L"LISTBOX", L"",
                    WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL |
                        LBS_NOTIFY | LBS_NOINTEGRALHEIGHT,
                    modalMargin, 44, 420, 240, window, nullptr,
                    page->instance_, nullptr);
                if (page->modalVersionList_ == nullptr) {
                    return -1;
                }
                int currentIndex = 0;
                for (std::size_t index = 0;
                     index < page->modalChoices_.size(); ++index) {
                    const VerificationPromptVersionChoice& choice =
                        page->modalChoices_[index];
                    std::wstring label;
                    convertUtf8ToWide(choice.version, label);
                    label = L"Wersja " + label;
                    if (choice.current) {
                        label += L"  — aktualnie przypisana";
                        currentIndex = static_cast<int>(index);
                    } else if (index == 0) {
                        label += L"  (najnowsza)";
                    }
                    SendMessageW(
                        page->modalVersionList_, LB_ADDSTRING, 0,
                        reinterpret_cast<LPARAM>(label.c_str()));
                }
                SendMessageW(
                    page->modalVersionList_, LB_SETCURSEL, currentIndex, 0);
            }
            if (page->modalMode_ == ModalMode::EditPrompt) {
                CreateWindowExW(
                    0, L"STATIC",
                    page->modalPromptId_ == 0
                        ? L"Treść nowego promptu:"
                        : L"Pełna treść promptu:",
                    WS_CHILD | WS_VISIBLE | SS_LEFT,
                    modalMargin, modalMargin, 800, 24, window, nullptr,
                    page->instance_, nullptr);
                page->modalText_ = CreateWindowExW(
                    WS_EX_CLIENTEDGE, L"EDIT", L"",
                    WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_MULTILINE |
                        ES_AUTOVSCROLL | ES_WANTRETURN | ES_NOHIDESEL |
                        WS_VSCROLL | WS_HSCROLL,
                    modalMargin, 44, 900, 560, window, nullptr,
                    page->instance_, nullptr);
                if (page->modalText_ == nullptr) {
                    return -1;
                }
                SendMessageW(
                    page->modalText_, EM_SETLIMITTEXT,
                    static_cast<WPARAM>(0x7ffffffe), 0);
                std::wstring widePrompt;
                if (!convertUtf8ToWide(
                        page->modalInitialContent_, widePrompt)) {
                    return -1;
                }
                SetWindowTextW(page->modalText_, widePrompt.c_str());
                if (page->modalHasBaseVersion_) {
                    // Front: edycja zawsze tworzy wersję MINOR.
                    page->modalAssignCheck_ = CreateWindowExW(
                        0, L"BUTTON", L"Przypisz do tej pary",
                        WS_CHILD | WS_VISIBLE | WS_TABSTOP |
                            BS_AUTOCHECKBOX,
                        modalMargin, 620, 220, 24, window,
                        reinterpret_cast<HMENU>(modalAssignCheckId),
                        page->instance_, nullptr);
                    if (page->modalAssignCheck_ == nullptr) {
                        return -1;
                    }
                    SendMessageW(page->modalAssignCheck_, BM_SETCHECK,
                                 BST_CHECKED, 0);
                }
            }
            CreateWindowExW(
                0, L"BUTTON",
                page->modalMode_ == ModalMode::AssignVersion ? L"Przypisz"
                                                              : L"Zapisz",
                WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON,
                700, 620, 120, 32, window,
                reinterpret_cast<HMENU>(modalSaveButtonId),
                page->instance_, nullptr);
            CreateWindowExW(
                0, L"BUTTON", L"Anuluj",
                WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                832, 620, 120, 32, window,
                reinterpret_cast<HMENU>(modalCancelButtonId),
                page->instance_, nullptr);
            return 0;
        case WM_SIZE: {
            RECT clientArea{};
            GetClientRect(window, &clientArea);
            const int buttonWidth = 120;
            const int buttonHeight = 32;
            const int buttonTop = clientArea.bottom - buttonHeight - modalMargin;
            if (page->modalText_ != nullptr) {
                SetWindowPos(
                    page->modalText_, nullptr, modalMargin, 44,
                    clientArea.right - 2 * modalMargin,
                    buttonTop - 52, SWP_NOZORDER | SWP_NOACTIVATE);
            }
            if (page->modalVersionList_ != nullptr) {
                SetWindowPos(
                    page->modalVersionList_, nullptr, modalMargin, 44,
                    clientArea.right - 2 * modalMargin,
                    buttonTop - 52, SWP_NOZORDER | SWP_NOACTIVATE);
            }
            const auto placeOption = [&](HWND control, int left, int width) {
                if (control != nullptr) {
                    SetWindowPos(
                        control, nullptr, left, buttonTop + 4, width, 24,
                        SWP_NOZORDER | SWP_NOACTIVATE);
                }
            };
            placeOption(page->modalAssignCheck_, modalMargin, 220);
            HWND saveButton = GetDlgItem(window, modalSaveButtonId);
            HWND cancelButton = GetDlgItem(window, modalCancelButtonId);
            if (saveButton != nullptr && cancelButton != nullptr) {
                SetWindowPos(
                    saveButton, nullptr,
                    clientArea.right - 2 * buttonWidth - 2 * modalMargin,
                    buttonTop, buttonWidth, buttonHeight,
                    SWP_NOZORDER | SWP_NOACTIVATE);
                SetWindowPos(
                    cancelButton, nullptr,
                    clientArea.right - buttonWidth - modalMargin,
                    buttonTop, buttonWidth, buttonHeight,
                    SWP_NOZORDER | SWP_NOACTIVATE);
            }
            return 0;
        }
        case WM_COMMAND:
            if (LOWORD(wParam) == modalCancelButtonId) {
                page->closeModalWindow();
                return 0;
            }
            if (LOWORD(wParam) == modalSaveButtonId &&
                HIWORD(wParam) == BN_CLICKED &&
                page->modalMode_ == ModalMode::AssignVersion) {
                // Backend: serwer ponownie sprawdza, że wersja należy do pary.
                const LRESULT selected = SendMessageW(
                    page->modalVersionList_, LB_GETCURSEL, 0, 0);
                if (selected == LB_ERR || selected < 0 ||
                    static_cast<std::size_t>(selected) >=
                        page->modalChoices_.size()) {
                    MessageBoxW(
                        window, L"Wybierz wersję z listy.",
                        L"Rejestr promptów", MB_ICONINFORMATION);
                    return 0;
                }
                const VerificationPromptVersionChoice& choice =
                    page->modalChoices_[static_cast<std::size_t>(selected)];
                if (choice.current) {
                    MessageBoxW(
                        window,
                        L"Ta wersja jest już przypisana do wybranej pary.",
                        L"Rejestr promptów", MB_ICONINFORMATION);
                    return 0;
                }
                std::string error;
                if (!CandleHistoryClient::assignVerificationPromptVersion(
                        page->modalBaseRow_.algorithmId,
                        page->modalBaseRow_.providerId, choice.versionId,
                        error)) {
                    showPromptError(window, error);
                    return 0;
                }
                page->modalConfirmed_ = true;
                page->closeModalWindow();
                return 0;
            }
            if (LOWORD(wParam) == modalSaveButtonId &&
                HIWORD(wParam) == BN_CLICKED) {
                if (page->modalHasBaseVersion_) {
                    page->modalAssignToPair_ = SendMessageW(
                        page->modalAssignCheck_, BM_GETCHECK, 0, 0) ==
                        BST_CHECKED;
                }
                const int textLength = GetWindowTextLengthW(page->modalText_);
                std::wstring widePrompt(
                    static_cast<std::size_t>(textLength) + 1, L'\0');
                const int copiedLength = GetWindowTextW(
                    page->modalText_, widePrompt.data(), textLength + 1);
                widePrompt.resize(static_cast<std::size_t>(copiedLength));
                std::string promptContent;
                if (!convertWideToUtf8(widePrompt, promptContent)) {
                    MessageBoxW(
                        window, L"Nie udało się odczytać pełnej treści promptu.",
                        L"Rejestr promptów", MB_ICONERROR);
                    return 0;
                }
                if (page->modalHasBaseVersion_ &&
                    normalizeLineEndings(promptContent) ==
                        normalizeLineEndings(page->modalInitialContent_)) {
                    MessageBoxW(
                        window,
                        L"Treść promptu nie uległa zmianie. "
                        L"Nie utworzono nowej wersji.",
                        L"Rejestr promptów", MB_ICONINFORMATION);
                    page->closeModalWindow();
                    return 0;
                }
                std::uint64_t savedPromptId = 0;
                std::string error;
                if (page->modalHasBaseVersion_) {
                    // Backend: edycja zawsze tworzy nowy rekord wersji.
                    std::string createdVersion;
                    const bool assign = page->modalAssignToPair_;
                    if (!CandleHistoryClient::createVerificationPromptVersion(
                            page->modalBaseRow_.versionId, promptContent,
                            assign ? page->modalBaseRow_.algorithmId : 0,
                            assign ? page->modalBaseRow_.providerId
                                   : std::string(),
                            createdVersion, error)) {
                        showPromptError(window, error);
                        return 0;
                    }
                    std::wstring wideCreatedVersion;
                    if (!convertUtf8ToWide(
                            createdVersion, wideCreatedVersion)) {
                        wideCreatedVersion = L"(nieznana)";
                    }
                    std::wstring wideBaseVersion;
                    if (!convertUtf8ToWide(
                            page->modalBaseRow_.version, wideBaseVersion)) {
                        wideBaseVersion = L"(nieznana)";
                    }
                    std::wstring successMessage =
                        L"Utworzono nową wersję " + wideCreatedVersion +
                        L".\nPoprzednia wersja " + wideBaseVersion +
                        L" pozostała zachowana.";
                    successMessage += assign
                        ? L"\nNowa wersja została przypisana tylko do tej pary."
                        : L"\nPrzypisanie tej pary nie zostało zmienione.";
                    MessageBoxW(
                        window, successMessage.c_str(),
                        L"Rejestr promptów", MB_ICONINFORMATION);
                    page->modalConfirmed_ = true;
                    page->closeModalWindow();
                    return 0;
                }
                if (!CandleHistoryClient::savePromptContent(
                        page->promptType_, page->modalPromptId_,
                        promptContent, savedPromptId, error)) {
                    showPromptError(window, error);
                    return 0;
                }
                page->modalPromptId_ = savedPromptId;
                page->modalConfirmed_ = true;
                page->closeModalWindow();
                return 0;
            }
            break;
        case WM_CLOSE:
            page->closeModalWindow();
            return 0;
        case WM_NCDESTROY:
            if (page->modalWindow_ == window) {
                page->modalWindow_ = nullptr;
            }
            SetWindowLongPtrW(window, GWLP_USERDATA, 0);
            return DefWindowProcW(window, message, wParam, lParam);
        default:
            break;
    }
    return DefWindowProcW(window, message, wParam, lParam);
}

void PromptRegistryPage::closeModalWindow() {
    HWND window = modalWindow_;
    modalWindow_ = nullptr;
    modalText_ = nullptr;
    modalAssignCheck_ = nullptr;
    modalVersionList_ = nullptr;
    if (window != nullptr && IsWindow(window)) {
        DestroyWindow(window);
    }
}
