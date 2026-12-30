# Dane rynkowe w MySQL

Projekt używa MySQL uruchomionego w Dockerze. Pobrane świece rynkowe są przechowywane w tabeli `candles`.

## Pierwsze uruchomienie

1. Zainstaluj Docker Desktop dla Windows, jeśli jeszcze go nie masz, i uruchom go. Poczekaj, aż Docker Desktop pokaże, że silnik działa.
2. Otwórz PowerShell w głównym folderze projektu i utwórz własny plik ustawień:

   ```powershell
   Copy-Item .env.example .env
   ```

3. Otwórz `.env` i zmień oba przykładowe hasła na własne, różne, długie hasła. Tego pliku nie należy udostępniać ani dodawać do repozytorium.
4. Zbuduj i uruchom bazę oraz lokalne API:

   ```powershell
   docker compose up -d --build
   ```

   Nazwa projektu Docker jest ustawiona na `gieda` w pliku Compose, więc zmiana nazwy folderu nie tworzy nowego, pustego wolumenu z bazą.

5. Sprawdź, czy API odpowiada:

   ```powershell
   Invoke-RestMethod http://localhost:8000/health
   ```

   Oczekiwany wynik to `status: ok`.
6. Uruchom aplikację giełdy w CLion. Aplikacja desktopowa nie pobiera już świec z Twelve Data. Istniejące rekordy w tabeli `candles` pozostają bez zmian. Nowe świece są odbierane przez IBKR po połączeniu z TWS lub IB Gateway i zapisywane w tabeli `candles_IBKR`.

## Testy API

Testy API uruchamiaj w osobnym kontenerze z Pythonem 3.12 i wymaganymi
zaleznosciami z `src/database/api/requirements-test.txt`. Nie trzeba instalowac
pakietow w lokalnym Pythonie:

```powershell
docker compose --profile test run --build --rm api-tests
```

Kontener montuje kod zrodlowy, wiec testuje aktualne pliki projektu.

## Codzienna obsługa

- Start po ponownym uruchomieniu komputera: uruchom Docker Desktop, a następnie wykonaj `docker compose up -d` w folderze projektu.
- Podgląd działania usług: `docker compose ps`.
- Logi lokalnego API: `docker compose logs -f price-history-api`.
- Zatrzymanie usług: `docker compose stop`. Zatrzymanie nie usuwa zapisanych danych.

## Pliki błędów

Ostrzeżenia i błędy API oraz aplikacji C++ są dopisywane do wspólnych plików
`logs/LogError-MM.YYYY`, na przykład `logs/LogError-11.2026`. Każdy wpis
zajmuje jedną linię i zawiera poziom (`[Warning]` lub `[Error]`), lokalną datę
i godzinę oraz komunikat. Nowy plik dla kolejnego miesiąca jest tworzony przy
starcie aplikacji/API albo przy pierwszym wpisie w nowym miesiącu. Starsze
pliki pozostają zachowane.

## Diagnostyka dostawców AI

Żądania produkcyjne zapisują szczegóły diagnostyczne do
`logs/LogAIVerification-MM.YYYY`: dostawcę, model, bezpieczny endpoint, czasy
rozpoczęcia i zakończenia, czas odpowiedzi, status HTTP, odpowiedź JSON lub
treść błędu, błędy parsowania oraz powód odrzucenia odpowiedzi. Klucze API nie
są zapisywane.

Aby przetestować pojedynczego dostawcę bez uruchamiania weryfikacji sygnałów,
rotacji ani zapisu do bazy, wykonaj polecenie osobno dla każdego identyfikatora:

```powershell
docker compose build price-history-api
docker compose run --rm --no-deps --entrypoint python price-history-api /app/ai_verification.py --test-provider groq
docker compose run --rm --no-deps --entrypoint python price-history-api /app/ai_verification.py --test-provider gemini
docker compose run --rm --no-deps --entrypoint python price-history-api /app/ai_verification.py --test-provider openrouter
docker compose run --rm --no-deps --entrypoint python price-history-api /app/ai_verification.py --test-provider cloudflare
```

Test wysyła krótkie zapytanie do wybranego dostawcy i może zużyć jego limit
tokenów. Wynik pokazuje status HTTP, czas odpowiedzi i poprawność JSON-u; pełna
odpowiedź jest dostępna w raporcie oraz w pliku diagnostycznym. Dla Gemini
test ustawia niski poziom rozumowania wyłącznie w żądaniu diagnostycznym, aby
krótki limit tokenów nie został zużyty na myślenie przed wygenerowaniem JSON-u;
ustawienia produkcyjne pozostają bez zmian.

Dane bazy są przechowywane w wolumenie Dockera `mysql_data`. Przy uruchomieniu API tabela `price_history`, jeśli istnieje, jest usuwana wraz z zawartością. Nie używaj `docker compose down -v`, jeśli chcesz zachować pozostałe dane — opcja `-v` usuwa cały wolumen.

## Raport transakcji

Widok „Transakcje” pobiera aktualne wartości list wyboru z
`GET /api/reports/transactions/options`; instrumenty, algorytmy i nazwy oraz
argumenty modeli AI są odczytywane z bazy, a uzasadnienia AI pochodzą z
`verification_reason_symbols`, więc nowe wartości pojawiają się bez zmiany
klienta. Raport jest generowany przez
`POST /api/reports/transactions/filtered` z datami `start_date` i `end_date`,
numerem strony oraz listą wybranych kolumn i filtrów. Zakres dat dotyczy
`signals.datetime` i obejmuje oba wskazane dni. Filtry godzinowe oferują
pełne godziny od 00:00 do 23:00 i domyślnie mają wartość 12:00. Równe godziny
wyłączają ograniczenie godzinowe, a godzina początkowa późniejsza od końcowej
jest odrzucana walidacją HTTP 422; pozostałe filtry i zakres dat nadal działają.
Domyślnie raport pomija transakcje z `signal_potention.100zl_deal_20 IS NULL`
(wartość 20 min jeszcze niewyliczona; zero jest wartością wyliczoną). Pole
`include_pending_results: true` w treści żądania pokazuje je również.
Procent dodatnich sygnałów liczy tylko wartości `> 0` i `< 0`; zera i NULL są
pomijane, a brak rozstrzygnięć daje `-`. „Procent dodatnich sygnałów MAX”
bazuje na kolumnach `100zl_deal_20/60` (najwyższe saldo), a „ŚREDNIO” na znaku
surowego `average_saldo_20/60_minutes`; oba liczone są niezależnie po wszystkich
rekordach spełniających filtry. Pole `summary` ma `kolumny + 3 + 2 × liczba
kolumn średniego salda` wartości (sumy, potem procenty ŚREDNIO).
Filtr „Legacy” udostępnia opcje „Nowe”, „Legacy” i „Stare DAX 40”.
Ostatnia opcja pokazuje wyłącznie sygnały `GER30` o ID nie większym niż
`7744`; używa ID sygnału, więc nie obejmuje ES ani nowszych sygnałów DAX 40.

