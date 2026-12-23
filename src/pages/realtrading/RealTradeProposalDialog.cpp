#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "RealTradeProposalDialog.h"
#include "AmountParser.h"
#include "TextConversion.h"
#include "../WindowScale.h"

#include <chrono>
#include <cstdio>
#include <utility>

namespace {

constexpr wchar_t dialogClassName[] = L"GieDaRealTradeProposal";
constexpr int approveButtonId = 4501;
constexpr int declineButtonId = 4502;
constexpr UINT_PTR refreshTimerId = 1;
constexpr UINT refreshTimerIntervalMs = 500;
// Cena jest odświeżana co ok. 5 s; po 15 s bez nowego ticka uznajemy ją za nieaktualną.
constexpr ULONGLONG quoteRefreshIntervalMs = 5000;
constexpr std::int64_t maximumQuoteAgeMs = 15000;
// Krótka blokada przycisków po pokazaniu nowej propozycji (ochrona przed przypadkowym klikiem).
constexpr ULONGLONG buttonLockMs = 1500;
constexpr int clientWidth = 560;
constexpr int margin = 14;
constexpr int rowHeight = 22;
constexpr int captionWidth = 210;

/**
 * Zwraca bieżący czas UTC w milisekundach od 1970.
 */
std::int64_t nowUtcMs() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(
               std::chrono::system_clock::now().time_since_epoch())
        .count();
}

/**
 * Formatuje cenę bez zbędnych zer na końcu (np. 101.25).
 */
std::wstring formatPrice(double value) {
    char buffer[64];
    std::snprintf(buffer, sizeof(buffer), "%.10f", value);
    std::string text = buffer;
    while (!text.empty() && text.back() == '0') {
        text.pop_back();
    }
    if (!text.empty() && text.back() == '.') {
        text.pop_back();
    }
    return TextConversion::utf8ToWide(text);
}

/**
 * Zamienia czas UTC (ms od 1970) na tekst w czasie lokalnym HH:MM:SS.
 */
std::wstring formatLocalTime(std::int64_t utcMs) {
    constexpr std::int64_t unixToFileTime100ns = 116444736000000000LL;
    const std::int64_t value = utcMs * 10000 + unixToFileTime100ns;
    FILETIME fileTime{
        static_cast<DWORD>(value & 0xFFFFFFFF),
        static_cast<DWORD>(value >> 32)};
    SYSTEMTIME utc{};
    SYSTEMTIME local{};
    if (!FileTimeToSystemTime(&fileTime, &utc) ||
        !SystemTimeToTzSpecificLocalTime(nullptr, &utc, &local)) {
        return L"?";
    }
    wchar_t buffer[16];
    std::swprintf(
        buffer, 16, L"%02u:%02u:%02u", local.wHour, local.wMinute,
        local.wSecond);
    return buffer;
}

/**
 * Tworzy kontrolkę potomną z domyślną czcionką systemową.
 */
