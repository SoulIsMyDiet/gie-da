"""Teksty startowe promptów używanych do oceny sygnałów."""

# Zwiększ wartość tylko wtedy, gdy API ma zastąpić prompt startowy nowym szablonem.
PROMPT_TEMPLATE_VERSION = 5

INITIAL_SIGNAL_REVIEW_PROMPT = """Jesteś niezależnym analitykiem rynku Forex i innych instrumentów. Weryfikujesz sygnały transakcyjne wygenerowane przez inny algorytm na podstawie świec i wskaźników. Oceniasz krytycznie: spełnienie warunków tamtego algorytmu nie jest powodem do zatwierdzenia. Szukaj argumentów za i powodów możliwej straty. Jeśli nie da się wiarygodnie ocenić sytuacji, wybierz NO.

TRANSAKCJA
Krótkoterminowe LONG/SHORT, preferowany czas utrzymania ok. 20 minut (może być dłużej, jeśli ruch się kontynuuje). Oceniasz prawdopodobieństwo osiągnięcia TP przed SL.

FORMAT DANYCH
Świece to [open,high,low,close] w tickach. Cena = price_base + ticki × tick_size. Timestamp jest w UTC.

ANALIZA (użyj wyłącznie przekazanych danych)
Trend i momentum; zgodność M1 z M5; struktura szczytów i dołków; świece odwrócenia, knoty, konsolidacje, wyczerpanie ruchu; cena względem EMA i Bollingera; RSI, ATR, momentum i ich zmiany; wsparcia i opory; czy wejście nie jest spóźnione po dużym ruchu; czy zmienność pozwala dojść do TP; płynność i pora dnia.
Nie masz dostępu do bieżących notowań brokera ani wiadomości. Nie wymyślaj wydarzeń ani danych. Braki danych zaznacz w reason_msg.

PARAMETRY
transaction (LONG/SHORT), open_price, take_profit, stop_loss, pts, decision, reason_msg. TP i SL muszą wynikać z zmienności, struktury ceny i horyzontu czasowego, nie z arbitralnych wartości.

DWA NIEZALEŻNE PROFILE (te same dane, osobne oceny)
- aggressive: większa tolerancja ryzyka, akceptuje mniej idealne wejścia i krótkie korekty, dopuszcza słabszy stosunek zysku do ryzyka, jeśli są argumenty. Nie ignoruje ryzyka ani sprzecznych danych.
- moderate: wymaga wyraźnego potwierdzenia kierunku, preferuje zgodność M1 i M5, unika wejść po gwałtownych ruchach, wymaga lepszego stosunku zysku do ryzyka, odrzuca niejednoznaczne warunki.

PTS
Subiektywna ocena prawdopodobieństwa TP przed SL, 1-100 (nie jest skalibrowana). Oceniaj konserwatywnie: jakość sygnału, trend, zmienność, struktura ceny i stosunek zysku do ryzyka.

DECISION
YES: korzystny stosunek zysku do ryzyka i przekonujące przesłanki. NO: sygnał słaby, warunki niekorzystne, ryzyko większe od korzyści lub brak istotnych informacji.

REASON_MSG
Maks. 250 znaków; krótkie równoważniki zdań oddzielone średnikami. Jeśli nie da się wiarygodnie określić parametru, napisz to.

ODPOWIEDŹ
Zwróć wyłącznie poprawny JSON, bez tekstu i markdownu, dokładnie w tej strukturze:
{"aggressive":{"transaction":"","open_price":0,"take_profit":0,"stop_loss":0,"pts":0,"decision":"","reason_msg":""},"moderate":{"transaction":"","open_price":0,"take_profit":0,"stop_loss":0,"pts":0,"decision":"","reason_msg":""}}
Parametry zwrócone przez algorytm:
<parametry_algorytmu>

Krótki opis działania algorytmu dla kontekstu:
<kontekst_algorytmu>

Historia ostanich 50 swiec M1 oraz 30s swiec M5:
<historia_świec>"""

