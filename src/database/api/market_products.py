"""Rejestr aktywnych instrumentów i kalendarzy sesji rynkowych."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import pandas_market_calendars as market_calendars


@dataclass(frozen=True)
class SessionWindow:
    """Opisuje przedział handlu w lokalnym czasie danej giełdy."""

    start_minute: int
    end_minute: int

    def contains(self, minute_of_day: int) -> bool:
        """Sprawdza, czy minuta dnia należy do przedziału handlu."""
        return self.start_minute <= minute_of_day < self.end_minute


@dataclass(frozen=True)
class MarketProfile:
    """Przechowuje strefę czasową i tygodniowy kalendarz jednego typu rynku."""

    market_type: str
    timezone_name: str
    sessions_by_weekday: tuple[tuple[SessionWindow, ...], ...]
    summer_sessions_by_weekday: (
        tuple[tuple[SessionWindow, ...], ...] | None
    ) = None
    holiday_calendar: str | None = None
    use_calendar_session_hours: bool = False

    def is_open(self, utc_time: datetime) -> bool:
        """Zwraca informację, czy rynek jest otwarty w podanym czasie UTC."""
        if utc_time.tzinfo is None or utc_time.utcoffset() is None:
            raise ValueError("Czas rynku musi zawierać strefę czasową.")
        local_time = utc_time.astimezone(ZoneInfo(self.timezone_name))
        minute_of_day = local_time.hour * 60 + local_time.minute
        sessions = self.sessions_by_weekday
        if (
            self.summer_sessions_by_weekday is not None
            and local_time.dst() != timedelta(0)
        ):
            sessions = self.summer_sessions_by_weekday
        if not any(
            session.contains(minute_of_day)
            for session in sessions[local_time.weekday()]
        ):
            return False
        if self.holiday_calendar is None:
            return True

        trading_date = local_time.date()
        if (
            self.use_calendar_session_hours
            and minute_of_day >= 18 * 60
        ) or (local_time.weekday() == 6 and minute_of_day >= 17 * 60):
            trading_date += timedelta(days=1)
        if not _has_exchange_session(self.holiday_calendar, trading_date):
            return False
        if not self.use_calendar_session_hours:
            return True

        session_bounds = _exchange_session_bounds(
            self.holiday_calendar, trading_date
        )
        return (
            session_bounds is not None
            and session_bounds[0] <= utc_time < session_bounds[1]
        )


@lru_cache(maxsize=512)
def _has_exchange_session(calendar_name: str, trading_date: date) -> bool:
    """Sprawdza lokalny kalendarz i nie wykonuje żądań sieciowych.

    Args:
        calendar_name: Nazwa kalendarza obsługiwanego przez bibliotekę.
        trading_date: Data sesji w kalendarzu giełdowym.

    Returns:
        True, jeśli giełda ma tego dnia sesję.

    Raises:
        RuntimeError: Gdy biblioteka nie zna wskazanego kalendarza.
    """
    calendar = market_calendars.get_calendar(calendar_name)
    sessions = calendar.valid_days(
        start_date=trading_date,
        end_date=trading_date,
    )
    return not sessions.empty


@lru_cache(maxsize=512)
def _exchange_session_bounds(
    calendar_name: str,
    trading_date: date,
) -> tuple[datetime, datetime] | None:
    """Zwraca granice sesji giełdy w UTC, także dla skróconego dnia.

    Args:
        calendar_name: Nazwa kalendarza obsługiwanego przez bibliotekę.
        trading_date: Data sesji w kalendarzu giełdowym.

    Returns:
        Czas otwarcia i zamknięcia albo None, jeśli nie ma sesji.

    Raises:
        RuntimeError: Gdy biblioteka nie zna wskazanego kalendarza.
    """
    calendar = market_calendars.get_calendar(calendar_name)
    schedule = calendar.schedule(
        start_date=trading_date,
        end_date=trading_date,
    )
    if schedule.empty:
        return None
    session = schedule.iloc[0]
    return (
        session["market_open"].to_pydatetime(),
        session["market_close"].to_pydatetime(),
    )


@dataclass(frozen=True)
class MarketProduct:
    """Opisuje symbol produktu, jego sesję i źródło danych."""

    symbol: str
    profile_name: str
    data_source: str = "twelve_data"
    stale_threshold_minutes: int = 3


_CLOSED_DAY: tuple[SessionWindow, ...] = ()
_ALL_DAY = (SessionWindow(0, 24 * 60),)

MARKET_PROFILES = {
    "forex_ny_24_5": MarketProfile(
        market_type="forex",
        timezone_name="America/New_York",
        sessions_by_weekday=(
            _ALL_DAY,
            _ALL_DAY,
            _ALL_DAY,
            _ALL_DAY,
            (SessionWindow(0, 17 * 60),),
            _CLOSED_DAY,
            (SessionWindow(17 * 60, 24 * 60),),
        ),
    ),
    "us_equity": MarketProfile(
        market_type="equity",
        timezone_name="America/New_York",
        sessions_by_weekday=(
            (SessionWindow(9 * 60 + 30, 16 * 60),),
            (SessionWindow(9 * 60 + 30, 16 * 60),),
            (SessionWindow(9 * 60 + 30, 16 * 60),),
            (SessionWindow(9 * 60 + 30, 16 * 60),),
            (SessionWindow(9 * 60 + 30, 16 * 60),),
            _CLOSED_DAY,
            _CLOSED_DAY,
        ),
        holiday_calendar="NYSE",
        use_calendar_session_hours=True,
    ),
    "crypto_24_7": MarketProfile(
        market_type="crypto",
        timezone_name="UTC",
        sessions_by_weekday=(_ALL_DAY,) * 7,
    ),
    "dax_index": MarketProfile(
        market_type="index",
        timezone_name="Europe/Berlin",
        sessions_by_weekday=(
            (SessionWindow(70, 22 * 60),),
            (SessionWindow(70, 22 * 60),),
            (SessionWindow(70, 22 * 60),),
            (SessionWindow(70, 22 * 60),),
            (SessionWindow(70, 22 * 60),),
            _CLOSED_DAY,
            _CLOSED_DAY,
        ),
        summer_sessions_by_weekday=(
            (SessionWindow(130, 22 * 60),),
            (SessionWindow(130, 22 * 60),),
            (SessionWindow(130, 22 * 60),),
            (SessionWindow(130, 22 * 60),),
            (SessionWindow(130, 22 * 60),),
            _CLOSED_DAY,
            _CLOSED_DAY,
        ),
        holiday_calendar="XETR",
    ),
    "sp500_futures": MarketProfile(
        market_type="futures",
        timezone_name="America/New_York",
        sessions_by_weekday=(
            (SessionWindow(0, 17 * 60), SessionWindow(18 * 60, 24 * 60)),  # Poniedziałek - przerwa 17-18
            (SessionWindow(0, 17 * 60), SessionWindow(18 * 60, 24 * 60)),  # Wtorek - przerwa 17-18
            (SessionWindow(0, 17 * 60), SessionWindow(18 * 60, 24 * 60)),  # Środa - przerwa 17-18
            (SessionWindow(0, 17 * 60), SessionWindow(18 * 60, 24 * 60)),  # Czwartek - przerwa 17-18
            (SessionWindow(0, 17 * 60),),  # Piątek - zamyka się o 17:00
            _CLOSED_DAY,  # Sobota
            (SessionWindow(17 * 60, 24 * 60),),  # Niedziela - od 17:00
        ),
        holiday_calendar="CME_Equity",
        use_calendar_session_hours=True,
    ),
    "gold_spot": MarketProfile(
        market_type="metal",
        timezone_name="America/New_York",
        sessions_by_weekday=(
            (SessionWindow(0, 17 * 60), SessionWindow(18 * 60, 24 * 60)),  # Poniedziałek
            (SessionWindow(0, 17 * 60), SessionWindow(18 * 60, 24 * 60)),  # Wtorek
            (SessionWindow(0, 17 * 60), SessionWindow(18 * 60, 24 * 60)),  # Środa
            (SessionWindow(0, 17 * 60), SessionWindow(18 * 60, 24 * 60)),  # Czwartek
            (SessionWindow(0, 17 * 60),),  # Piątek - do 17:00
            _CLOSED_DAY,  # Sobota - zamknięte
            (SessionWindow(18 * 60, 24 * 60),),  # Niedziela - od 18:00
        ),
    ),
}

# Lista określa instrumenty udostępniane monitorowi i endpointom API.
MONITORED_PRODUCTS = (
    MarketProduct("EUR/USD", "forex_ny_24_5"),
    MarketProduct("USD/MXN", "forex_ny_24_5"),
    MarketProduct("USD/JPY", "forex_ny_24_5"),
    MarketProduct("XAU/USD", "gold_spot"),
    MarketProduct("BTC/USD", "crypto_24_7", stale_threshold_minutes=5),
    MarketProduct("AAPL", "us_equity"),
    MarketProduct(
        "GER30", "dax_index", "ibkr", stale_threshold_minutes=5
    ),
    MarketProduct(
        "ES", "sp500_futures", "ibkr", stale_threshold_minutes=5
    ),
)


def get_market_profile(symbol: str) -> MarketProfile:
    """Zwraca profil instrumentu lub zgłasza błąd dla nieznanego symbolu."""
    for product in MONITORED_PRODUCTS:
        if product.symbol == symbol:
            return MARKET_PROFILES[product.profile_name]
    raise ValueError(f"Instrument {symbol} nie jest skonfigurowany.")


def is_market_open(symbol: str, utc_time: datetime) -> bool:
    """Sprawdza sesję właściwą dla skonfigurowanego instrumentu."""
    return get_market_profile(symbol).is_open(utc_time)


def get_monitored_symbols() -> tuple[str, ...]:
    """Zwraca symbole aktywne w monitorze w kolejności z konfiguracji."""
    return tuple(product.symbol for product in MONITORED_PRODUCTS)


def get_stale_candle_threshold_minutes(symbol: str) -> int:
    """Zwraca próg alarmu świeżości przypisany do instrumentu.

    Args:
        symbol: Symbol produktu z aktywnego rejestru.

    Returns:
        Liczbę brakujących minut sesji przed zgłoszeniem alarmu.

    Raises:
        ValueError: Gdy symbol nie należy do aktywnego rejestru.
    """
    for product in MONITORED_PRODUCTS:
        if product.symbol == symbol:
            return product.stale_threshold_minutes
    raise ValueError(f"Instrument {symbol} nie jest skonfigurowany.")


def get_open_symbols(utc_time: datetime) -> tuple[str, ...]:
    """Zwraca tylko aktywne produkty, których sesje są teraz otwarte."""
    return tuple(
        product.symbol
        for product in MONITORED_PRODUCTS
        if MARKET_PROFILES[product.profile_name].is_open(utc_time)
    )


def is_monitored_product(symbol: str) -> bool:
    """Sprawdza, czy symbol należy do aktywnej konfiguracji produktów."""
    return any(product.symbol == symbol for product in MONITORED_PRODUCTS)


def is_ibkr_product(symbol: str) -> bool:
    """Sprawdza, czy produkt korzysta ze strumienia danych IBKR."""
    return any(
        product.symbol == symbol and product.data_source == "ibkr"
        for product in MONITORED_PRODUCTS
    )


def _validate_profile_configuration() -> None:
    """Sprawdza profile i powiązania produktów przy imporcie modułu."""
    for profile in MARKET_PROFILES.values():
        if len(profile.sessions_by_weekday) != 7:
            raise ValueError(
                f"Profil {profile.market_type} musi zawierać 7 dni tygodnia."
            )
        if (
            profile.summer_sessions_by_weekday is not None
            and len(profile.summer_sessions_by_weekday) != 7
        ):
            raise ValueError(
                f"Profil letni {profile.market_type} musi zawierać 7 dni tygodnia."
            )
        ZoneInfo(profile.timezone_name)
        if profile.holiday_calendar is not None:
            market_calendars.get_calendar(profile.holiday_calendar)
        schedules = (profile.sessions_by_weekday,)
        if profile.summer_sessions_by_weekday is not None:
            schedules += (profile.summer_sessions_by_weekday,)
        for schedule in schedules:
            for daily_sessions in schedule:
                previous_end = 0
                for session in daily_sessions:
                    if (
                        session.start_minute < previous_end
                        or session.start_minute < 0
                        or session.end_minute > 24 * 60
                        or session.start_minute >= session.end_minute
                    ):
                        raise ValueError(
                            f"Profil {profile.market_type} zawiera "
                            "nieprawidłową sesję."
                        )
                    previous_end = session.end_minute

    known_profiles = set(MARKET_PROFILES)
    configured_symbols = set()
    for product in MONITORED_PRODUCTS:
        valid_symbol = (
            0 < len(product.symbol) <= 32
            and product.symbol.isascii()
            and product.symbol == product.symbol.upper()
            and all(
                character.isalnum() or character in "./_-"
                for character in product.symbol
            )
        )
        if not valid_symbol:
            raise ValueError(f"Nieprawidłowy symbol produktu: {product.symbol}.")
        if product.symbol in configured_symbols:
            raise ValueError(f"Powtórzony symbol produktu: {product.symbol}.")
        if product.profile_name not in known_profiles:
            raise ValueError(
                f"Brak profilu {product.profile_name} dla {product.symbol}."
            )
        configured_symbols.add(product.symbol)


_validate_profile_configuration()
