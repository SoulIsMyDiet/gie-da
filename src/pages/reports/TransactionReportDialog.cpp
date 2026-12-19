#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commdlg.h>
#include <shellapi.h>

#include "TransactionReportDialog.h"
#include "ErrorLogger.h"

#include <algorithm>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>
#include <vector>

namespace {

constexpr wchar_t dialogClassName[] = L"GiedaTransactionReportDialog";
constexpr int groupComboBaseId = 101;
constexpr int metricListId = 110;
constexpr int reasonsCheckboxId = 111;
constexpr int summaryLabelId = 120;
constexpr int statusLabelId = 121;
constexpr int pdfButtonId = 130;
constexpr int llmButtonId = 131;
constexpr int closeButtonId = 132;
constexpr int clientWidth = 560;
constexpr int clientHeight = 566;
constexpr int variantCheckBaseId = 140;

// Backend: warianty TP/SL dostępne w raporcie (klucz API i etykieta).
struct VariantOption {
    const char* key;
    const wchar_t* label;
};
constexpr VariantOption variantOptions[] = {
    {"original", L"Oryginalna"},
    {"safe", L"Bezpieczna"},
    {"moderate_tp", L"Umiarkowana – zmienione TP"},
    {"moderate_sl", L"Umiarkowana – zmienione SL"},
    {"risky", L"Ryzykowna"},
};
constexpr std::size_t variantCount = std::size(variantOptions);
constexpr int metricItemHeight = 20;
constexpr int maximumGroupLevels = 3;

/**
 * Zamienia tekst UTF-8 na UTF-16 używany przez kontrolki Windows.
 * @param text Tekst UTF-8.
 * @return Tekst UTF-16; pusty, gdy konwersja się nie powiedzie.
 * @throws std::bad_alloc Gdy nie można przydzielić pamięci na wynik.
 */
std::wstring toWide(const std::string& text) {
    if (text.empty()) {
        return {};
    }
    const int length = MultiByteToWideChar(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    if (length <= 0) {
        return {};
    }
    std::wstring wide(static_cast<std::size_t>(length), L'\0');
    MultiByteToWideChar(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
        wide.data(), length);
    return wide;
}

/**
 * Zamienia kolor tekstowy #RRGGBB na wartość COLORREF.
 * @param hexColor Kolor w formacie #RRGGBB; pusty lub błędny daje czerń.
 * @return Kolor do rysowania tekstu.
 */
COLORREF parseColor(const std::string& hexColor) {
    if (hexColor.size() != 7 || hexColor[0] != '#') {
        return RGB(0, 0, 0);
    }
    unsigned long value = 0;
    try {
        std::size_t parsedCharacters = 0;
        value = std::stoul(hexColor.substr(1), &parsedCharacters, 16);
        if (parsedCharacters != 6) {
            return RGB(0, 0, 0);
        }
    } catch (const std::exception&) {
        // Kolor przychodzi z API; błędny zapis nie może przerwać rysowania listy.
        return RGB(0, 0, 0);
    }
    return RGB((value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF);
}

/**
 * Tworzy sufiks nazwy pliku z zakresu dat, np. 2026-11-01_2026-11-30.
 * @param config Konfiguracja z zakresem dat.
 * @return Tekst bezpieczny w nazwie pliku.
 */
std::wstring dateRangeSuffix(const TransactionExportConfig& config) {
    return toWide(config.startDate) + L"_" + toWide(config.endDate);
}

/**
 * Pyta użytkownika o miejsce zapisu pliku.
 * @param owner Okno nadrzędne okna dialogowego.
 * @param defaultName Proponowana nazwa pliku z rozszerzeniem.
 * @param isPdf true dla filtra PDF, false dla filtra ZIP.
 * @return Wybrana ścieżka lub pusty tekst po anulowaniu.
 * @throws std::bad_alloc Gdy nie można przydzielić pamięci na ścieżkę.
 */
std::wstring askForSavePath(
    HWND owner, const std::wstring& defaultName, bool isPdf) {
    std::vector<wchar_t> pathBuffer(MAX_PATH * 4, L'\0');
    std::copy(
        defaultName.begin(),
        defaultName.begin() +
            std::min(defaultName.size(), pathBuffer.size() - 1),
        pathBuffer.begin());

    const wchar_t* const filter = isPdf
        ? L"Raport PDF (*.pdf)\0*.pdf\0\0"
        : L"Paczka ZIP dla LLM (*.zip)\0*.zip\0\0";
    OPENFILENAMEW dialog{};
    dialog.lStructSize = sizeof(dialog);
    dialog.hwndOwner = owner;
    dialog.lpstrFilter = filter;
    dialog.lpstrFile = pathBuffer.data();
    dialog.nMaxFile = static_cast<DWORD>(pathBuffer.size());
    dialog.lpstrDefExt = isPdf ? L"pdf" : L"zip";
    dialog.Flags = OFN_OVERWRITEPROMPT | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR;
    if (!GetSaveFileNameW(&dialog)) {
        return {};
    }
    return pathBuffer.data();
}

/**
 * Zapisuje bajty pliku na dysku.
 * @param path Ścieżka docelowa.
 * @param content Zawartość pliku.
 * @return true, jeśli cały plik zapisano.
 */
bool writeBinaryFile(const std::wstring& path, const std::string& content) {
    std::ofstream file(std::filesystem::path(path), std::ios::binary);
    if (!file) {
        return false;
    }
    file.write(content.data(), static_cast<std::streamsize>(content.size()));
    file.flush();
    return static_cast<bool>(file);
}

} // namespace

// Mix: stan okna i uruchomienie pętli komunikatów.
TransactionReportDialog::TransactionReportDialog(
    const TransactionExportConfig& baseConfig)
    : baseConfig_(baseConfig) {}

/**
 * Pokazuje okno modalnie dla podanej konfiguracji bazowej.
 */
void TransactionReportDialog::show(
    HINSTANCE instance,
    HWND parent,
    const TransactionExportConfig& baseConfig) {
    TransactionReportDialog dialog(baseConfig);
    dialog.run(instance, parent);
}

/**
 * Tworzy okno, pobiera dane z API i obsługuje komunikaty do zamknięcia.
 */
void TransactionReportDialog::run(HINSTANCE instance, HWND parent) {
    static bool classRegistered = false;
    if (!classRegistered) {
        WNDCLASSW windowClass{};
        windowClass.lpfnWndProc = &TransactionReportDialog::windowProcedure;
        windowClass.hInstance = instance;
        windowClass.lpszClassName = dialogClassName;
        windowClass.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
        windowClass.hbrBackground =
            reinterpret_cast<HBRUSH>(static_cast<INT_PTR>(COLOR_BTNFACE + 1));
        if (RegisterClassW(&windowClass) == 0) {
            MessageBoxW(
                parent, L"Nie udało się utworzyć okna raportu.",
                L"Raport transakcji", MB_OK | MB_ICONERROR);
            return;
        }
        classRegistered = true;
    }

    // Backend: katalog i liczności pobieramy przed pokazaniem okna.
    std::string catalogError;
    if (!CandleHistoryClient::fetchTransactionExportCatalog(
            catalog_, catalogError)) {
        MessageBoxW(
            parent, toWide(catalogError).c_str(), L"Raport transakcji",
            MB_OK | MB_ICONERROR);
        return;
    }
    const HCURSOR previousCursor = SetCursor(LoadCursorW(nullptr, MAKEINTRESOURCEW(32514)));
    if (!CandleHistoryClient::countTransactionExport(
            baseConfig_, transactionCount_, signalCount_, countError_)) {
        transactionCount_ = 0;
        signalCount_ = 0;
    }
    SetCursor(previousCursor);

    RECT windowRect{0, 0, clientWidth, clientHeight};
    constexpr DWORD style = WS_POPUP | WS_CAPTION | WS_SYSMENU;
    AdjustWindowRectEx(&windowRect, style, FALSE, WS_EX_DLGMODALFRAME);
    RECT parentRect{};
    GetWindowRect(parent, &parentRect);
    const int width = windowRect.right - windowRect.left;
    const int height = windowRect.bottom - windowRect.top;
    const int x = parentRect.left +
                  std::max<LONG>(0, (parentRect.right - parentRect.left - width) / 2);
    const int y = parentRect.top +
                  std::max<LONG>(0, (parentRect.bottom - parentRect.top - height) / 2);

    window_ = CreateWindowExW(
        WS_EX_DLGMODALFRAME, dialogClassName, L"Generator raportu transakcji",
        style, x, y, width, height, parent, nullptr, instance, this);
    if (window_ == nullptr) {
        MessageBoxW(
            parent, L"Nie udało się utworzyć okna raportu.",
            L"Raport transakcji", MB_OK | MB_ICONERROR);
        return;
    }

    // Okno nadrzędne jest blokowane, aby filtry nie zmieniły się w trakcie raportu.
    EnableWindow(parent, FALSE);
    ShowWindow(window_, SW_SHOW);
    UpdateWindow(window_);

    MSG message{};
    while (running_ && GetMessageW(&message, nullptr, 0, 0) > 0) {
        if (!IsDialogMessageW(window_, &message)) {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
    if (running_) {
        // GetMessage zwrócił WM_QUIT: przekazujemy go dalej do głównej pętli.
        PostQuitMessage(static_cast<int>(message.wParam));
    }
    EnableWindow(parent, TRUE);
    SetForegroundWindow(parent);
}

/**
 * Przekazuje komunikaty do instancji zapisanej w danych okna.
 */
LRESULT CALLBACK TransactionReportDialog::windowProcedure(
    HWND window, UINT message, WPARAM wParam, LPARAM lParam) {
    if (message == WM_NCCREATE) {
        const auto* createData = reinterpret_cast<const CREATESTRUCTW*>(lParam);
        auto* self =
            static_cast<TransactionReportDialog*>(createData->lpCreateParams);
        self->window_ = window;
        SetWindowLongPtrW(window, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(self));
    }
    auto* self = reinterpret_cast<TransactionReportDialog*>(
        GetWindowLongPtrW(window, GWLP_USERDATA));
    if (self == nullptr) {
        return DefWindowProcW(window, message, wParam, lParam);
    }
    return self->handleMessage(message, wParam, lParam);
}

/**
 * Obsługuje tworzenie okna, rysowanie listy i kliknięcia przycisków.
 */
LRESULT TransactionReportDialog::handleMessage(
    UINT message, WPARAM wParam, LPARAM lParam) {
    switch (message) {
    case WM_CREATE:
        return createControls() ? 0 : -1;
    case WM_MEASUREITEM: {
        auto* measure = reinterpret_cast<MEASUREITEMSTRUCT*>(lParam);
        if (measure->CtlID == static_cast<UINT>(metricListId)) {
            measure->itemHeight = metricItemHeight;
            return TRUE;
        }
        break;
    }
    case WM_DRAWITEM: {
        const auto* item = reinterpret_cast<const DRAWITEMSTRUCT*>(lParam);
        if (item->CtlID == static_cast<UINT>(metricListId)) {
            drawMetricItem(*item);
            return TRUE;
        }
        break;
    }
    case WM_CTLCOLORSTATIC:
        // Linia statusu jest rysowana na tle okna, bez białych pól.
        SetBkMode(reinterpret_cast<HDC>(wParam), TRANSPARENT);
        return reinterpret_cast<LRESULT>(GetSysColorBrush(COLOR_BTNFACE));
    case WM_COMMAND: {
        const int controlId = LOWORD(wParam);
        const int notification = HIWORD(wParam);
        if (controlId == closeButtonId && notification == BN_CLICKED) {
            DestroyWindow(window_);
            return 0;
        }
        if (controlId == pdfButtonId && notification == BN_CLICKED) {
            exportFile(false);
            return 0;
        }
        if (controlId == llmButtonId && notification == BN_CLICKED) {
            exportFile(true);
            return 0;
        }
        if ((controlId >= groupComboBaseId &&
             controlId < groupComboBaseId + maximumGroupLevels &&
             notification == CBN_SELCHANGE) ||
            (controlId == metricListId && notification == LBN_SELCHANGE)) {
            updateSummary();
            return 0;
        }
        break;
    }
    case WM_CLOSE:
        DestroyWindow(window_);
        return 0;
    case WM_DESTROY:
        running_ = false;
        return 0;
    default:
        break;
    }
    return DefWindowProcW(window_, message, wParam, lParam);
}

// Front: tworzenie kontrolek okna konfiguracji.
bool TransactionReportDialog::createControls() {
    font_ = static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT));
    const HINSTANCE instance =
        reinterpret_cast<HINSTANCE>(GetWindowLongPtrW(window_, GWLP_HINSTANCE));
    std::vector<HWND> created;

    const auto make = [&](const wchar_t* className, const wchar_t* text,
                          DWORD style, DWORD exStyle, int x, int y, int w,
                          int h, int id) {
        const HWND control = CreateWindowExW(
            exStyle, className, text, WS_CHILD | WS_VISIBLE | style, x, y, w, h,
            window_, reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)),
            instance, nullptr);
        if (control != nullptr) {
            SendMessageW(control, WM_SETFONT,
                         reinterpret_cast<WPARAM>(font_), TRUE);
        }
        created.push_back(control);
        return control;
    };