HWND createChild(
    HWND window, HINSTANCE instance, const wchar_t* className,
    const wchar_t* text, DWORD style, int x, int y, int width, int height,
    int id = 0) {
    HWND control = CreateWindowExW(
        0, className, text, WS_CHILD | WS_VISIBLE | style,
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
 * Ustawia tekst kontrolki.
 */
void setText(HWND control, const std::wstring& text) {
    SetWindowTextW(control, text.c_str());
}

} // namespace

void RealTradeProposalDialog::configure(
    HINSTANCE instance, HWND owner, QuoteProvider quoteProvider,
    Callbacks callbacks) {
    instance_ = instance;
    owner_ = owner;
    quoteProvider_ = std::move(quoteProvider);
    callbacks_ = std::move(callbacks);
}

bool RealTradeProposalDialog::createWindowIfNeeded() {
    if (window_ != nullptr) {
        return true;
    }
    WNDCLASSW windowClass{};
    windowClass.lpfnWndProc = windowProcedure;
    windowClass.hInstance = instance_;
    windowClass.lpszClassName = dialogClassName;
    windowClass.hCursor = LoadCursor(nullptr, IDC_ARROW);
    windowClass.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_BTNFACE + 1);
    if (RegisterClassW(&windowClass) == 0 &&
        GetLastError() != ERROR_CLASS_ALREADY_EXISTS) {
        return false;
    }
    window_ = CreateWindowExW(
        WS_EX_TOPMOST, dialogClassName, L"Propozycja rzeczywistej transakcji",
        WS_POPUP | WS_CAPTION | WS_SYSMENU, CW_USEDEFAULT, CW_USEDEFAULT,
        100, 100, owner_, nullptr, instance_, this);
    if (window_ == nullptr) {
        return false;
    }

    // Front: sekcje i wiersze "podpis + wartość".
    struct Row {
        const wchar_t* caption;
        int field;  // -1 oznacza nagłówek sekcji
    };
    const Row rows[] = {
        {L"Sygnał", -1},
        {L"Instrument", Instrument},
        {L"Kierunek", Direction},
        {L"Algorytm", Algorithm},
        {L"AI weryfikujące", AiName},
        {L"Decyzja AI", AiDecision},
        {L"Wersja promptu", PromptVersion},
        {L"Czas sygnału", SignalTime},
        {L"Cena wejścia (symulacja)", SimEntry},
        {L"Take Profit (symulacja)", SimTakeProfit},
        {L"Stop Loss (symulacja)", SimStopLoss},
        {L"Aktualne dane rynkowe", -1},
        {L"Bid / Ask", BidAsk},
        {L"Ostatnia aktualizacja", LastUpdate},
        {L"Stan danych", DataStatus},
        {L"Proponowane poziomy (przeliczone na bieżącą cenę)", -1},
        {L"Cena wejścia", ProposedEntry},
        {L"Take Profit", ProposedTakeProfit},
        {L"Stop Loss", ProposedStopLoss},
    };
    int y = margin;
    // Front: baner z rodzajem konta (PAPER/LIVE), zawsze widoczny na górze.
    environmentLabel_ = createChild(
        window_, instance_, L"STATIC", L"", SS_CENTER | SS_CENTERIMAGE,
        margin, y, clientWidth - 2 * margin, rowHeight + 4);
    y += rowHeight + 8;
    for (const Row& row : rows) {
        if (row.field < 0) {
            y += 4;
            createChild(
                window_, instance_, L"STATIC", row.caption, SS_LEFT, margin,
                y, clientWidth - 2 * margin, rowHeight);
        } else {
            createChild(
                window_, instance_, L"STATIC", row.caption, SS_LEFT,
                margin + 12, y, captionWidth, rowHeight);
            fields_[static_cast<std::size_t>(row.field)] = createChild(
                window_, instance_, L"STATIC", L"", SS_LEFT | SS_ENDELLIPSIS,
                margin + 12 + captionWidth, y,
                clientWidth - 2 * margin - 12 - captionWidth, rowHeight);
        }
        y += rowHeight;
    }
    y += 8;
    createChild(
        window_, instance_, L"STATIC", L"Kwota na transakcję (PLN)", SS_LEFT,
        margin, y + 3, captionWidth, rowHeight);
    amountEdit_ = createChild(
        window_, instance_, L"EDIT", L"", WS_BORDER | WS_TABSTOP | ES_AUTOHSCROLL,
        margin + captionWidth, y, 120, rowHeight + 2);
    queueLabel_ = createChild(
        window_, instance_, L"STATIC", L"", SS_RIGHT,
        margin + captionWidth + 130, y + 3,
        clientWidth - 2 * margin - captionWidth - 130, rowHeight);
    y += rowHeight + 12;
    messageLabel_ = createChild(
        window_, instance_, L"STATIC", L"", SS_LEFT, margin, y,
        clientWidth - 2 * margin, 2 * rowHeight);
    y += 2 * rowHeight + 10;
    approveButton_ = createChild(
        window_, instance_, L"BUTTON", L"Zgoda",
        BS_PUSHBUTTON | WS_TABSTOP, margin, y, 150, 32, approveButtonId);
    declineButton_ = createChild(
        window_, instance_, L"BUTTON", L"Anuluj",
        BS_PUSHBUTTON | WS_TABSTOP, clientWidth - margin - 150, y, 150, 32,
        declineButtonId);
    y += 32 + margin;

    for (HWND field : fields_) {
        if (field == nullptr) {
            DestroyWindow(window_);
            window_ = nullptr;
            return false;
        }
    }
    if (amountEdit_ == nullptr || approveButton_ == nullptr ||
        declineButton_ == nullptr || messageLabel_ == nullptr ||
        queueLabel_ == nullptr || environmentLabel_ == nullptr) {
        DestroyWindow(window_);
        window_ = nullptr;
        return false;
    }

    RECT bounds{
        0, 0, WindowScale::size(window_, clientWidth),
        WindowScale::size(window_, y)};
    AdjustWindowRectEx(
        &bounds, WS_POPUP | WS_CAPTION | WS_SYSMENU, FALSE, WS_EX_TOPMOST);
    RECT ownerBounds{};
    GetWindowRect(owner_, &ownerBounds);
    const int width = bounds.right - bounds.left;
    const int height = bounds.bottom - bounds.top;
    SetWindowPos(
        window_, HWND_TOPMOST,
        ownerBounds.left + (ownerBounds.right - ownerBounds.left - width) / 2,
        ownerBounds.top + (ownerBounds.bottom - ownerBounds.top - height) / 2,
        width, height, SWP_NOACTIVATE);
    return true;
}

