#pragma once

#include <windows.h>

/**
 * Menu "cTrader": autoryzacja, wybór rachunku i stan połączenia.
 * Działa niezależnie od integracji IBKR.
 */
class CTraderMenu {
public:
    /**
     * Dodaje menu "cTrader" do paska programu. Front.
     * @param applicationMenu Główne menu okna.
     * @return false, gdy Windows nie utworzył pozycji menu.
     */
    static bool appendTo(HMENU applicationMenu);

    /**
     * Obsługuje polecenie z menu. Mix.
     * @param owner Okno główne.
     * @param commandId Identyfikator polecenia.
     * @return true, gdy polecenie należało do menu cTrader.
     */
    static bool handleCommand(HWND owner, int commandId);

private:
    /** Pobiera adres logowania i otwiera go w przeglądarce. */
    static void authorize(HWND owner);

    /** Pokazuje listę rachunków pod kursorem i zapisuje wybór. */
    static void chooseAccount(HWND owner);

    /** Pokazuje okno ze stanem integracji. */
    static void showStatus(HWND owner);
};
