# Komendy i wskazówki do projektu

Ten plik zawiera najczęściej potrzebne komendy do uruchamiania projektu i pracy z bazą MySQL.
Polecenia PowerShell uruchamiaj w głównym folderze repozytorium — tam, gdzie znajduje się
`docker-compose.yml`.

## MySQL w Dockerze

### Uruchomienie bazy i API

Uruchom Docker Desktop, a następnie w PowerShellu wpisz:

```powershell
docker compose up -d
```

Sprawdź, czy kontenery działają:

```powershell
docker compose ps
```

### Przebudowanie kontenerów po zmianach w bazie danych
```
docker compose up -d --build
```

### Otwarcie konsoli MySQL

Przed otwarciem konsoli ustaw kodowanie UTF-8 w bieżącym oknie PowerShell, aby
poprawnie wyświetlać polskie znaki:

```powershell
chcp 65001
$utf8 = New-Object System.Text.UTF8Encoding
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
```

```powershell
docker compose exec mysql mysql --default-character-set=utf8mb4 -u gie_da_app -p gie_da
```

Po wyświetleniu `Enter password:` wpisz wartość `MYSQL_PASSWORD` z pliku `.env`.
Podczas wpisywania hasło nie będzie widoczne.
Ustawienia UTF-8 dotyczą tylko wyświetlania w tym oknie — nie zmieniają danych w bazie.

Po połączeniu zobaczysz znak zachęty `mysql>`. Wpisuj tam komendy SQL i kończ je
średnikiem `;`.

### Podstawowe komendy SQL

Lista tabel:

```sql
SHOW TABLES;
```

Struktura tabel:

```sql
DESCRIBE products;
DESCRIBE candles;
DESCRIBE candle_gaps;
```

Wszystkie produkty:

```sql
SELECT * FROM products;
```

Aktywne luki świecowe:

```sql
SELECT symbol, candle_datetime_utc, status, detected_at_utc
FROM candle_gaps
WHERE status = 'missing'
ORDER BY candle_datetime_utc;
```

Wyjdź z konsoli MySQL:

```sql
exit
```

### Przydatne komendy Docker Compose

Logi API:

```powershell
docker compose logs -f price-history-api
```

Logi MySQL:

```powershell
docker compose logs -f mysql
```

Sprawdzenie API:

```powershell
Invoke-RestMethod http://localhost:8000/health
```

Zatrzymanie kontenerów bez usuwania danych:

```powershell
docker compose stop
```

Ponowne uruchomienie zatrzymanych kontenerów:

```powershell
docker compose start
```

## Uruchomienie backendu API w debuggerze

Backend API działa domyślnie w kontenerze Dockera, a konfiguracje CMake w CLion służą
do uruchamiania aplikacji C++. Aby debugować kod Python, użyj IDE z obsługą Pythona
(np. PyCharm albo CLion z odpowiednią wtyczką):

1. Uruchom samą bazę danych, bez kontenera API:

   ```powershell
   docker compose up -d mysql
   ```

2. Skonfiguruj interpreter Python 3.12 i zainstaluj zależności API z głównego folderu repozytorium:

   ```powershell
   python -m pip install -r src\database\api\requirements.txt
   ```

3. Utwórz konfigurację uruchomieniową typu **Python**:
   - moduł: `uvicorn`;
   - argumenty: `app:app --host 127.0.0.1 --port 8000`;
   - folder roboczy: `src\database\api`;
   - zmienne środowiskowe `MYSQL_HOST=127.0.0.1`, `MYSQL_PORT=3306` oraz
     `MYSQL_DATABASE`, `MYSQL_USER` i `MYSQL_PASSWORD` skopiowane z lokalnego pliku
     `.env`.

   Nie zapisuj haseł w repozytorium ani nie udostępniaj ich w zrzutach ekranu.

4. Uruchom tę konfigurację przyciskiem **Debug**. Breakpointy ustawiaj w plikach
   Python backendu, np. `src\database\api\app.py`.

Jeśli kontener `price-history-api` już działa, zatrzymaj go przed uruchomieniem
konfiguracji debugowania, aby zwolnić port 8000:

```powershell
docker compose stop price-history-api
```

## Ważne informacje o danych

- Przy uruchomieniu API tabela `price_history`, jeśli istnieje, jest usuwana wraz z zawartością.
- Świece są przechowywane w wolumenie Dockera `mysql_data`, więc zwykłe
  zatrzymanie kontenerów ich nie usuwa.
- **Nie używaj `docker compose down -v`, jeśli chcesz zachować dane.** Opcja `-v`
  usuwa wolumen z bazą.
- Plik `.env` zawiera hasła. Nie udostępniaj go i nie dodawaj do repozytorium.

## Projekt i kompilacja

Zbuduj aplikację w istniejącym katalogu kompilacji:

```powershell
cmake --build cmake-build-debug
```
wlaczenie aplikacji bez odpalonego clionia
```powershell
Start-Process -FilePath ".\cmake-build-debug\gieda.exe"
```


Jeśli PowerShell nie rozpoznaje polecenia `cmake`, uruchom kompilację przez przycisk
Build w CLion.

Kod API i konfiguracja bazy znajdują się w `src/database`. Tabela jest przygotowywana
przy uruchomieniu API, a jej zmiany należy wprowadzać ostrożnie — nie usuwaj wolumenu
MySQL przy zmianie kodu.

Aktywne instrumenty i ich sesje znajdują się w `src/database/api/market_products.py`.
Nowy symbol dodaj do `MONITORED_PRODUCTS` i przypisz mu profil z `MARKET_PROFILES`.
Dostępne profile przykładowe to Forex 24/5, akcje USA w podstawowej sesji giełdowej,
krypto 24/7, GER30 i ES. GER30 jest pobierany od poniedziałku do piątku poza
przerwą: zimą 22:00–01:10, latem 22:00–02:10 czasu Europe/Berlin. ES jest
pobierany na CME od niedzieli do piątku z codzienną przerwą 17:00–18:00 czasu
Nowego Jorku. Zmiana czasu letniego jest rozpoznawana automatycznie. Sesje
profilu podawaj według lokalnego czasu giełdy jako minuty od północy; początek
jest wliczony, a koniec wyłączony. Sesję przechodzącą przez północ podziel na
przedziały przypisane do odpowiednich dni tygodnia. Aktywne są `EUR/USD`,
`USD/MXN`, `USD/JPY`, `XAU/USD`, `BTC/USD`, `AAPL`, `GER30` i `ES`. Monitor
pobiera listę instrumentów i ich otwarte sesje z API. Nowy instrument wymaga
również wpisu w rejestrze kontraktów IBKR i ponownej kompilacji aplikacji.
Przy uruchomieniu nadrabia do 1000 brakujących świec dla każdego aktywnego produktu.
Zmiany w API wymagają `docker compose up -d --build`, a zmiany aplikacji —
ponownej kompilacji.

Tabela `candle_gaps` zapisuje każdą wykrytą brakującą minutę. Po zapisaniu świecy jej
status zmienia się z `missing` na `filled`, a wpis pozostaje jako historia. Przy
wykryciu luki aplikacja odtwarza dźwięk i pokazuje komunikat, który wskazuje tę tabelę.
Podgląd aktywnych i uzupełnionych wpisów otworzysz przyciskiem „Luki świec” obok
przycisku „Raporty”. Przycisk „Sygnały” otwiera podgląd tabeli signals. API zapisuje
świece i wykrywa luki zgodnie z tygodniowym kalendarzem profilu przypisanego do
produktu. Profile giełdowe nie uwzględniają jeszcze świąt ani nadzwyczajnych zmian
godzin handlu.