    make(L"STATIC", L"Grupuj według (kolejne poziomy podziału raportu):",
         SS_LEFT, 0, 12, 10, 530, 18, -1);
    for (int level = 0; level < maximumGroupLevels; ++level) {
        const int rowY = 34 + level * 30;
        const std::wstring label =
            L"Poziom " + std::to_wstring(level + 1) + L":";
        make(L"STATIC", label.c_str(), SS_LEFT, 0, 12, rowY + 4, 60, 18, -1);
        const HWND combo = make(
            L"COMBOBOX", L"", CBS_DROPDOWNLIST | WS_VSCROLL | WS_TABSTOP, 0,
            76, rowY, 320, 240, groupComboBaseId + level);
        groupCombos_[level] = combo;
        if (combo == nullptr) {
            continue;
        }
        SendMessageW(combo, CB_ADDSTRING, 0,
                     reinterpret_cast<LPARAM>(L"(brak)"));
        for (const TransactionExportOption& dimension : catalog_.dimensions) {
            SendMessageW(combo, CB_ADDSTRING, 0,
                         reinterpret_cast<LPARAM>(toWide(dimension.label).c_str()));
        }
        SendMessageW(combo, CB_SETCURSEL, 0, 0);
    }

    make(L"STATIC",
         L"Analizowane wartości (dla każdej liczona średnia i suma):",
         SS_LEFT, 0, 12, 126, 530, 18, -1);
    metricList_ = make(
        L"LISTBOX", L"",
        WS_BORDER | WS_VSCROLL | WS_TABSTOP | LBS_MULTIPLESEL | LBS_NOTIFY |
            LBS_OWNERDRAWFIXED | LBS_HASSTRINGS | LBS_NOINTEGRALHEIGHT,
        0, 12, 148, 536, 190, metricListId);
    if (metricList_ != nullptr) {
        for (const TransactionExportOption& metric : catalog_.metrics) {
            SendMessageW(metricList_, LB_ADDSTRING, 0,
                         reinterpret_cast<LPARAM>(toWide(metric.label).c_str()));
        }
    }