Wyniki łączą `signals`, `signal_potention`, `transactions` i najnowszą wersję
`ai_decisions` dla każdej transakcji. Kierunek sygnału jest pobierany z
`signals.signal`; wyniki okien 20- i 60-minutowych pochodzą z
`signal_potention`. Strona zawiera do 10 transakcji oraz dodatkowy wiersz
podsumowania obliczony dla wszystkich rekordów spełniających filtry. Wartości
„Dodatnie” obejmują zero; kolumny oznaczone jako średnia używają `AVG`, a
kolumny wyniku dla 100 zł oraz salda wybranej minuty używają `SUM`. Można
wybrać najwyżej 8 jednostek szerokości; wagi są liczone co ćwierć jednostki,
a argumenty AI zajmują 1 jednostkę. Przyciski średniego salda dodają wartości
zapisane w `signal_potention`, a przycisk salda minuty odczytuje odpowiednie
`saldoNcan` dla wskazanej świecy 1–60. Data utworzenia jest prezentowana jako
`DD.MM.RR HH:MM`; dane i ich strefa czasowa w bazie nie są zmieniane.
Paginacja raportów pokazuje bieżącą i łączną liczbę stron. Przycisk „Spread”
pokazuje `transactions.true_spread`, jeśli wartość nie jest `NULL`; w
przeciwnym razie używa `signal_potention.average_spread` powiązanego przez
`signal_id`. Zero jest prawidłową wartością i nie uruchamia fallbacku. Gdy
brakuje obu wartości, komórka pozostaje pusta. Podpowiedź komórki wskazuje
źródło spreadu, a podsumowanie liczy średnią wartości po zastosowaniu tej
kolejności źródeł. Eksport raportu zachowuje osobne surowe pola spreadu.
Kolumna „TP / SL / TP-SL” (`tp_sl_distance`) to jedna pozycja z trzema
odległościami liczonymi z `open_price`, `take_profit_price` i
`stop_loss_price`: |wejście−TP|, |wejście−SL| i |TP−SL|. Jednostkę wyznacza
instrument (`transaction_pip_distance.py`): pips dla EUR/USD, USD/MXN (0,0001)
i USD/JPY (0,01), punkty dla GER30 i ES, a dla XAU/USD i BTC/USD różnica w USD,
bo nie ma tam jednej konwencji pipsa. Brak ceny lub nieznany instrument daje „-”.
Kolumna „Wersja promptu” pokazuje wersję (np. 1.1) z `ai_decisions.prompt_version_id`
tej samej, najnowszej decyzji, którą widzi raport; kolumna „Dostawca AI (ID)”
pozwala rozróżnić wersje o tym samym numerze. Filtr działa w SQL, przyjmuje
wielokrotny wybór wersji oraz pozycję „Brak wersji”.
Kolumna ma jedną jednostkę szerokości; w każdym wierszu mieści się
maksymalnie 16 przycisków filtrów.

Widoki „Prompty algorytmów” i „Prompty weryfikacji AI” pobierają rejestry
z `algorithm_prompts`, `prompts` i `algorithms`. W widoku weryfikacji wiersz to
para algorytm + dostawca AI + wersja. Edycja zawsze tworzy nową wersję
(podrzędną 1.x albo główną 2.0), a przypisanie dotyczy tylko wskazanej pary.

## Alternatywne warianty TP/SL

Każda transakcja ma wariant oryginalny (tabela `transactions`, niezmieniana) oraz
cztery alternatywne zapisane w tabeli `transaction_variants` (klucz obcy
`transaction_id` → `transactions.id`, unikalne `(transaction_id, variant_type)`):

| Klucz | Nazwa | Zmiana odległości TP | Zmiana odległości SL |
|---|---|---|---|
| `safe` | Bezpieczna | −10% | −10% |
| `moderate_tp` | Umiarkowana – zmienione TP | +15% | 0% |
| `moderate_sl` | Umiarkowana – zmienione SL | 0% | +15% |
| `risky` | Ryzykowna | +10% | +10% |

Procenty dotyczą odległości od ceny wejścia; ceny zaokrąglane są do precyzji
instrumentu (`transaction_variant_levels.py`). Symulacja korzysta ze wspólnych reguł
z `transaction_simulation_rules.py` (tych samych, których używa
`TransactionTracker`); przy TP i SL w jednej świecy obowiązuje dotychczasowy
priorytet SL (`same_candle_conflict`). Wariant bez wiarygodnych danych dostaje
status `no_data` z przyczyną (`status_reason`), a nie sztuczny wynik. Wersja reguł
jest w kolumnie `rules_version`.

- Nowe transakcje dostają warianty automatycznie; błąd tworzenia wariantów jest
  logowany i zapisywany jako status `error`, ale nie blokuje zapisu transakcji.
- Historię przelicza jednorazowo skrypt (bezpieczny do ponownego uruchomienia,
  nie tworzy duplikatów, nie zmienia oryginałów):

```powershell
cd src\database\api
python transaction_variant_backfill.py                 # tylko raport (dry-run)
python transaction_variant_backfill.py --execute       # zapis w małych porcjach
python transaction_variant_backfill.py --execute --retry-failed
```

- Widok „Transakcje” ma listę „Wariant TP/SL” nad tabelą; filtry, sortowanie,
  paginacja i podsumowania działają na wartościach wybranego wariantu
  (`variant` w `POST /api/reports/transactions/filtered`).
- Generator raportów: PDF zestawia wybrane warianty (`variants` w żądaniu
  eksportu), a paczka ZIP dla LLM zawiera zawsze wszystkie warianty w
  `transaction_variants.csv` (wiersz = transakcja × wariant, z `transaction_id`
  oryginału) oraz `variant_summary.csv` (wariant × algorytm × instrument).

## Czas wejścia transakcji

Wejście, kontrola SL/TP, warianty, potencjał sygnału i świece wysyłane do AI
liczone są od **zamknięcia** świecy sygnałowej, czyli `signals.source_timestamp`
(otwarcie świecy) + 60 s. Czas zapisany przez algorytm w `signal_parameters`
jest używany tylko dla starych sygnałów bez `source_timestamp`. Nowe
transakcje GER30/ES nadal startują od `calculation_start_utc`.

Transakcje zapisane wcześniej z czasem otwarcia świecy naprawia skrypt
`transaction_anchor_repair.py` (transakcje, warianty i potencjał; bez zapytań
do AI). Próba wykonuje całe przeliczenie i je wycofuje. Przed `--execute`
zatrzymaj API i zrób kopię bazy:

```powershell
docker compose stop price-history-api
docker compose build price-history-api
docker compose run --rm price-history-api python transaction_anchor_repair.py
docker compose run --rm price-history-api python transaction_anchor_repair.py --execute
docker compose up -d
```

Ponowny zapis świecy bez BID/ASK (np. ręczna synchronizacja historii) nie
kasuje wcześniej zebranych kwotowań w `candles_IBKR`.

## Struktura danych

