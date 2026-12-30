#include "CTraderMenu.h"

#include <shellapi.h>

#include "CTraderApiClient.h"
#include "ErrorLogger.h"

#include <string>
#include <vector>

namespace {

constexpr int authorizeCommandId = 1601;
constexpr int chooseAccountCommandId = 1602;
constexpr int statusCommandId = 1603;
constexpr int firstAccountItemId = 1;
constexpr wchar_t dialogTitle[] = L"cTrader";
constexpr char authorizationPrefix[] = "https://id.ctrader.com/";

/** Zamienia UTF-8 na tekst Windows; błędne dane dają pusty wynik. */
std::wstring toWide(const std::string& text) {
    const int length = MultiByteToWideChar(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    std::wstring result(static_cast<std::size_t>(length), L'\0');
    MultiByteToWideChar(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
        result.data(), length);
    return result;
}

/** Zapisuje błąd w logu i pokazuje go użytkownikowi. Front. */
void showError(HWND owner, const std::string& error) {
    ErrorLogger::error(error);
    MessageBoxW(owner, toWide(error).c_str(), dialogTitle, MB_ICONERROR);
}

/** Pokazuje informację dla użytkownika. Front. */
void showInformation(HWND owner, const std::wstring& message) {
    MessageBoxW(owner, message.c_str(), dialogTitle, MB_ICONINFORMATION);
}

/**
 * Pokazuje kursor oczekiwania, dopóki obiekt istnieje. Front.
 */
struct WaitCursor {
    HCURSOR previous{SetCursor(LoadCursor(nullptr, IDC_WAIT))};
    ~WaitCursor() { SetCursor(previous); }
};

} // namespace

// Front
bool CTraderMenu::appendTo(HMENU applicationMenu) {
    HMENU menu = CreatePopupMenu();
    if (menu == nullptr) {
        return false;
    }
    if (!AppendMenuW(
            menu, MF_STRING, authorizeCommandId,
            L"Autoryzuj w przeglądarce") ||
        !AppendMenuW(
            menu, MF_STRING, chooseAccountCommandId, L"Wybierz rachunek") ||
        !AppendMenuW(menu, MF_STRING, statusCommandId, L"Stan połączenia") ||
        !AppendMenuW(
            applicationMenu, MF_POPUP, reinterpret_cast<UINT_PTR>(menu),
            L"cTrader")) {
        DestroyMenu(menu);
        return false;
    }
    return true;
}

// Mix
bool CTraderMenu::handleCommand(HWND owner, int commandId) {
    switch (commandId) {
        case authorizeCommandId:
            authorize(owner);
            return true;
        case chooseAccountCommandId:
            chooseAccount(owner);
            return true;
        case statusCommandId:
            showStatus(owner);
            return true;
        default:
            return false;
    }
}

// Mix
void CTraderMenu::authorize(HWND owner) {
    std::string url;
    std::string error;
    if (!CTraderApiClient::startAuthorization(url, error)) {
        showError(owner, error);
        return;
    }
    // Otwieramy tylko stronę cTrader, nigdy dowolny tekst z odpowiedzi.
    if (url.rfind(authorizationPrefix, 0) != 0) {
        showError(owner, "API zwróciło nieprawidłowy adres logowania.");
        return;
    }
    const auto result = reinterpret_cast<INT_PTR>(ShellExecuteW(
        owner, L"open", toWide(url).c_str(), nullptr, nullptr, SW_SHOWNORMAL));
    if (result <= 32) {
        showError(owner, "Nie udało się otworzyć przeglądarki.");
    }
}

// Mix
void CTraderMenu::chooseAccount(HWND owner) {
    std::vector<CTraderAccount> accounts;
    std::string error;
    bool loaded = false;
    {
        const WaitCursor cursor;
        loaded = CTraderApiClient::fetchAccounts(accounts, error);
    }
    if (!loaded) {
        showError(owner, error);
        return;
    }
    if (accounts.empty()) {
        showInformation(
            owner, L"Brak rachunków w wybranym środowisku (demo/live).");
        return;
    }

    HMENU list = CreatePopupMenu();
    if (list == nullptr) {
        showError(owner, "Nie udało się utworzyć listy rachunków.");
        return;
    }
    for (std::size_t index = 0; index < accounts.size(); ++index) {
        const std::wstring label = toWide(
            accounts[index].brokerName + " - rachunek " +
            accounts[index].login);
        AppendMenuW(
            list, MF_STRING | (accounts[index].selected ? MF_CHECKED : 0),
            firstAccountItemId + index, label.c_str());
    }
    POINT cursor{};
    GetCursorPos(&cursor);
    const int choice = TrackPopupMenu(
        list, TPM_RETURNCMD | TPM_LEFTALIGN, cursor.x, cursor.y, 0, owner,
        nullptr);
    DestroyMenu(list);
    if (choice < firstAccountItemId) {
        return;
    }

    const auto& account =
        accounts[static_cast<std::size_t>(choice - firstAccountItemId)];
    bool saved = false;
    {
        const WaitCursor waitCursor;
        saved = CTraderApiClient::selectAccount(account.id, error);
    }
    if (!saved) {
        showError(owner, error);
        return;
    }
    showInformation(owner, L"Wybrano rachunek " + toWide(account.login) + L".");
}

// Mix
void CTraderMenu::showStatus(HWND owner) {
    CTraderStatus status;
    std::string error;
    if (!CTraderApiClient::fetchStatus(status, error)) {
        showError(owner, error);
        return;
    }
    std::wstring message =
        L"Środowisko: " + toWide(status.environment) +
        L"\nAutoryzacja: " + (status.authorized ? L"tak" : L"nie") +
        L"\nRachunek: " +
        (status.accountLogin.empty() ? std::wstring(L"nie wybrano")
                                     : toWide(status.accountLogin));
    if (!status.message.empty()) {
        message += L"\n\n" + toWide(status.message);
    }
    showInformation(owner, message);
}