    // Front: wybór wariantów TP/SL zestawianych w PDF (CSV zawiera wszystkie).
    make(L"STATIC",
         L"Warianty TP/SL w raporcie PDF (CSV dla LLM zawsze zawiera wszystkie):",
         SS_LEFT, 0, 12, 344, 536, 18, -1);
    for (std::size_t index = 0; index < variantCount; ++index) {
        const int column = static_cast<int>(index % 3);
        const int row = static_cast<int>(index / 3);
        variantChecks_[index] = make(
            L"BUTTON", variantOptions[index].label,
            BS_AUTOCHECKBOX | WS_TABSTOP, 0, 12 + column * 180,
            364 + row * 22, 178, 20, variantCheckBaseId + static_cast<int>(index));
        const bool preselected = std::find(
            baseConfig_.variants.begin(), baseConfig_.variants.end(),
            variantOptions[index].key) != baseConfig_.variants.end();
        if (variantChecks_[index] != nullptr) {
            SendMessageW(variantChecks_[index], BM_SETCHECK,
                         preselected ? BST_CHECKED : BST_UNCHECKED, 0);
        }
    }

    reasonsCheckbox_ = make(
        L"BUTTON", L"Dołącz uzasadnienia decyzji AI do paczki dla LLM (większy plik)",
        BS_AUTOCHECKBOX | WS_TABSTOP, 0, 12, 412, 536, 20, reasonsCheckboxId);
    summaryLabel_ = make(
        L"STATIC", L"", SS_LEFT, 0, 12, 438, 536, 52, summaryLabelId);
    statusLabel_ = make(
        L"STATIC", L"", SS_LEFT, 0, 12, 494, 536, 34, statusLabelId);
    pdfButton_ = make(
        L"BUTTON", L"Eksport PDF", BS_PUSHBUTTON | WS_TABSTOP, 0,
        12, 530, 160, 28, pdfButtonId);
    llmButton_ = make(
        L"BUTTON", L"Eksport CSV dla LLM (ZIP)", BS_PUSHBUTTON | WS_TABSTOP, 0,
        180, 530, 210, 28, llmButtonId);
    make(L"BUTTON", L"Zamknij", BS_PUSHBUTTON | WS_TABSTOP, 0,
         468, 530, 80, 28, closeButtonId);