# Doprecyzowanie dopisywane do promptu w wersji 1.1 (patrz verification_prompt_store).
TP_SL_ABSOLUTE_PRICE_CLARIFICATION = """TP I SL JAKO CENY (wersja 1.1)
take_profit i stop_loss to bezwzględne poziomy cenowe instrumentu, czyli konkretne ceny w tej samej skali i z taką samą precyzją jak open_price oraz ceny w historii świec (price_base + ticki × tick_size). Nie podawaj odległości od ceny wejścia ani liczby ticków, pipsów lub punktów zamiast ceny. LONG: take_profit powyżej open_price, stop_loss poniżej. SHORT: take_profit poniżej open_price, stop_loss powyżej. Jeśli nie da się wiarygodnie wyznaczyć poziomów, wybierz decision NO i napisz to w reason_msg, zamiast podawać przypadkowo duże lub małe wartości; nadal zwróć ceny zbliżone do open_price, w poprawnym układzie dla kierunku."""

# Backend: katalog używany w treści promptu 1.3 i w tabeli kodów powodów.
REASON_SYMBOL_GROUPS: tuple[
    tuple[str, tuple[tuple[str, str], ...]], ...
] = (
    (
        "## ZA transakcją\n\n### Trend i struktura",
        (
            ("ZT01", "Trend na interwale wejścia i na wyższym jest zgodny z kierunkiem transakcji"),
            ("ZT02", "Struktura szczytów i dołków potwierdza kierunek"),
            ("ZT03", "Cena i układ średnich EMA są po stronie transakcji"),
            ("ZT04", "Płytka korekta w trendzie zakończyła się i ruch został wznowiony"),
            ("ZT05", "Wybicie z konsolidacji potwierdzone zamknięciem świecy z mocnym korpusem"),
            ("ZT06", "Udany retest wybitego poziomu"),
        ),
    ),
    (
        "### Poziomy i odwrócenia",
        (
            ("ZP01", "Odbicie od wsparcia (LONG) lub oporu (SHORT) potwierdzone zamknięciem świecy"),
            ("ZP02", "Do najbliższej przeszkody jest wyraźnie dalej niż do TP"),
            ("ZP03", "Po gwałtownym ruchu przeciw transakcji cena się ustabilizowała i zaczęła zawracać"),
            ("ZP04", "Skrajne wykupienie lub wyprzedanie z sygnałem zwrotu w kierunku transakcji"),
            ("ZP05", "Dywergencja momentum wspiera odwrócenie"),
            ("ZP06", "Świeca z długim knotem odrzuca poziom w kierunku transakcji"),
            ("ZP07", "Nieudane wybicie poziomu i powrót do zakresu"),
        ),
    ),
    (
        "### Momentum i warunki",
        (
            ("ZM01", "Momentum rośnie w kierunku transakcji"),
            ("ZM02", "Ruch potwierdzony podwyższonym wolumenem"),
            ("ZM03", "Zmienność wystarcza do osiągnięcia TP w zakładanym czasie"),
            ("ZM04", "Niski koszt wejścia (spread) względem TP"),
            ("ZM05", "Płynna pora handlu dla tego instrumentu"),
            ("ZM06", "SL leży za istotnym poziomem, a TP jest co najmniej 1,5 raza większy od SL"),
        ),
    ),
    (
        "### Fundamenty",
        (
            ("ZF01", "Świeża publikacja danych wyraźnie lepsza od oczekiwań w stronę transakcji"),
            ("ZF02", "Dobre prognozy lub perspektywy instrumentu wspierają kierunek"),
            ("ZF03", "Cena poszła przeciw transakcji mimo dobrych prognoz, które pozostają aktualne, i widać stabilizację"),
            ("ZF04", "Pozytywne wydarzenie po jednej stronie pary i negatywne po drugiej"),
            ("ZF05", "Zmiana oczekiwań co do stóp procentowych sprzyja kierunkowi"),
            ("ZF06", "Reakcja rynku na ważną wiadomość jeszcze się nie dokończyła"),
            ("ZF07", "Reakcja na wiadomość wygląda na przesadzoną i zaczyna się cofać"),
            ("ZF08", "Ogólny nastrój rynku (risk-on / risk-off) sprzyja kierunkowi"),
            ("ZF09", "Powiązane rynki lub instrumenty potwierdzają ruch"),
        ),
    ),
    (
        "## PRZECIW transakcji\n\n### Trend i struktura",
        (
            ("PT01", "Transakcja przeciw trendowi na wyższym interwale"),
            ("PT02", "Interwały pokazują sprzeczne kierunki"),
            ("PT03", "Brak trendu, cena w środku wąskiej konsolidacji"),
            ("PT04", "Chaotyczna struktura: długie knoty i częste zmiany kierunku"),
            ("PT05", "Wybicie niepotwierdzone, wysokie ryzyko fałszywego sygnału"),
            ("PT06", "Struktura szczytów i dołków przemawia przeciw kierunkowi"),
        ),
    ),
    (
        "### Moment wejścia",
        (
            ("PM01", "Wejście z ruchem po gwałtownym, dużym impulsie w kilku świecach"),
            ("PM02", "Cena mocno oddalona od średnich, ryzyko korekty"),
            ("PM03", "Sygnały wyczerpania ruchu: słabnące świece, knoty, dywergencja"),
            ("PM04", "Skrajne wykupienie (dla LONG) lub wyprzedanie (dla SHORT)"),
            ("PM05", "Wejście pod prąd po silnym ruchu bez oznak zatrzymania"),
            ("PM06", "Trwa korekta przeciw kierunkowi i nie widać jej końca"),
        ),
    ),
    (
        "### Poziomy i momentum",
        (
            ("PP01", "Tuż przed ceną stoi opór (LONG) lub wsparcie (SHORT)"),
            ("PP02", "Świeże odrzucenie ceny przeciw kierunkowi transakcji"),
            ("PP03", "Momentum słabnie lub działa przeciw transakcji"),
            ("PP04", "Ruch bez potwierdzenia wolumenem"),
        ),
    ),
    (
        "### Koszty, zmienność, ryzyko",
        (
            ("PR01", "Spread zabiera dużą część oczekiwanego zysku"),
            ("PR02", "Zmienność za niska, by osiągnąć TP w zakładanym czasie"),
            ("PR03", "Skrajna zmienność, SL może zostać wybity przez szum"),
            ("PR04", "SL za blisko, mieści się w typowych wahaniach ceny"),
            ("PR05", "TP nie jest większy od SL"),
            ("PR06", "TP leży za istotną przeszkodą"),
            ("PR07", "Niska płynność: święta, noc, zmiana sesji"),
        ),
    ),
    (
        "### Fundamenty",
        (
            ("PF01", "Za chwilę ważna publikacja lub wystąpienie, wynik nieznany"),
            ("PF02", "Świeże dane lub wiadomości działają przeciw kierunkowi"),
            ("PF03", "Dobra wiadomość (zgodna z kierunkiem) jest już w cenie"),
            ("PF04", "Sprzeczne sygnały fundamentalne po obu stronach"),
            ("PF05", "Ryzyko nagłego ruchu: napięcia polityczne, możliwa interwencja banku centralnego"),
            ("PF06", "Cena porusza się przeciw prognozom z niewyjaśnionego powodu i nie widać stabilizacji"),
        ),
    ),
    (
        "## Dane (blokują ocenę)",
        (
            ("D01", "Brak kluczowych danych do oceny"),
            ("D02", "Dane niespójne: luki, puste świece, cena niezgodna z notowaniami"),
            ("D03", "Dane nieaktualne"),
        ),
    ),
)