- `products`: unikalne symbole wewnętrzne produktów (np. `EUR/USD`), mapowane na kontrakty używane przez IBKR.
- `candles`: kolumny `symbol`, `datetime`, `open`, `high`, `low`, `close`, `volume` oraz `utc_offset_minutes`. `datetime` jest zapisywany w czasie lokalnym `Europe/Warsaw`; offset rozróżnia powtarzającą się godzinę przy zmianie czasu. Klucz główny `(symbol, datetime, utc_offset_minutes)` zapobiega duplikatom, a ponowne pobranie świecy aktualizuje wpis. `volume` jest `NULL`, jeśli dostawca go nie podał.
- `candle_gaps`: osobny wiersz dla każdej wykrytej brakującej świecy. `candle_datetime_utc` oznacza oczekiwany początek świecy w UTC, `status` ma wartość `missing` albo `filled`, a pola `detected_at_utc` i `filled_at_utc` zapisują moment wykrycia i uzupełnienia. Klucz `(symbol, candle_datetime_utc)` zapobiega duplikatom.
- `daily_sentences`: `id`, `sentence` i `created_at_utc`; unikalny indeks treści zapobiega duplikatom. Aplikacja losuje sentencję po stronie C++ i nie odpytuje modelu przy każdym uruchomieniu.
- `algorithm_prompts`: `id` i `prompt`; API tworzy tabelę oraz dodaje trzy prompty startowe algorytmów, jeśli ich identyfikatory jeszcze nie istnieją. `algorithm_prompt_versions` zachowuje kolejne, niezmienne treści promptu.
- `algorithms`: rejestr implementacji z unikalną nazwą, providerem, opcjonalnym instrumentem, typem `AI`/`HUMAN`, flagą `ai_verification_enabled`, `prompt_id` i `verification_prompt_id`. Flaga jest źródłem prawdy o tym, czy sygnały algorytmu mają przechodzić weryfikację AI; domyślnie jest włączona dla typu `AI`, a wyłączona dla `HUMAN`, z możliwością jawnego ustawienia dla każdej rejestracji. Brak algorytmu w rejestrze nie oznacza wyłączenia weryfikacji. Pierwszy klucz obcy wskazuje na `algorithm_prompts.id`, drugi na `prompts.id`; oba blokują usunięcie używanego promptu. Różne algorytmy tego samego providera i instrumentu mogą współistnieć pod różnymi nazwami. Rejestry promptów pozwalają edytować treści oraz przypisywać wersje promptu weryfikującego do par algorytm + dostawca AI (tabela `verification_prompt_assignments`, UNIQUE(`algorithm_id`, `provider_id`)); `algorithms.verification_prompt_id` pozostaje kolumną historyczną, a `verification_prompt_versions` ma `major_version` i `minor_version` (UNIQUE z `prompt_id`). Edycja tworzy nowy rekord z kolejnym numerem MINOR; poprzednia treść pozostaje niezmieniona, a przypisanie może dotyczyć wyłącznie edytowanej pary. Widok udostępnia checkboxy dla wszystkich par bez filtrowania ani paginacji, więc „Zaznacz wszystkie” obejmuje cały rejestr. Masowe przypisanie jest dostępne dla zaznaczonych par z tej samej rodziny promptu i aktualizuje je atomowo w jednej transakcji.
- `signals`: `id`, `datetime`, `product`, `price`, `signal`, `algorithm_name`, `ai_decision`, `transaction_id`, `candles_count` oraz `signal_parameters`. `datetime` ma typ `DATETIME(6)` i jest zapisywany jako lokalny czas `Europe/Warsaw`; `signal` dopuszcza `long`, `short` lub techniczne `none`; `ai_decision` i `transaction_id` pozostają nullable dla zgodności ze starszymi klientami. Weryfikator zapisuje dwie transakcje dla jednego sygnału w osobnej tabeli `transactions`, dlatego nie używa pojedynczego pola `signals.transaction_id`. `signal_parameters` przechowuje wymagany dokument JSON, a `product` wskazuje na istniejący symbol w `products`.
- `source_timestamp` przechowuje czas otwarcia świecy M1 w epoce UTC. Unikalny indeks `(product, algorithm_name, source_timestamp, signal)` zapobiega duplikatom tego samego kierunku, a jednocześnie pozwala zapisać LONG i SHORT tej samej strategii dla jednej świecy.
- `prompts`: `id`, `prompt`, `used_context`, `used_parameters`, `prompt_in_use`, `used_candles` oraz `prompt_template_version`. Kolumna `prompt` ma kodowanie `utf8mb4` i typ `LONGTEXT`. Przy zwykłym restarcie ręczne zmiany promptu pozostają zachowane; jego zamierzone odświeżenie wymaga zwiększenia wersji szablonu.
- `ai_decisions`: decyzje modeli przypisane do transakcji i profilu weryfikacji. `prompt_id` wskazuje na tożsamość promptu z `prompts`, a nullable `prompt_version_id` na dokładną, niezmienną wersję z `verification_prompt_versions`. Nieznanej historii nie uzupełnia się losową wersją; istniejące `prompts_revision.full_prompt` nadal przechowuje pełny tekst faktycznie wysłany do modelu. Treść edytowanego promptu tworzy nową wersję zamiast nadpisywać poprzednią.
- `signal_potention`: `id`, `signal_id`, kolumny sald, wymagany `average_spread` typu `DECIMAL(20, 5)`, średnie salda `average_saldo_20_minutes` i `average_saldo_60_minutes`, `potential_calculated` oznaczające zakończenie obliczeń, `best_candle_20_minute` typu `INT` wskazująca świecę 1–20, `best_candle_60_minute` typu `INT` wskazująca świecę 1–60 oraz wyniki dla 100 zł w kolumnach `100zl_deal_20` i `100zl_deal_60`. Wszystkie pola sald pozostają nullable i domyślnie `NULL`; nowe sygnały zapisują rzeczywisty spread `ask - bid` z zamkniętej świecy IBKR, która je wywołała. Zakończone wyniki historyczne są zachowywane, a niekompletne rekordy są przeliczane po zamknięciu 60-minutowego okna. `signal_id` wskazuje na `signals.id` i jest unikalne, dlatego dla jednego sygnału może istnieć najwyżej jeden wiersz z wynikami. Istniejące wartości i nowe wyniki są obcinane (bez zaokrąglania) do pięciu miejsc po przecinku.
  Aktywne sygnały `human/randomStrategyV1` i `human/simpleStrategyV2` zapisują wynik do tej tabeli tylko wtedy, gdy dla świecy źródłowej są dostępne ceny bid i ask; bez nich sygnał pozostaje zapisany, ale jego potencjał nie jest liczony.

  describe signals;
Tabela `candles` zostanie utworzona automatycznie przy uruchomieniu lokalnego API. Istniejące wpisy, które wcześniej zapisano w UTC, zostaną jednorazowo przeliczone na `Europe/Warsaw`. Po zmianach kodu API lub konfiguracji bazy przebuduj i uruchom usługę poleceniem `docker compose up -d --build`.

Tabela `signals` również jest tworzona automatycznie przy starcie API. Przy obsłudze pojedynczej zamkniętej świecy z endpointu `/api/candles/ibkr` API uruchamia strategie `Chat-gpt6/EURUSDStrategyV1` oraz `Claude-sonnet55/EURUSDStrategyV1`. ChatGPT zapisuje sygnał w tej samej transakcji bazodanowej co świecę, a Claude zapisuje własną ewaluację i sygnał przez wspólne repozytorium API. Migracja startowa przenosi historyczne rekordy Claude pod nazwy kanoniczne z rejestru; każda strategia ma też osobny, trwały znacznik ewaluacji, więc ponowione żądanie nie ocenia tej samej świecy ponownie.

Aktywne algorytmy wzorcowe `human/randomStrategyV1` i `human/simpleStrategyV2` oceniają zamknięte świece wszystkich monitorowanych instrumentów poza GER30 i ES. Pierwszy losuje parę LONG/SHORT z szansą 1/200 na każdą świecę, a drugi emituje tę parę po dziesięciu kolejnych świecach z nierosnącym LOW albo niemalejącym HIGH. `human/simpleStrategyV1` pozostaje w kodzie i rejestrze dla historii, ale nie jest uruchamiany i nie może zapisywać nowych danych. Każda para aktywnych strategii jest zapisywana atomowo; sygnały nie trafiają do kolejki weryfikacji AI ani powiadomień dźwiękowych. Ewaluacja obejmuje pojedyncze świece i paczki z endpointów legacy oraz IBKR.

### Przygotowanie tabel i portów cTrader