    if (std::find(created.begin(), created.end(), nullptr) != created.end()) {
        return false;
    }
    updateSummary();
    if (!countError_.empty()) {
        setStatus("Nie udało się policzyć rekordów: " + countError_);
    } else if (transactionCount_ == 0) {
        setStatus("Brak transakcji spełniających filtry – raport będzie pusty.");
    }
    return true;
}

/**
 * Rysuje pozycję listy z polem wyboru i kolorem wartości.
 */
void TransactionReportDialog::drawMetricItem(const DRAWITEMSTRUCT& item) const {
    if (item.itemID == static_cast<UINT>(-1)) {
        return;
    }
    const bool selected = (item.itemState & ODS_SELECTED) != 0;
    const HBRUSH background = CreateSolidBrush(
        selected ? RGB(225, 235, 250) : RGB(255, 255, 255));
    FillRect(item.hDC, &item.rcItem, background);
    DeleteObject(background);

    const std::size_t index = item.itemID;
    const COLORREF color = index < catalog_.metrics.size()
        ? parseColor(catalog_.metrics[index].color)
        : RGB(0, 0, 0);
    const std::wstring label =
        std::wstring(selected ? L"[x]  " : L"[ ]  ") +
        (index < catalog_.metrics.size()
             ? toWide(catalog_.metrics[index].label)
             : std::wstring());
    SetBkMode(item.hDC, TRANSPARENT);
    SetTextColor(item.hDC, color);
    RECT textRect = item.rcItem;
    textRect.left += 6;
    DrawTextW(item.hDC, label.c_str(), static_cast<int>(label.size()),
              &textRect, DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX);
}