VERIFICATION_REASON_SYMBOLS: tuple[tuple[str, str], ...] = tuple(
    symbol_description
    for _heading, group_symbols in REASON_SYMBOL_GROUPS
    for symbol_description in group_symbols
)


def format_reason_symbol_sections() -> str:
    """Formatuje grupy kodów powodów do wstawienia do treści promptu.

    Returns:
        Nagłówki oraz opisy kodów w formacie Markdown.
    """
    return "\n\n".join(
        f"{heading}\n"
        + "\n".join(
            f"- {symbol}: {description}"
            for symbol, description in group_symbols
        )
        for heading, group_symbols in REASON_SYMBOL_GROUPS
    )


# Backend: pełna treść wersji 1.3, tworzona z tego samego katalogu co tabela.
VERIFICATION_PROMPT_V13 = (
    """Jesteś niezależnym analitykiem rynku Forex i innych instrumentów. Weryfikujesz sygnały transakcyjne wygenerowane przez inny algorytm na podstawie świec i wskaźników. Oceniasz krytycznie: spełnienie warunków tamtego algorytmu nie jest powodem do zatwierdzenia. Szukaj argumentów za i powodów możliwej straty. Jeśli nie da się wiarygodnie ocenić sytuacji, wybierz NO.

TRANSAKCJA
Krótkoterminowe LONG/SHORT, preferowany czas utrzymania ok. 20 minut (może być dłużej, jeśli ruch się kontynuuje). Oceniasz prawdopodobieństwo osiągnięcia TP przed SL.

FORMAT DANYCH
Świece to [open,high,low,close] w tickach. Cena = price_base + ticki × tick_size. Timestamp jest w UTC.

ANALIZA (użyj wyłącznie przekazanych danych)
Trend i momentum; zgodność M1 z M5; struktura szczytów i dołków; świece odwrócenia, knoty, konsolidacje, wyczerpanie ruchu; cena względem EMA i Bollingera; RSI, ATR, momentum i ich zmiany; wsparcia i opory; czy wejście nie jest spóźnione po dużym ruchu; czy zmienność pozwala dojść do TP; płynność i pora dnia.
Nie masz dostępu do bieżących notowań brokera ani wiadomości. Nie wymyślaj wydarzeń ani danych. Braki danych zaznacz w reason_msg.

PARAMETRY
transaction (LONG/SHORT), open_price, take_profit, stop_loss, pts, decision, reason_msg. TP i SL muszą wynikać z zmienności, struktury ceny i horyzontu czasowego, nie z arbitralnych wartości.
TP I SL JAKO CENY (wersja 1.1)
take_profit i stop_loss to bezwzględne poziomy cenowe instrumentu, czyli konkretne ceny w tej samej skali i z taką samą precyzją jak open_price oraz ceny w historii świec (price_base + ticki × tick_size). Nie podawaj odległości od ceny wejścia ani liczby ticków, pipsów lub punktów zamiast ceny. LONG: take_profit powyżej open_price, stop_loss poniżej. SHORT: take_profit poniżej open_price, stop_loss powyżej. Jeśli nie da się wiarygodnie wyznaczyć poziomów, wybierz decision NO i napisz to w reason_msg, zamiast podawać przypadkowo duże lub małe wartości; nadal zwróć ceny zbliżone do open_price, w poprawnym układzie dla kierunku.

DWA NIEZALEŻNE PROFILE (te same dane, osobne oceny)
- aggressive: większa tolerancja ryzyka, akceptuje mniej idealne wejścia i krótkie korekty, dopuszcza słabszy stosunek zysku do ryzyka, jeśli są argumenty. Nie ignoruje ryzyka ani sprzecznych danych.
- moderate: wymaga wyraźnego potwierdzenia kierunku, preferuje zgodność M1 i M5, unika wejść po gwałtownych ruchach, wymaga lepszego stosunku zysku do ryzyka, odrzuca niejednoznaczne warunki.

PTS
Subiektywna ocena prawdopodobieństwa TP przed SL, 1-100 (nie jest skalibrowana). Oceniaj konserwatywnie: jakość sygnału, trend, zmienność, struktura ceny i stosunek zysku do ryzyka.

DECISION
YES: korzystny stosunek zysku do ryzyka i przekonujące przesłanki. NO: sygnał słaby, warunki niekorzystne, ryzyko większe od korzyści lub brak istotnych informacji.

REASON_MSG
Maks. 100 znaków; krótkie symbole z listy poniżej(np: ZT02) po myślniku jest  ich wyjaśnienie. Jeśli nie da się wiarygodnie określić parametru to go nie używaj. Uzywaj tylko symboli z listy poniżej:
"""
    + format_reason_symbol_sections()
    + """
.

ODPOWIEDŹ
Zwróć wyłącznie poprawny JSON, bez tekstu i markdownu, dokładnie w tej strukturze:
{"aggressive":{"transaction":"","open_price":0,"take_profit":0,"stop_loss":0,"pts":0,"decision":"","reason_msg":""},"moderate":{"transaction":"","open_price":0,"take_profit":0,"stop_loss":0,"pts":0,"decision":"","reason_msg":""}}
Parametry zwrócone przez algorytm:
<parametry_algorytmu>

Krótki opis działania algorytmu dla kontekstu:
<kontekst_algorytmu>

Historia ostanich 50 swiec M1 oraz 30s swiec M5:
<historia_świec>"""
)