bool RealTradeProposalDialog::show(
    const RealTradeProposal& proposal, std::size_t waitingCount) {
    if (!createWindowIfNeeded()) {
        return false;
    }
    proposal_ = proposal;
    waitingCount_ = waitingCount;
    busy_ = false;
    quote_ = LiveQuote{};
    levels_.reset();
    fillSignalFields();
    setText(amountEdit_, TextConversion::utf8ToWide(proposal.amountPln));
    setMessage("", false);
    refreshEnvironmentBanner();
    refreshQuote();
    refreshMarketDisplay();
    buttonsEnabledAtMs_ = GetTickCount64() + buttonLockMs;
    updateButtons();
    SetTimer(window_, refreshTimerId, refreshTimerIntervalMs, nullptr);
    ShowWindow(window_, SW_SHOWNORMAL);
    SetForegroundWindow(window_);
    return true;
}

void RealTradeProposalDialog::setWaitingCount(std::size_t waitingCount) {
    waitingCount_ = waitingCount;
    if (queueLabel_ == nullptr) {
        return;
    }
    setText(
        queueLabel_,
        waitingCount == 0
            ? L""
            : L"Kolejne propozycje w kolejce: " +
                  std::to_wstring(waitingCount));
}

void RealTradeProposalDialog::hide() {
    proposal_.reset();
    if (window_ != nullptr) {
        KillTimer(window_, refreshTimerId);
        ShowWindow(window_, SW_HIDE);
    }
}

void RealTradeProposalDialog::destroy() {
    proposal_.reset();
    if (window_ != nullptr) {
        KillTimer(window_, refreshTimerId);
        DestroyWindow(window_);
        window_ = nullptr;
    }
}

void RealTradeProposalDialog::fillSignalFields() {
    const RealTradeProposal& proposal = *proposal_;
    const auto text = [](const std::string& value) {
        return value.empty() ? std::wstring(L"brak danych")
                             : TextConversion::utf8ToWide(value);
    };
    std::string signalTime = proposal.signalDatetime;
    for (char& character : signalTime) {
        if (character == 'T') {
            character = ' ';
        }
    }
    setText(fields_[Instrument], text(proposal.product));
    setText(
        fields_[Direction],
        proposal.direction == TradeDirection::Long ? L"LONG" : L"SHORT");
    setText(fields_[Algorithm], text(proposal.algorithmName));
    setText(fields_[AiName], text(proposal.aiName));
    setText(fields_[AiDecision], text(proposal.aiDecision));
    setText(fields_[PromptVersion], text(proposal.promptVersion));
    setText(fields_[SignalTime], text(signalTime));
    setText(fields_[SimEntry], formatPrice(proposal.simulatedEntryPrice));
    setText(fields_[SimTakeProfit], formatPrice(proposal.simulatedTakeProfit));
    setText(fields_[SimStopLoss], formatPrice(proposal.simulatedStopLoss));
    setWaitingCount(waitingCount_);
    SetWindowTextW(
        window_,
        (L"Propozycja rzeczywistej transakcji #" +
         std::to_wstring(proposal.id))
            .c_str());
}

void RealTradeProposalDialog::refreshQuote() {
    lastQuoteReadAtMs_ = GetTickCount64();
    quote_ = quoteProvider_ ? quoteProvider_(proposal_->product) : LiveQuote{};
}