// Backend: odczyt wyborów użytkownika i walidacja konfiguracji.
bool TransactionReportDialog::collectConfig(
    TransactionExportConfig& config, std::string& error) const {
    config = baseConfig_;
    config.groupBy.clear();
    config.metrics.clear();

    for (const HWND combo : groupCombos_) {
        const LRESULT selection = SendMessageW(combo, CB_GETCURSEL, 0, 0);
        if (selection <= 0) {
            continue;
        }
        const std::string& key =
            catalog_.dimensions[static_cast<std::size_t>(selection) - 1].key;
        if (std::find(config.groupBy.begin(), config.groupBy.end(), key) !=
            config.groupBy.end()) {
            error = "Ten sam wymiar grupowania wybrano więcej niż raz.";
            return false;
        }
        config.groupBy.push_back(key);
    }

    const LRESULT selectedCount =
        SendMessageW(metricList_, LB_GETSELCOUNT, 0, 0);
    if (selectedCount > 0) {
        std::vector<int> indexes(static_cast<std::size_t>(selectedCount));
        SendMessageW(metricList_, LB_GETSELITEMS,
                     static_cast<WPARAM>(selectedCount),
                     reinterpret_cast<LPARAM>(indexes.data()));
        for (const int index : indexes) {
            config.metrics.push_back(
                catalog_.metrics[static_cast<std::size_t>(index)].key);
        }
    }
    config.includeReasons =
        SendMessageW(reasonsCheckbox_, BM_GETCHECK, 0, 0) == BST_CHECKED;
    config.variants.clear();
    for (std::size_t index = 0; index < variantCount; ++index) {
        if (SendMessageW(variantChecks_[index], BM_GETCHECK, 0, 0) ==
            BST_CHECKED) {
            config.variants.push_back(variantOptions[index].key);
        }
    }
    if (config.variants.empty()) {
        error = "Wybierz co najmniej jeden wariant TP/SL.";
        return false;
    }
    return true;
}