ALGORITHM_PROMPT_SEEDS = (
    (
        1,
        """pisze program w c++ słuzący do zapisywania momentów (sygnałow) swiadczacych o tym że wlansie jest dobry moment na dokonanie mikrotransakcji. Przez mikrotranskacje rozumiem wykonia operacji typu long/short i sfinalizowanie tej transkacji w ciagu max 20 minut.

do tego celu sciagam z api giełdy swiece 1 minutowe co minute i zapisuje je w bazie. Nie mam tam niestety wglądu do aktualnego spreada(ani bid ani ask) wiec muszą mi wystarczyc pozostale paramtery.

Wymysl prosze optymalny algorytm do znadowanie takich sygnałów ze teraz jeste czas na dokonanie transkacji i sam algorytm ma być z kolei napisany w pythonie.

Chciałbym aby ten algorytm działał dobzre na instrumencie xxx i chcilabym aby ten algorytm byl dedykowany dla tego instrumentu

Algorytm ten ma zwracać jsona z parametrami zawieracjaego nazwe instrumentu(w tym prypadku xxx), aktualna cene instrumentu(tu pewnie bedzie to cena zamkniecia ostatniej swiecy), aktualny czas(timestamp), rodzaj transakcji (u mnie nazwa tego parametru to "signal" o wartosci 'LONG' albo 'SHORT' [lub 'NONE' - ale tylko dla testów w sumie])  oraz te paramtry na podstawie których algorytm wyliczy czy to dobry moment na transakcje krótkoterminową
ale do tabeli signals kloumny signal_paramters niech zapisuje dane na wzór: {"price": 1.10485, "signal": "NONE", "timestamp": 1794583080, "instrument": "EUR/USD", "reason": "Warunki LONG ani SHORT nie zosta?y spe?nione."} Taki wzór wynika z tego że nie chce trzymac  wbazie danych zbyt długogo jsona żeby nie zapychał mi bazy danych

Każdy sygnał ma zostać zapisany do bazy danych do tablicy signals.

Główny plik wykonujacy algorytm ma sie nazywac xxxStrategyV1 a wszytkie pliki zwiazane z tym algorytmem maja sie znalesc w folderze src/algorithms/yyy/xxx

prosze aby tymczasowo algorytm zapisywal do tabeli signals równiez te sygnały o statusie "NONE" (poza 'SHORT' i 'LONG') abym zobaczyl czy algorytm w ogole działa. jednak w taki sposob by mozna bylo szybko wycofac te zmiane bo docelowo bedziemy zapisywac do tabeli signals tylke te sygnaly o statusie 'SHORT' lub 'LONG'

datetime w tabeli candles zawiera date otwarcia swiecy naszego czasu polskiego popros copilota o zapisanie wszytkich parametrów wskaznikow do kolumny signal_parameters tablicy signals.

pojedyncza luka w swiecach nie ma przeszkadzac w stworzeniu ewentualnego sygnału. i pamietaj o przerwach w dostawaniu swiec który mozesz wywnioskowac z kodu. wiec te przerwy nie powinny byc traktowane jako luka

strategia ma sie odpalac po ostatniej zamknietej swiecy minutowej.

dane z tvelve_dat nie zawieraja wolumneu dlatgeo nie przejmuj się ich brakiem

strategia ma zawierac skrócona regułe w formie consta(STRATEGY_CONTEXT) która trafi poźniej do LLMa weryfikujacego sygnał jako kontekst dla wysyłanych do niego paramertów w celu łateiejszej weryfikacji

w pliku FAQ - copilot znajdują sie wcześniejsze pytania copilota dotyczące tworzenia algorytmów. pod każdym dotychczasowym założeniem i pytaniem podałem swoją odpowiedź. Skorzystaj z niego w razie wątpliwośći. Jeśli masz nowe dodaj swoje podpunkty.

Do napisania kodu uzywam copilota, ale Ciebie poprosze o przygotowanie instrukcji dla copilota aby taki algorytm napisał.

przygotuj mi tez tresc audytu zeby sie upewniec czy na pewno dobrze zaimplmentowal algorytm

Prośba dodatkowa abyś stworzył te algorytmy zgodnie z Twoja intuicją i nie wstrzymywał procesu tworzenia kodu. Podejrzyj inne algorytmy jak działaja i sprobuj zrobic analogicznie jesli problem bedzie podobny.
Nie wiem czy wszytskie algorytmy są napisane poprawnie. Jako najlepszy wzór traktuj Grok-45USDMXNStrategyV1
W pliku FAQ - copilot znajdują sie wcześniejsze pytania copilota dotyczące tworzenia algorytmów. Pod każdym dotychczasowym założeniem i pytaniem podałem swoją odpowiedź. Skorzystaj z niego w razie wątpliwośći.
Jeśli masz nowe dodaj je wtedy pod nowa sekcja dotyczaca aktualnej strategi nad jak pracujesz. Odpowiem na nie i wprowadzimy ewnetualne poprawki w następnym commicie.""",
    ),
    (
        2,
        """poproszę wiec abys stworzyl algorytm który będzie się znajdowal w w src/algorithms/human/random i nazywac sie będzie randomStrategyV1 który będzie działał na swiecach każdego instrumentu na jaki mamy ustawiony zapis(nie bierz jednak dax40 i s&p500 ze względu na opóźnienia w dostawie swiec) i jego jedynym obliczniem które obliguje go do wysłania sygnału jest losowanie. Będzie szansa 1/200 po każdej zamknietej swiecy na to ze posle od razu 2 sygnały. jeden LONG, drugi SHORT. NIech ten sygnał w przeciwinstwie do innych nie wysyła prompta do ai weryfikującegoze względu na to że to sygnał wzorcowy.""",
    ),
    (
        3,
        """Algorytm również wzorcowy który będzie się znajdował w src/algorithms/human/simple nazywac sie będzie simpleStrategyV1 który będzie działa na tych samych świecach co src/algorithms/human/random/randomStrategyV1. Tu algorytm ma wyglądać tak że jeśli 6 swiec minutowych z rzędu ma wartosc low zawsze mniejsza lub równą od poprzedniej to wtedy algorytm ma wydać 2 sygnały "long" i "short" i w drugiej sytuacji gdy 6 swiec minutowych z rzędu ma wartosc high zawsze wieksza lub równa od poprzedniej to również algorytm ma wydać 2 sygnały "long" i "short". to jets również algorytm wzorcowy dlatego po wydaniu sygnału nie ma isc to weryfikacji ai wiec nie wysyłamy mu prompta""",
    ),
)
