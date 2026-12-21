#pragma once

class AudioSignal {
public:
    /**
     * Odtwarza dwa piknięcia po zapisie sygnału, o ile dźwięki nie są wyciszone.
     * @return true, jeśli dźwięk odtworzono lub celowo wyciszono; false po błędzie odtwarzania.
     */
    static bool playSignalSaved();

    /**
     * Odtwarza dwa krótkie piknięcia zapowiadające propozycję rzeczywistej
     * transakcji. Działa niezależnie od wyciszenia pozostałych dźwięków,
     * bo użytkownik musi zauważyć propozycję. Dźwięk gra w osobnym wątku,
     * aby nie blokować okna; nakładające się wywołania są pomijane.
     * @return true, jeśli dźwięk został uruchomiony lub już trwa.
     */
    static bool playTradeProposal();
};