void RealTradeProposalDialog::refreshMarketDisplay() {
    if (!proposal_) {
        return;
    }
    const std::int64_t now = nowUtcMs();
    quoteStatus_ =
        TradePriceCalculator::evaluateQuote(quote_, now, maximumQuoteAgeMs);
    levels_.reset();
    levelsError_.clear();

    const bool hasPrices = quote_.bidAvailable && quote_.askAvailable;
    setText(
        fields_[BidAsk],
        hasPrices ? formatPrice(quote_.bid) + L" / " + formatPrice(quote_.ask)
                  : L"brak danych");
    if (quote_.receivedAtUtcMs > 0) {
        const std::int64_t ageSeconds =
            (now - quote_.receivedAtUtcMs) / 1000;
        setText(
            fields_[LastUpdate],
            formatLocalTime(quote_.receivedAtUtcMs) + L" (" +
                std::to_wstring(ageSeconds < 0 ? 0 : ageSeconds) +
                L" s temu)");
    } else {
        setText(fields_[LastUpdate], L"brak danych");
    }
    setText(
        fields_[DataStatus],
        TextConversion::utf8ToWide(
            TradePriceCalculator::describeStatus(quoteStatus_)));

    if (quoteStatus_ == QuoteStatus::Ok) {
        MarketLevels computed;
        if (TradePriceCalculator::computeLevels(
                *proposal_, quote_, computed, levelsError_)) {
            levels_ = computed;
        }
    }
    if (levels_) {
        setText(fields_[ProposedEntry], formatPrice(levels_->entryPrice));
        setText(fields_[ProposedTakeProfit], formatPrice(levels_->takeProfit));
        setText(fields_[ProposedStopLoss], formatPrice(levels_->stopLoss));
    } else {
        // Brak poziomów wyświetlamy jako brak danych, a nie jako zero.
        setText(fields_[ProposedEntry], L"brak aktualnych danych");
        setText(fields_[ProposedTakeProfit], L"—");
        setText(fields_[ProposedStopLoss], L"—");
        if (!levelsError_.empty()) {
            setMessage(levelsError_, true);
        }
    }
    updateButtons();
}

void RealTradeProposalDialog::refreshEnvironmentBanner() {
    EnvironmentInfo info;
    if (callbacks_.describeEnvironment) {
        info = callbacks_.describeEnvironment();
    }
    environmentIsLive_ = info.isLive;
    const std::wstring text = info.label.empty()
        ? std::wstring(L"KONTO NIEZNANE – brak połączenia z IB Gateway")
        : TextConversion::utf8ToWide(info.label);
    wchar_t current[256]{};
    GetWindowTextW(environmentLabel_, current, 256);
    if (text != current) {
        setText(environmentLabel_, text);
        InvalidateRect(environmentLabel_, nullptr, TRUE);
    }
}

void RealTradeProposalDialog::updateButtons() {
    const bool locked = GetTickCount64() < buttonsEnabledAtMs_;
    const bool expired = proposal_ && nowUtcMs() > proposal_->expiresAtUtcMs;
    if (expired && !messageIsProblem_) {
        setMessage("Propozycja wygasła – zgoda jest zablokowana.", true);
    }
    EnableWindow(approveButton_, !locked && !busy_ && !expired && levels_);
    EnableWindow(declineButton_, !busy_);
}

void RealTradeProposalDialog::setMessage(
    const std::string& message, bool isProblem) {
    messageIsProblem_ = isProblem && !message.empty();
    setText(messageLabel_, TextConversion::utf8ToWide(message));
    InvalidateRect(messageLabel_, nullptr, TRUE);
}

void RealTradeProposalDialog::onApprove() {
    if (!proposal_ || busy_) {
        return;
    }
    busy_ = true;
    updateButtons();
    // Backend: dalszy przebieg jest wykonywany na świeżych danych, nie na tych
    // z ostatniego odświeżenia okna.
    const auto finish = [this](const std::string& message) {
        busy_ = false;
        if (proposal_) {
            setMessage(message, true);
            updateButtons();
        }
    };

    std::string amount;
    if (!AmountParser::normalizePln(
            TextConversion::readControlText(amountEdit_), amount)) {
        finish(
            "Nieprawidłowa kwota. Wpisz wartość od 0,01 do 1 000 000 PLN "
            "(maksymalnie 2 miejsca po przecinku).");
        return;
    }
    if (nowUtcMs() > proposal_->expiresAtUtcMs) {
        finish("Propozycja wygasła – zgoda jest zablokowana.");
        return;
    }
    refreshQuote();
    refreshMarketDisplay();
    if (quoteStatus_ != QuoteStatus::Ok) {
        finish(
            TradePriceCalculator::describeStatus(quoteStatus_) +
            " Zlecenie nie zostało wysłane.");
        return;
    }
    if (!levels_) {
        finish(
            (levelsError_.empty() ? std::string("Nie można policzyć TP/SL.")
                                  : levelsError_) +
            " Zlecenie nie zostało wysłane.");
        return;
    }
    if (!callbacks_.approve) {
        finish(
            "Wysyłka zleceń do IBKR nie jest jeszcze dostępna w tej wersji. "
            "Żadne zlecenie nie zostało wysłane.");
        return;
    }
    ApprovalRequest request{*proposal_, amount, quote_, *levels_};
    // Przy koncie LIVE wymagamy osobnego, jawnego potwierdzenia rzeczywistych środków.
    refreshEnvironmentBanner();
    if (environmentIsLive_) {
        const std::wstring question =
            L"Za chwilę zostanie wysłane zlecenie na RZECZYWISTE konto LIVE.\n\n" +
            TextConversion::utf8ToWide(
                proposal_->product + " " +
                (proposal_->direction == TradeDirection::Long ? "LONG"
                                                              : "SHORT") +
                ", kwota " + amount + " PLN") +
            L"\n\nCzy na pewno wysłać zlecenie?";
        if (MessageBoxW(
                window_, question.c_str(), L"Konto LIVE – potwierdzenie",
                MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_TOPMOST) !=
            IDYES) {
            finish("Anulowano na etapie potwierdzenia LIVE. "
                   "Zlecenie nie zostało wysłane.");
            return;
        }
        if (!proposal_ || nowUtcMs() > proposal_->expiresAtUtcMs) {
            finish("Propozycja wygasła – zgoda jest zablokowana.");
            return;
        }
    }
    const ApprovalResult result = callbacks_.approve(request);
    if (!result.accepted) {
        finish(result.message);
    }
    // Przy akceptacji koordynator sam przechodzi do kolejnej propozycji.
}

