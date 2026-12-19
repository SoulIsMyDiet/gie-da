#pragma once

#include <string>
#include <vector>

/**
 * Rodzaje widoków, między którymi użytkownik może nawigować.
 */
enum class ViewKind {
    SignalsList,
    TransactionsList,
    SignalDetails,
    TransactionDetails
};

/**
 * Opis miejsca w aplikacji: rodzaj widoku oraz (dla szczegółów) identyfikator.
 * Stan list (filtry, sortowanie, strona) pozostaje w samych stronach,
 * dlatego lokalizacja go nie kopiuje.
 */
struct ViewLocation {
    ViewKind kind = ViewKind::SignalsList;
    std::string id;
};

/**
 * Backend: stos historii nawigacji ("dokąd wraca przycisk Powrót").
 * Przechowuje wyłącznie widoki leżące POD aktualnym widokiem.
 * Klasa nie zależy od Windows, dzięki czemu można ją testować osobno.
 */
class NavigationHistory {
public:
    /**
     * Zapamiętuje widok, z którego użytkownik właśnie wychodzi.
     * @param location Widok, do którego ma prowadzić kolejny Powrót.
     */
    void push(const ViewLocation& location);

    /**
     * Zdejmuje ostatnio zapamiętany widok.
     * @param location Otrzymuje widok docelowy powrotu.
     * @return false, gdy historia jest pusta (location nie jest zmieniane).
     */
    bool pop(ViewLocation& location);

    /** @return true, gdy nie ma dokąd wrócić. */
    bool empty() const;

    /** Czyści historię (np. po wejściu do widoku z głównego menu). */
    void clear();

    /** @return Liczba zapamiętanych widoków. */
    std::size_t size() const;

private:
    std::vector<ViewLocation> stack_;
    // Ograniczenie chroni przed nieskończonym rozrastaniem się historii
    // przy wielokrotnym przechodzeniu sygnał <-> transakcja.
    static constexpr std::size_t maxDepth_ = 64;
};