Przy starcie API tworzone są niezależne tabele `candles_cTrader` i
`quotes_cTrader`; migracja nie zmienia `candles_IBKR` ani nie przenosi danych.
Świece zachowują symbol aplikacji, interwał, początek świecy, OHLC, opcjonalny
wolumen, nieznaną domyślnie podstawę cenową, identyfikator konta i symbolu
cTrader, warszawski czas z offsetem oraz czas zapisu. Klucz dopasowania obejmuje
środowisko, symbol, interwał i czas świecy; offset pozwala jednoznacznie
odtworzyć UTC także podczas zmiany czasu.

Kwotowania są zapisywane osobno jako pojedyncze ticki BID lub ASK w
`quotes_cTrader`, z rynkowym znacznikiem czasu, źródłem `LIVE_SPOT` albo
`HISTORICAL_TICK` oraz identyfikatorami konta i symbolu cTrader. Nie dopisuje się
brakującej strony kwotowania ani nie wylicza spreadu z OHLC. Spread można
obliczyć dopiero po dopasowaniu rzeczywistych ticków BID i ASK; do porównania ze
świecą należy użyć jej symbolu, interwału i czasu UTC, bez utożsamiania czasu
zapisu z czasem rynkowym.

Oficjalne [cTrader Open API](https://help.ctrader.com/open-api/) rozdziela
źródła danych:

- [`ProtoOAGetTrendbarsReq/Res`](https://help.ctrader.com/open-api/messages/#protooagettrendbarsreq)
  zwraca historyczne trendbary OHLC; encja
  [`ProtoOATrendbar`](https://help.ctrader.com/open-api/model-messages/#protooatrendbar)
  udostępnia także wolumen w tickach, ale nie zawiera pól BID ani ASK. Wartości
  OHLC są kodowane jako LOW oraz delty do OPEN, CLOSE i HIGH.
- Historyczne notowania są dostępne przez
  [`ProtoOAGetTickDataReq/Res`](https://help.ctrader.com/open-api/messages/#protooagettickdatareq).
  Żądanie wymaga osobnego parametru typu BID albo ASK, dlatego strony trzeba
  pobierać i dopasowywać jako ticki; nie są częścią historycznego trendbara.
- Bieżące notowania dostarcza subskrypcja
  [`ProtoOASubscribeSpotsReq`](https://help.ctrader.com/open-api/messages/#protooasubscribespotsreq)
  i zdarzenia `ProtoOASpotEvent`, które mogą zawierać rzeczywiste BID, ASK i
  znacznik czasu. Żadne z tych pól nie jest gwarantowane w każdym zdarzeniu.
- cTrader ogranicza żądania historyczne do 5 na sekundę na połączenie; przyszły
  proces pobierający musi kolejkować i ograniczać tempo osobnych żądań BID/ASK.

Pakiet `database/api/ctrader` zawiera konfigurację, autoryzację OAuth2
(`auth/`), połączenie JSON przez WebSocket i TLS (`transport/`, port 5036),
obsługę rachunków (`accounts/`) oraz repozytorium zapisujące do tabel cTrader.

### Pobieranie świec cTrader

Po autoryzacji API samo zbiera zamknięte świece M1 do `candles_cTrader`,
niezależnie od pobierania IBKR (`candles_IBKR` nie jest zmieniana).
Widok aplikacji „Świece cTrader” odczytuje wyłącznie `candles_cTrader`;
instrument i interwał są wybierane na podstawie rekordów tej tabeli. Brakujące
wolumeny, Bid i Ask pozostają puste, a pusta tabela nie przełącza widoku na IBKR.

- Przy pustej tabeli pobierane jest 45 dni historii, później brakujący zakres
  od ostatniej świecy (z 5-minutową zakładką). Po przerwie luki uzupełniają się
  same, a ponowny zapis nie tworzy duplikatów.
- Jedna świeca to środowisko (`demo`/`live`), symbol, interwał, czas i offset.
- `acquisition_mode` to `LIVE` (świeca zapisana najwyżej 3 minuty po
  zamknięciu) albo `HISTORICAL`.
- OHLC to ceny BID. Kolumny `bid` i `ask` zawierają ostatnie notowanie minuty
  tylko dla części świec `LIVE`; dla historii są puste.
- Czas świecy to jej otwarcie w czasie warszawskim.
- Stan: `GET /api/ctrader/status`. Po zerwaniu połączenia API łączy się
  ponownie, czekając od 10 s do 5 minut.

### Autoryzacja cTrader

W lokalnym `.env` ustaw `CTRADER_CLIENT_ID`, `CTRADER_CLIENT_SECRET`,
`CTRADER_REDIRECT_URI=http://localhost:8080/callback`,
`CTRADER_ENVIRONMENT` (`demo` domyślnie lub `live`) i `CTRADER_TOKEN_KEY`
(klucz szyfrujący, patrz `.env.example`). W aplikacji Open API na stronie
cTrader adres przekierowania musi być identyczny. Tokenów ani numeru rachunku
nie wpisuje się ręcznie.

1. W programie wybierz menu `cTrader` → `Autoryzuj w przeglądarce`.
2. Zaloguj się i zaakceptuj dostęp tylko do odczytu (`accounts`); przeglądarka
   wróci na `localhost:8080`, który Docker przekazuje do API.
3. Wybierz `cTrader` → `Wybierz rachunek` (jedyny rachunek demo zostanie
   wybrany automatycznie).

Tokeny są szyfrowane i zapisane na wolumenie `ctrader_session`. API odświeża
je dzień przed wygaśnięciem. Zmiana klucza `CTRADER_TOKEN_KEY` wymaga ponownej
autoryzacji. Parametr `code` z adresu `/callback` jest ukrywany w logach.
Endpointy: `GET /api/ctrader/status`, `POST /api/ctrader/authorization`,
`GET /api/ctrader/accounts`, `PUT /api/ctrader/account?account_id=...`.
Zakres handlowy nie jest używany i program nie składa zleceń w cTrader.

### Porównanie IBKR z cTrader

Widok `Widoki` → `Zestawienie świec` ma na liście źródeł pozycję
`cTrader (ES ↔ US500 CFD)`, wybraną domyślnie.

- Pokazywane są różnice IBKR − cTrader dla świec M1 z tej samej minuty.
- Świece bez pary w drugim źródle są pomijane; BTC/USD i AAPL nie mają pary.
- ES zestawiany jest z US500. To różne instrumenty, więc stała różnica cen jest
  normalna.
- Spread jest liczony tylko, gdy obie świece mają BID i ASK (w cTrader część
  świec `LIVE`). Wolumenu nie porównujemy (różne jednostki).

### Instrumenty cTrader

`GET /api/ctrader/instruments` zwraca aktualną dostępność. Sprawdzone na
rachunku demo IC Markets EU (bez opóźnienia w czasie sesji):

| IBKR | Zapis w tabelach cTrader | Symbol cTrader | Uwagi |
|---|---|---|---|
| EUR/USD | EUR/USD | EURUSD | |
| USD/JPY | USD/JPY | USDJPY | |
| USD/MXN | USD/MXN | USDMXN | |
| XAU/USD | XAU/USD | XAUUSD | |
| BTC/USD | BTC/USD | BTCUSD | brak historii świec IBKR |
| GER30 | GER30 | DE40 | CFD na DAX 40; `DE30` jest wyłączony z handlu |
| ES | US500 | US500 | CFD na indeks, **inny instrument** niż kontrakt ES |
| AAPL | — | — | brak akcji w cTrader IC Markets EU |

### Obliczenia i strategie na świecach cTrader

Gdy w `.env` są klucze aplikacji cTrader, **nowe** sygnały liczone są na
świecach cTrader: strategie, salda, potencjał, transakcje i warianty TP/SL.

- Każdy sygnał ma w kolumnie `signals.candle_source` swojego brokera
  (`IBKR` albo `CTRADER`). Stare sygnały pozostają `IBKR` i są dalej liczone
  na `candles_IBKR`. Świece obu brokerów nigdy nie są mieszane.
- Widok `candles_cTrader_M1` pokazuje świece w kształcie tabeli IBKR
  (`US500` pod nazwą `ES`).
- IBKR nadal zbiera swoje świece, ale nie uruchamia strategii.
- AAPL nie ma w cTrader, więc nie dostaje nowych sygnałów.
- Sygnały `ES` z cTrader nie tworzą propozycji zleceń IBKR (to CFD, nie
  kontrakt).
- Dźwięk nowego sygnału odbiera aplikacja przez
  `GET /api/ctrader/signal-sounds`.
- Powrót do IBKR: `SIGNAL_CANDLE_SOURCE=IBKR` w `.env` i ponowne uruchomienie
  API.
- W widoku Transakcje przycisk `Legacy` ma pozycje `IBKR` i `cTrader` (broker
  świec sygnału) zamiast dawnej `Nowe`.

Obsługa transakcji ma już port `OrderGateway` w
`src/stockmarket/RealTrading/TradingPorts.h`, implementowany przez
`IBKRTradingEngine`. Konkretne szczegóły pozostają w `IBGatewayClient` i
`IBKRTradingEngine` (socket `EClientSocket`, kontrakty, identyfikatory zleceń
i zdarzenia IBKR). Na tym etapie nie dodano silnika zleceń cTrader, nie
zmieniono routingu ani mechanizmu składania i monitorowania zleceń IBKR.

### Jednorazowe zasilenie sentencji dnia

Po uruchomieniu API można jednorazowo uzupełnić tabelę `daily_sentences` do 2000 oryginalnych sentencji:

```powershell
docker compose exec price-history-api python daily_sentences.py
```

Skrypt korzysta z obecnego połączenia Groq/Qwen i zmiennej `GROK_API_KEY`. Wysyła żądania w paczkach do 100 pozycji, z co najmniej 65-sekundową przerwą, zapisuje każdą poprawną paczkę i można go ponownie uruchomić po błędzie — uzupełni wtedy tylko brakujące rekordy. Duplikaty są pomijane. Aplikacja C++ pobiera pulę z lokalnego API i losuje z niej sentencję podczas startu; do codziennego wyświetlania nie są potrzebne kolejne wywołania modelu.

Każdy nowy sygnał LONG lub SHORT jest dopisywany przez trigger MySQL do `ai_verification_jobs`. Wątek API przetwarza go asynchronicznie, więc wywołanie modelu nie blokuje zapisu świecy. Prompt jest wybierany z `verification_prompt_assignments` dla dokładnej pary (algorytm, `provider_id`) przydzielonej do sygnału; dostawca bez przypisania jest pomijany i nigdy nie dostaje promptu innego dostawcy; dostawca nadal pochodzi z globalnej kolejki round-robin określonej w `src/database/api/ai_verification_config.json`: Groq, Gemini, OpenRouter, Cloudflare. Pozostałe dopasowane do instrumentu weryfikatory, takie jak Claude dla USD/MXN, pozostają niezależne i nie wpływają na tę kolejkę. Przydział dostawcy jest atomowo zapisywany w `ai_verification_jobs`; tabela `ai_verification_rotation` przechowuje następny indeks, a ponowienie używa tego samego dostawcy. Każda poprawna odpowiedź zwraca profile aggressive i moderate; dostawca, rzeczywisty model, ID promptu i jego wersja trafiają do `ai_decisions`, a próby API i błędy są zapisywane osobno w `ai_verification_attempts`. Pełny prompt rzeczywiście wysłany do modelu pozostaje w `prompts_revision`. Decyzja `NO` również tworzy symulowaną transakcję.

### Przypisywanie instrumentów do dodatkowego modelu

Routing jest zapisany w `src/database/api/ai_verification_config.json`. Globalny cykl używa Groq (`qwen/qwen3.8-27b`), Gemini (`gemini-3.8-flash`), OpenRouter (`nvidia/nemotron-3.5-lightning:free`) i Cloudflare (`@cf/openai/gpt-oss-120b`). Gemini korzysta z natywnego GenerateContent API; pozostałe trzy usługi korzystają ze swoich endpointów chat completions. Klucze są pobierane ze zmiennych `GROK_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` i `CLAUDEFLARE_API_KEY`. Claude Sonnet 5.6 (`claude-sonnet-5-6`) zachowuje dotychczasowe, dodatkowe sprawdzanie USD/MXN. Każdy błąd kończy próbę przypisanego dostawcy bez automatycznego przejścia dalej; ręczne ponowienie także używa tego samego dostawcy.

Przypisanie instrumentu ma postać:

```json
"instrument_routes": {
  "USD/MXN": ["claude_sonnet55"]
}
```

Wartość może być nazwą jednego niezależnego dostawcy albo listą dostawców do równoległego uruchomienia. Dostawcy globalnej rotacji są pomijani na trasach instrumentów, aby nie wysyłać sygnału do nich drugi raz. Gdy zadanie ma już trwale przydzielonego dostawcę z round-robin, trasa instrumentu go nie zastępuje — dodaje tylko skonfigurowanych dostawców spoza rotacji. Każda nazwa musi wskazywać element z `providers`; symbole instrumentów muszą dokładnie odpowiadać `signals.product`, np. `EUR/USD`, `USD/MXN`, `USD/JPY` albo `XAU/USD`. Klucze API pozostają w lokalnym `.env`; Docker Compose przekazuje je do kontenera. Nie umieszczaj kluczy w pliku JSON ani w repozytorium. Inni dostawcy Anthropic mogą być dodani jako `type: "anthropic"`; dla usług zgodnych z OpenAI Chat Completions dostępny jest także typ `openai_compatible`.

Po zmianie routingu lub klucza odtwórz wyłącznie kontener API poleceniem `docker compose up -d --force-recreate --no-deps price-history-api` (bez `--build`, ponieważ plik routingu jest montowany z hosta). Zmiana kodu wymaga przebudowy kontenera. Routing jest wczytywany przy starcie workera. Jeśli którykolwiek z równolegle uruchomionych modeli zwróci błąd lub niepoprawną odpowiedź, zadanie zostanie oznaczone jako `failed` i żaden z wyników tego zadania nie zostanie zapisany; ponowienie jest ręczne i ponownie odpytuje wszystkie modele z trasy.

Tabela `transactions` przechowuje identyfikator modelu weryfikującego, kierunek sygnału i kierunek AI, poziomy wejścia/SL/TP, spread oraz stan `awaiting`, `in progress` albo `closed`. Dla nowych sygnałów `GER30` i `ES` zapisuje także `calculation_start_utc`: początek minuty UTC wynikającej z `insert_date` świecy źródłowej. Transakcja czeka na rzeczywistą świecę M1 o dokładnie takim rynkowym timestampie; brakująca świeca nie jest zastępowana starszym rekordem. Dla wcześniejszych transakcji pole pozostaje `NULL`, więc zachowują dotychczasowy czas startu.

Gdy cena wejścia jest równa cenie zamknięcia świecy sygnałowej, transakcja rozpoczyna się od razu (dla nowych GER30/ES po pojawieniu się wymaganej świecy początkowej), a `time_to_open` wynosi `0`. W pozostałych przypadkach pozostaje `awaiting` do pierwszej świecy od punktu startu, która osiąga ENTRY: gdy ENTRY jest powyżej ceny zamknięcia sygnału, warunkiem jest `HIGH >= ENTRY`; gdy jest poniżej, warunkiem jest `LOW <= ENTRY`. Reguła progu jest taka sama dla LONG i SHORT; kierunek AI określa później sposób sprawdzania SL i TP. `time_to_open` zapisuje numer świecy wejścia wśród zapisanych świec M1, a nie czas kalendarzowy. Jeśli na świecy wejścia zostanie trafiony SL lub TP, transakcja może zamknąć się na tej samej świecy i `time_from_open_to_close` wynosi wtedy `0`. W pozostałych przypadkach ten czas również liczy świece M1, więc pierwsza kolejna dostępna świeca po przerwie, np. weekendowej, daje wartość `1`. Gdy jedna świeca dotknie jednocześnie SL i TP, przyjmowany jest Stop Loss. Po uzupełnieniu wcześniej brakującej świecy ponownie przetwarzane są transakcje, których wynik mogła ona zmienić. Świecę wejścia i wyjścia `TransactionTracker` wybiera z całej historii zapisanej w bazie, a nie tylko z właśnie pobranych świec, więc świece dosłane po przerwie nie są pomijane. Otwarte transakcje są też nadrabiane przy starcie API oraz po dosłaniu historii cTrader; nie uruchamia to strategii i nie tworzy sygnałów na starych świecach. Błąd bazy podczas nadrabiania jest zapisywany w logu i nie zatrzymuje aplikacji. Transakcji już zamkniętych nadrabianie nie zmienia. Saldo oraz wynik dla 100 zł pozostają `NULL` do zamknięcia. Błędne odpowiedzi i błędy API nie blokują zapisu sygnału; szczegóły można odczytać z `GET /api/ai-verification/jobs?status=failed`, a zadania `failed` lub `skipped` ponowić ręcznie przez `POST /api/ai-verification/jobs/{signal_id}/retry`. Ponowienie wykonuje nowe żądanie do każdego modelu z trasy, więc nie jest automatyczne. Do kontenera API klucz Groq jest przekazywany ze zmiennej `GROK_API_KEY` w lokalnym pliku `.env`; klucza nie należy umieszczać w repozytorium.

Po każdej nowej zamkniętej świecy `USD/MXN` API uruchamia strategię
`Chat-gpt6/USDMXNStrategyV1`. Odczyt ograniczony do ostatnich 1200 świec
odtwarza czas UTC z `datetime` i `utc_offset_minutes`; pełny wynik LONG, SHORT
lub NONE jest ograniczany do `price`, `signal`, `timestamp`, `instrument` i
krótkiego `reason` w `signal_parameters`; szczegółowa diagnostyka pozostaje
w wyniku strategii. Tabela
`algorithm_evaluations` trwale oznacza każdą ewaluację, także NONE pominięte
w `signals`, i blokuje jej powtórzenie po restarcie. Rekord sygnału i oczekujące
powiadomienie są zapisywane w jednej transakcji. Aplikacja desktopowa odtwarza
dwa krótkie piknięcia, a po ich odtworzeniu potwierdza zdarzenie; w razie błędu
ponawia pobranie. Dostarczenie jest typu co najmniej raz, więc awaria między
odtworzeniem a potwierdzeniem może powtórzyć dźwięk. Dźwięk jest dodawany do
outboxa tylko dla LONG i SHORT; wyniki NONE nie trafiają do tabeli `signals`.
Paczki `/api/candles/batch` również uruchamiają obie strategie USD/MXN dla
zamkniętych świec, ale nie odtwarzają dźwięków dla historycznych danych.

Po każdej nowej zamkniętej świecy `USD/JPY` API uruchamia niezależną strategię
`Chat-gpt6/USDJPYStrategyV1`. Historia jest ograniczona do 1200 świec,
a zamknięte M5 powstają wyłącznie z pięciu kolejnych świec M1. Pełny wynik
LONG, SHORT albo NONE trafia do `signal_parameters` jako `price`, `signal`,
`timestamp`, `instrument` i krótki `reason`; pełna diagnostyka pozostaje
w wyniku strategii, a ewaluacja jest chroniona
markerem `algorithm_evaluations`. Powiadomienia LONG i SHORT po zapisie
korzystają z tego samego outboxa i mechanizmu dwóch piknięć co pozostałe
strategie. Wyniki NONE nie są zapisywane do `signals`. Paczki
`/api/candles/batch` także uruchamiają strategię USD/JPY dla zamkniętych świec,
bez dźwięków dla historycznych danych.

Równolegle API uruchamia dla zamkniętych świec USD/JPY strategię
`Claude-sonnet55/USDJPYStrategyV1`, także podczas przetwarzania paczek.
Wyniki NONE nie są zapisywane do `signals`; odpowiedź zwiększa licznik dźwięku
tylko dla LONG/SHORT. API używa trybu bez lokalnego dźwięku.

Nowe rekordy XAU/USD zapisują w `signal_parameters` zwięzły JSON: `price`,
`signal`, epokę `timestamp`, `instrument` oraz `parameters` z EMA9, ATR14,
EMA21, RSI14, krótkim powodem i pasmami Bollingera. Pełne dane diagnostyczne
algorytmu nie są zapisywane, a istniejące rekordy pozostają bez zmian.

Po każdej zamkniętej świecy XAU/USD API uruchamia strategie
`Chat-gpt6/XAUUSDStrategyV1` i
`Claude-sonnet55/XAUUSDStrategyV1`. Dotyczy to zarówno pojedynczych
zapisów, jak i świec dostarczonych w paczce `/api/candles/batch`. Obie strategie zapisują wyłącznie sygnały LONG i SHORT; powiadomienie
dźwiękowe jest naliczane wyłącznie dla zapisanych sygnałów.
Uzupełnianie historii w paczce nie odtwarza dźwięków.

Monitor IBKR pobiera teraz również `GER30` (CFD DAX40) i `ES` (futures E-mini
S&P 500; kontrakt CFD DAX40 w IBKR używa symbolu `IBDE40`). Dane trafiają do
`candles_IBKR`; dla `ES` aplikacja wybiera kontrakt
kwartalny i przełącza subskrypcje na kolejny kontrakt osiem dni przed trzecią
piątką miesiąca wygaśnięcia. Wymaga to aktywnych uprawnień do danych rynkowych
IBKR dla CFD GER30 i kontraktów ES. Dla obu instrumentów aplikacja prosi o dane
opóźnione, jeśli konto nie ma subskrypcji live, więc takie świece nie
odzwierciedlają bieżącego rynku. Kalendarze sesji API pomijają przerwę
techniczną futures ES oraz godziny zamknięcia DAX40.
Ponieważ IBKR nie wysyła aktualizacji `keepUpToDate` dla tych opóźnionych
danych bez dodatkowej subskrypcji, aplikacja odpytuje historię świec co minutę
i zapisuje tylko najnowszą zamkniętą świecę. Dla każdej nowej świecy GER30 i ES
aplikacja pobiera osobne historyczne serie `BID` i `ASK` i zapisuje ceny
zamknięcia tylko wtedy, gdy ich znacznik czasu dokładnie odpowiada świecy OHLC.
Ręczna synchronizacja starszej historii nadal zapisuje wyłącznie OHLC.
Desktopowy monitor nie odpytuje Twelve Data o te dwa symbole; zapisuje je
połączenie IBKR. Pozostałe produkty są nadal obsługiwane przez dotychczasowe
źródło Twelve Data.

Zapisy świec IBKR działają w dwóch wątkach roboczych i w kolejkach
rozdzielonych według symbolu. Błąd jednego instrumentu jest ponawiany po
5 sekundach, ale nie wstrzymuje kolejnych symboli ani odbioru komunikatów
Gateway. Odpowiedź HTTP
503 z markerem `IBKR_PARTIAL` lub `SP500_PARTIAL` oznacza, że świeca została
zapisana, lecz późniejsza strategia zgłosiła błąd. Po niejednoznacznym błędzie
transportu klient sprawdza dokładne wartości świecy przez
`POST /api/candles/ibkr/verify`, zanim zdecyduje o ponowieniu.

API prowadzi watchdog świeżości zapisanych świec: liczy wyłącznie zakończone
minuty aktywnej sesji i pomija przerwy oraz święta kalendarzy NYSE, CME i
XETR. Dla produktów OTC zachowuje tygodniowe sesje projektu bez wyłączania
świąt. Alarm pojawia się po 3 brakujących minutach dla strumieni i po 5 dla
pollerów opóźnionych; wpis zawiera symbol, ostatnią oczekiwaną minutę oraz czas
ostatniego zapisu. Kalendarze giełdowe są dostarczane przez
`pandas-market-calendars` i nie wymagają połączenia z zewnętrzną usługą.

Po utracie socketu klient podejmuje do 10 automatycznych prób połączenia z
rosnącą przerwą do 60 sekund. Kod IBKR 1101 ponawia subskrypcje, a 1102
zachowuje istniejące; komunikaty 2103/2104 i 2105/2106 osobno wstrzymują i
wznawiają żądania odpowiednio farmy rynku i historii. Odpowiedzi pollera mają
deadline 45 sekund, a synchronizacji historii 60 sekund. Każde ręczne
uruchomienie synchronizacji odświeża ostatnie 1000 świec M1 w kroczących
fragmentach `1 D`, maksymalnie z ostatnich 7 dni. Ponowny zapis aktualizuje
istniejące rekordy i uzupełnia brakujące świece w tym zakresie; starsze luki
pozostają poza zakresem. Synchronizacja przestrzega globalnego limitu 60
żądań historycznych na minutę oraz co najmniej sekundowej przerwy między
grupami żądań.
Odpowiedź błędu uprawnień danych dla pollera, na przykład PAXOS, zatrzymuje
automatyczne próby tego instrumentu; po nadaniu uprawnień należy rozłączyć i
ponownie połączyć Gateway.

Po każdej zapisanej, zamkniętej świecy `GER30` API uruchamia strategie Claude
i Chat-gpt6 DAX40. Dla `ES` uruchamia strategię Claude; dodatkowo włączona jest
lokalna pętla Grok S&P 500. Ręczna synchronizacja historii zapisuje świece,
ale nie odtwarza strategii dla całej pobranej historii. Aplikacja Windows
nalicza dźwięk tylko dla nowych sygnałów zapisanych przez obsługiwane strategie.

Tabela `signal_potention` jest tworzona automatycznie przy uruchomieniu API. Pierwsze 60 sald pojedynczych świec jest przechowywanych kolejno w kolumnach `saldo1can`–`saldo60can`, dzięki czemu również `SELECT *` zwraca je obok siebie. Przy aktualizacji istniejące kolumny pierwszych pięciu świec są przemianowywane, a kolumny 6–60 dodawane. Sygnały o `signal_id <= 5230` są uzupełniane z `candles`, a nowsze z `candles_IBKR`. Dla nowych sygnałów `GER30` i `ES` o ID większym niż `7744` początek okna jest zaokrągloną w dół minutą UTC `insert_date` świecy źródłowej. Obliczenie czeka, aż w `candles_IBKR` będzie rzeczywista świeca M1 o dokładnym timestampie tej minuty; jeśli jej brakuje, wynik pozostaje nieprzeliczony i nie używa się starszej świecy. Dla innych instrumentów i sygnałów historycznych nie zmienia się punktu startu. Kolumna `saldoNcan` opisuje najlepsze wychylenie w N-tej minucie M1 okna: LONG używa `high`, SHORT używa `low`, a od zmiany kursu odejmuje się `average_spread` z tego samego wiersza. Wszystkie salda pojedynczych świec, wyniki okien 10, 20 i 60 minut oraz średnie z sald 20 i 60 świec są zapisywane jednorazowo dopiero wtedy, gdy istniejący mechanizm pobierze 60-minutowe okno. Średnie używają dostępnych sald niepustych; brakująca minuta pozostaje `NULL`, a okno bez żadnego salda zapisuje `NULL`. Migracja uzupełnia nowe średnie historycznych rekordów z już zapisanych `saldoNcan`, bez ponownego pobierania świec. Flaga `potential_calculated` zapobiega ponownemu przetwarzaniu zakończonych sygnałów.

Dla sygnałów human API uzupełnia brakujące wiersze `signal_potention` tylko wtedy, gdy zapisano dokładne ceny bid i ask świecy źródłowej IBKR. Jeśli kwotowań nie ma, API nie tworzy wpisu ani nie oblicza potencjału; ekran szczegółów nadal pokazuje sygnał i informuje o braku danych do obliczenia.

Pozostałe migracje bezpiecznie przemianowują `saldo_10th_candle` na `saldo_10aggr_candles` z obcięciem wartości do pięciu miejsc po przecinku; kolumny `max_candle`, `100zl_deal` i `spread` są przemianowywane odpowiednio na `best_candle_20_minute`, `100zl_deal_20` i `average_spread`. Stara kolumna `best_candle_60_datetime` jest zastępowana kolumną `best_candle_60_minute` typu `INT`; dotychczasowe znaczniki czasu są czyszczone, a numer świecy jest wyliczany ponownie z historii. Dodawane są też kolumny `saldo_20_aggr_candles`, `saldo_60_aggr_candles`, `100zl_deal_60` i `potential_calculated`. Przyjęte orientacyjne spready w jednostkach ceny to: EUR/USD `0,00030`, USD/MXN `0,01000`, USD/JPY `0,03000`, XAU/USD `0,30000`, ES `0,60000` i GER30 `1,50000`. Są to założenia do raportu i starych wpisów, a nie bieżące kwotowania brokera; przy starcie API brakujące wiersze historyczne są uzupełniane, ale już zapisane spread-y nie są zmieniane. Po zebraniu 60-minutowego okna zapisywane są salda agregowane dla 10, 20 i 60 minut; brakujące świece pozostają pominięte w agregatach. `best_candle_20_minute` to numer od 1 do 20 świecy, która wyznaczyła ekstremum dla salda 20 minut, a `best_candle_60_minute` to numer od 1 do 60 świecy, która wyznaczyła ekstremum w oknie 60 minut. Po zebraniu 20 minut `100zl_deal_20` jest szacowany jako `100 * 30 * saldo_20_aggr_candles / cena_wejścia`; po zebraniu 60 minut `100zl_deal_60` używa tego samego wzoru z `saldo_60_aggr_candles`. Wynik jest w przybliżeniu w PLN i nie uwzględnia osobnych kursów przeliczeniowych walut ani specyfikacji kontraktu futures. Niewypełnione kolumny pozostają `NULL`, a salda mogą być ujemne.

Strategia inicjalizuje EMA wartością pierwszego `Close`, a kolejne wartości oblicza ze współczynnikiem `2 / (N + 1)`. RSI/ATR są wygładzane metodą Wildera. Nie znaleziono w repozytorium istniejącego backtestu Python, z którym można porównać obliczenia wskaźników. Niezależnie od spreadów raportowanych w `signal_potention`, filtr strategii przed podłączeniem BID/ASK nadal przyjmuje bieżący spread i limit jako 3 pipsy, dlatego obecnie nie odrzuca sygnałów.

Pojedyncza brakująca świeca M1 nie resetuje wskaźników. Brakujące minuty są liczone tylko w godzinach otwarcia Forex; zamknięcie od piątku 17:00 do niedzieli 17:00 czasu nowojorskiego jest pomijane. Więcej niż jedna brakująca minuta handlowa z rzędu resetuje wskaźniki i stan ponawiania sygnałów. Niedokończona agregacja M5 jest odrzucana przy każdej luce, aby nie łączyć świec z przerwą.

API odrzuca zapis świec legacy, których czas przypada na zamknięcie weekendowe. Reguła dotyczy danych przekazanych do endpointów `/api/candles` i `/api/candles/batch`.

Automatyczne uzupełnianie tabeli `candles` z Twelve Data jest wyłączone. Zmiana nie usuwa ani nie modyfikuje zapisanych tam świec. Nowa historia pobierana przez IBKR trafia do osobnej tabeli `candles_IBKR`.

Endpointy legacy mogą nadal zapisywać wykryte luki w tabeli `candle_gaps`; aplikacja desktopowa nie skanuje już tabeli `candles` przy starcie ani nie uzupełnia jej z Twelve Data. Istniejące wpisy luk pozostają w bazie, a zwykłe zamknięcie rynku Forex od piątku 17:00 do niedzieli 17:00 czasu nowojorskiego nie jest rejestrowane jako luka.

Przykład ręcznego sprawdzenia aktywnych luk:

```sql
SELECT symbol, candle_datetime_utc, status, detected_at_utc
FROM candle_gaps
WHERE status = 'missing'
ORDER BY candle_datetime_utc;
```

W aplikacji desktopowej przycisk „Luki świec” obok „Raporty” otwiera stronicowany
podgląd całej tabeli, w tym wpisów już uzupełnionych.

Przycisk „Raporty” otwiera tabelę 20 najnowszych świec. Przyciski „Poprzednia” i „Następna” pozwalają przechodzić pomiędzy stronami, a „Strona główna” wraca do głównego widoku. Lista jest pobierana z lokalnego API pod adresem `/api/candles/report`; nowe świece są zapisywane przez `/api/candles` lub paczkowo przez `/api/candles/batch`.

Klasa `CandlePromptContextBuilder` w `src/stockmarket` pobiera do 1000 zamkniętych świec M1 z `/api/candles/prompt-history`, agreguje ostatnie 30 pełnych świec M5 i zwraca skompresowany JSON z 50 świecami M1. Weryfikator API buduje równoważny kontekst bezpośrednio z bazy i ogranicza historię do czasu sygnału, aby model nie otrzymał przyszłych danych. Niepełne koszyki M5 są pomijane, a wykryta luka w otwartej sesji jest logowana.

Przycisk „Sygnały” obok widoków świec i luk otwiera stronicowany podgląd 15 wpisów tabeli `signals` na stronę. Widok pokazuje czas, produkt, algorytm, zagregowaną decyzję AI i wynik po 20 minutach; cenę pomija. Nawigacja ma małe strzałki po przeciwnych stronach i pokazuje bieżącą oraz łączną liczbę stron. Decyzja AI to `ZGODA`, jeśli co najmniej jeden wpis powiązany z sygnałem ma wartość `accept`; `ODRZUCENIE` pojawia się wyłącznie po zakończeniu weryfikacji, gdy wszystkie wpisy są `decline` i każdy powiązany rekord transakcji ma decyzję. W pozostałych przypadkach widoczne jest `OCZEKUJE`. Przycisk „Szczegóły” pobiera zapisane wyniki sygnału, średnie salda 20 i 60 minut oraz salda `saldo1can`–`saldo60can` z `signal_potention`. Szczegóły zawierają wykres liniowy z osobnymi przyciskami dla okna 20 i 60 minut; domyślnie wyświetla się 20 minut, a obok wykresu znajduje się odpowiednia średnia. Każdy punkt odpowiada jednej świecy M1, a brakujące salda tworzą przerwę w linii.

Istniejące świece zapisane wcześniej w UTC są jednorazowo przeliczane na `Europe/Warsaw`; nowe wpisy również są zapisywane w tym czasie. API jest dostępne lokalnie na `127.0.0.1:8000`, a MySQL na `127.0.0.1:3306` wyłącznie dla programów uruchomionych na tym samym komputerze; port nie jest wystawiony na interfejs sieciowy. Dalsze zmiany struktury będą wymagały migracji w `src/database/api/app.py` — samo `CREATE TABLE IF NOT EXISTS` nie zmienia już istniejących tabel.

### Jednorazowa korekta spreadu potencjałów

Skrypt `src/database/api/signal_spread_migration.py` obsługuje historyczne
sygnały o ID 5231–5278. Odczytuje powiązania przez klucze obce
`signal_potention.signal_id` i `transactions.signal_id` do `signals.id`;
nie zakłada zgodności identyfikatorów wierszy różnych tabel. Wartość jest
wybierana tylko wtedy, gdy wszystkie transakcje sygnału mają ten sam dostępny
`true_spread`. Brak transakcji lub różne spready są raportowane i pomijane.

Uruchom najpierw raport bez zapisu, a następnie wykonanie:

```powershell
docker compose build price-history-api
docker compose run --rm --no-deps price-history-api python signal_spread_migration.py
docker compose run --rm --no-deps price-history-api python signal_spread_migration.py --execute
```

Wykonanie archiwizuje pierwotne wartości w tabeli
`signal_potential_spread_migration_backup`, a aktualizację i ponowne
przeliczenie sald potencjału realizuje w jednej transakcji. Zmieniane są tylko
wiersze `signal_potention` powiązane z sygnałami z zakresu; transakcje i ich
warianty korzystają z `transactions.true_spread`, dlatego pozostają bez zmian.
Ponowne uruchomienie nie powiela archiwum ani nie zmienia już zgodnych wartości.

### Prompt weryfikujący 1.3 i kody powodów

Przy inicjalizacji API prompt 1.3 jest dopisywany jako niezmienna wersja do
bazowej rodziny promptu (ID 1), o ile jeszcze nie istnieje. Sam zapis nie
zmienia przypisań algorytmów ani dostawców. Kody używane w `reason_msg` są
uzupełniane idempotentnie w tabeli `verification_reason_symbols`; opisy promptu
i rekordy tabeli pochodzą ze wspólnego katalogu w `prompt_templates.py`.
W raporcie pozycje multi-select pokazują `explanation`, ale przesyłają
odpowiadający mu `symbol`; kilka wybranych symboli jest łączonych jako
alternatywy, a razem z pozostałymi filtrami jako warunek dodatkowy.

Format uzasadnienia rozpoznaje się po wersji promptu przypisanej do decyzji,
nie po długości tekstu. Dla promptu 1.3 lub nowszego tabela pokazuje
wyłącznie rozpoznane symbole, a tekst bez rozpoznanego symbolu pozostaje
niezmieniony. Opcja
„Stary reason” obejmuje tylko niepuste teksty decyzji z przypisaną wersją
starszą niż 1.3, które nie zawierają żadnego symbolu słownika. Rekordy bez
wersji promptu, z nieznanym symbolem albo z nowszą wersją bez rozpoznanego
symbolu nie są automatycznie przypisywane do tej opcji. Zapytania filtrujące
używają wzorców symboli w bazie bez dołączania wierszy słownika do wyniku,
więc nie powielają transakcji i stosują te same kryteria do strony oraz
podsumowania.