void RealTradeProposalDialog::onDecline() {
    if (!proposal_ || busy_) {
        return;
    }
    // Kopia, bo wywołanie zwrotne może zmienić pokazywaną propozycję.
    const RealTradeProposal declined = *proposal_;
    busy_ = true;
    updateButtons();
    if (callbacks_.decline) {
        callbacks_.decline(declined);
    } else {
        hide();
    }
}

LRESULT CALLBACK RealTradeProposalDialog::windowProcedure(
    HWND window, UINT message, WPARAM wParam, LPARAM lParam) {
    if (message == WM_NCCREATE) {
        const auto* create = reinterpret_cast<const CREATESTRUCTW*>(lParam);
        SetWindowLongPtrW(
            window, GWLP_USERDATA,
            reinterpret_cast<LONG_PTR>(create->lpCreateParams));
        return DefWindowProcW(window, message, wParam, lParam);
    }
    auto* dialog = reinterpret_cast<RealTradeProposalDialog*>(
        GetWindowLongPtrW(window, GWLP_USERDATA));
    if (dialog == nullptr) {
        return DefWindowProcW(window, message, wParam, lParam);
    }
    switch (message) {
    case WM_COMMAND:
        if (LOWORD(wParam) == approveButtonId) {
            dialog->onApprove();
            return 0;
        }
        if (LOWORD(wParam) == declineButtonId) {
            dialog->onDecline();
            return 0;
        }
        break;
    case WM_TIMER:
        if (wParam == refreshTimerId && dialog->proposal_) {
            if (GetTickCount64() - dialog->lastQuoteReadAtMs_ >=
                quoteRefreshIntervalMs) {
                dialog->refreshQuote();
            }
            dialog->refreshEnvironmentBanner();
            dialog->refreshMarketDisplay();
        }
        return 0;
    case WM_CTLCOLORSTATIC:
        if (reinterpret_cast<HWND>(lParam) == dialog->environmentLabel_) {
            HDC deviceContext = reinterpret_cast<HDC>(wParam);
            static HBRUSH liveBrush = CreateSolidBrush(RGB(180, 0, 0));
            static HBRUSH otherBrush = CreateSolidBrush(RGB(220, 235, 220));
            SetBkMode(deviceContext, OPAQUE);
            if (dialog->environmentIsLive_) {
                SetTextColor(deviceContext, RGB(255, 255, 255));
                SetBkColor(deviceContext, RGB(180, 0, 0));
                return reinterpret_cast<LRESULT>(liveBrush);
            }
            SetTextColor(deviceContext, RGB(0, 90, 0));
            SetBkColor(deviceContext, RGB(220, 235, 220));
            return reinterpret_cast<LRESULT>(otherBrush);
        }
        if (reinterpret_cast<HWND>(lParam) == dialog->messageLabel_ &&
            dialog->messageIsProblem_) {
            HDC deviceContext = reinterpret_cast<HDC>(wParam);
            SetTextColor(deviceContext, RGB(180, 0, 0));
            SetBkMode(deviceContext, TRANSPARENT);
            return reinterpret_cast<LRESULT>(GetSysColorBrush(COLOR_BTNFACE));
        }
        break;
    case WM_CLOSE:
        // Zamknięcie okna jest równoznaczne z „Anuluj” – nic nie jest wysyłane.
        dialog->onDecline();
        return 0;
    default:
        break;
    }
    return DefWindowProcW(window, message, wParam, lParam);
}