// Mix: opis konfiguracji zależy od wyborów i od danych z API.
void TransactionReportDialog::updateSummary() {
    TransactionExportConfig config;
    std::string error;
    std::string text = "Zakres: " + baseConfig_.startDate + " – " +
                       baseConfig_.endDate + "   |   Filtry: " +
                       std::to_string(baseConfig_.filters.size()) +
                       " kolumn\r\nRekordy: " +
                       std::to_string(transactionCount_) + " transakcji, " +
                       std::to_string(signalCount_) +
                       " sygnałów (bez rekordów w toku)\r\n";
    if (!collectConfig(config, error)) {
        text += error;
    } else {
        text += "Grupowanie: ";
        if (config.groupBy.empty()) {
            text += "brak (jedno zestawienie)";
        }
        for (std::size_t index = 0; index < config.groupBy.size(); ++index) {
            const auto dimension = std::find_if(
                catalog_.dimensions.begin(), catalog_.dimensions.end(),
                [&](const TransactionExportOption& option) {
                    return option.key == config.groupBy[index];
                });
            text += (index == 0 ? "" : " → ") +
                    (dimension == catalog_.dimensions.end()
                         ? config.groupBy[index]
                         : dimension->label);
        }
        text += "   |   Wartości: " + std::to_string(config.metrics.size());
    }
    SetWindowTextW(summaryLabel_, toWide(text).c_str());
}

// Mix: pobranie pliku z API i zapis na dysku.
void TransactionReportDialog::exportFile(bool llmArchive) {
    TransactionExportConfig config;
    std::string error;
    if (!collectConfig(config, error)) {
        setStatus(error);
        return;
    }
    if (!llmArchive && config.metrics.empty()) {
        setStatus("Raport PDF wymaga wybrania co najmniej jednej wartości.");
        return;
    }

    const std::wstring defaultName =
        std::wstring(llmArchive ? L"dane_llm_" : L"raport_transakcji_") +
        dateRangeSuffix(config) + (llmArchive ? L".zip" : L".pdf");
    const std::wstring path = askForSavePath(window_, defaultName, !llmArchive);
    if (path.empty()) {
        return;
    }

    setStatus("Generowanie pliku – to może potrwać kilka minut...");
    EnableWindow(pdfButton_, FALSE);
    EnableWindow(llmButton_, FALSE);
    UpdateWindow(window_);
    const HCURSOR previousCursor = SetCursor(LoadCursorW(nullptr, MAKEINTRESOURCEW(32514)));

    std::string content;
    const bool downloaded = CandleHistoryClient::downloadTransactionExport(
        config, llmArchive, content, error);

    SetCursor(previousCursor);
    EnableWindow(pdfButton_, TRUE);
    EnableWindow(llmButton_, TRUE);
    if (!downloaded) {
        ErrorLogger::error("Eksport raportu transakcji nie powiódł się: " + error);
        setStatus("Eksport nie powiódł się: " + error);
        return;
    }
    if (!writeBinaryFile(path, content)) {
        setStatus("Nie udało się zapisać pliku w wybranej lokalizacji.");
        return;
    }
    SetWindowTextW(statusLabel_, (L"Zapisano plik: " + path).c_str());
    if (!llmArchive &&
        MessageBoxW(window_, L"Raport zapisano. Czy otworzyć plik PDF?",
                    L"Raport transakcji", MB_YESNO | MB_ICONQUESTION) == IDYES) {
        ShellExecuteW(nullptr, L"open", path.c_str(), nullptr, nullptr,
                      SW_SHOWNORMAL);
    }
}

// Front: linia statusu okna.
void TransactionReportDialog::setStatus(const std::string& text) {
    SetWindowTextW(statusLabel_, toWide(text).c_str());
}
