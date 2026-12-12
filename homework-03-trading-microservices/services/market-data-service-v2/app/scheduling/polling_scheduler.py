import queue
import threading
import time
from datetime import datetime, time as dt_time, timedelta, timezone
from zoneinfo import ZoneInfo

import structlog

from config import (
    ALPHA_VANTAGE_REQUESTS_PER_DAY, ALPHA_VANTAGE_REQUESTS_PER_MINUTE,
    CURVE_POLL_TIME, CURVE_POLL_TIMEZONE,
    ECB_REQUESTS_PER_DAY, ECB_REQUESTS_PER_MINUTE,
    FINNHUB_REQUESTS_PER_DAY, FINNHUB_REQUESTS_PER_MINUTE,
    TWELVE_DATA_REQUESTS_PER_DAY, TWELVE_DATA_REQUESTS_PER_MINUTE,
    NBP_REQUESTS_PER_DAY, NBP_REQUESTS_PER_MINUTE,
    POLL_BUDGET_RESERVE, POLL_MIN_INTERVAL, POLL_RATE_LIMIT_BACKOFF,
    MARKET_CLOSED_AFTER, MARKET_CLOSED_INTERVAL,
)
from normalization.curve_normalizer import ECBCurveNormalizer, FREDCurveNormalizer, NBPCurveNormalizer
from normalization.quote_normalizer import (
    AlphaVantageNormalizer, ECBNormalizer, FinnhubNormalizer, NBPNormalizer, NormalizationError, TwelveDataNormalizer,
)
from providers.alpha_vantage import (
    AlphaVantageCommodityProvider, AlphaVantageEquityProvider, AlphaVantageEuropeanOptionProvider,
    AlphaVantageForexProvider, AlphaVantageFuturesProvider, AlphaVantageProvider,
)
from providers.base import NO_DATA, PREMIUM, RATE_LIMIT, ProviderError
from providers.ecb import ECBForexProvider, ECBProvider, ECBShortRateProvider, ECBYieldCurveProvider
from providers.finnhub import (
    FinnhubEquityProvider, FinnhubEuropeanOptionProvider, FinnhubFuturesProvider, FinnhubProvider,
)
from providers.fred import FREDShortRateProvider, FREDTreasuryYieldProvider
from providers.nbp import NBPForexProvider, NBPProvider, NBPReferenceRateProvider
from providers.twelve_data import (
    TwelveDataCommodityProvider, TwelveDataEquityProvider, TwelveDataEuropeanOptionProvider,
    TwelveDataForexProvider, TwelveDataFuturesProvider, TwelveDataProvider,
)

WAKE_INTERVAL = 1.0  # max delay to notice stop / a new subscription while waiting for the next round
PROBE_TTL = 300.0    # a probed quote seeds a subscription made within this time (no second request)


def _utcnow():
    return datetime.now(timezone.utc)


def _seconds_to_utc_midnight():
    now = _utcnow()
    midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    return (midnight - now).total_seconds()


def _next_daily_run(daily_at, timezone_name, now=None):
    """Next occurrence of HH:MM in timezone_name, returned as a UTC datetime"""
    hour, minute = (int(part) for part in daily_at.split(":"))
    local_timezone = ZoneInfo(timezone_name)
    now = now or _utcnow()
    local_now = now.astimezone(local_timezone)
    target = datetime.combine(local_now.date(), dt_time(hour, minute), tzinfo=local_timezone)
    if target <= local_now:
        target = datetime.combine(local_now.date() + timedelta(days=1), dt_time(hour, minute), tzinfo=local_timezone)
    return target.astimezone(timezone.utc)


class SourcePollingScheduler:
    """Polls one API source in rounds: one request per symbol, one after another.

    Round period is derived from the API limits so the daily budget lasts until the UTC reset
    (continuous PnL, even if only every ~2 h). Subscriptions come as full snapshots per kind
    (WATCHLIST, TRADES) through a queue.Queue and are applied only by the polling thread, so they need no lock.
    """
    SOURCE = None
    PROVIDERS = {}              # asset_class -> provider class
    NORMALIZER = None
    REQUESTS_PER_MINUTE = 0     # 0 = no limit
    REQUESTS_PER_DAY = 0

    def __init__(self, on_tick, min_interval=POLL_MIN_INTERVAL, budget_reserve=POLL_BUDGET_RESERVE,
                 rate_limit_backoff=POLL_RATE_LIMIT_BACKOFF, market_closed_after=MARKET_CLOSED_AFTER,
                 market_closed_interval=MARKET_CLOSED_INTERVAL):
        self._on_tick = on_tick
        self._min_interval = min_interval
        self._budget_reserve = budget_reserve
        self._rate_limit_backoff = rate_limit_backoff
        self._market_closed_after = market_closed_after
        self._market_closed_interval = market_closed_interval
        self._providers = {asset_class: cls() for asset_class, cls in self.PROVIDERS.items()}
        self._normalizer = self.NORMALIZER()
        self._events = queue.Queue()
        self._subscribers = {}          # kind -> {(asset_class, symbol): count}, polling thread only
        self._rejected = {}             # (asset_class, symbol) -> PREMIUM / NO_DATA, skipped until unsubscribed
        self._quotes = {}               # key -> (provider timestamp, perf_counter when it last changed)
        self._closed_until = {}         # key -> perf_counter of the next check while its market looks closed
        self._probed = {}               # key -> (provider timestamp, perf_counter) of a probe() not yet subscribed
        self._day = None
        self._requests_today = 0
        self._next_request_at = 0.0     # perf_counter, per-minute limit / rate-limit backoff
        self._round_interval = None
        self._next_round_at = None
        self._status_lock = threading.Lock()
        self._status = {}
        self.log = structlog.get_logger().bind(source=self.SOURCE)
        self._publish_status()

    # --- thread-safe API -------------------------------------------------

    @property
    def enabled(self):
        return all(provider.api_key or not provider.REQUIRES_API_KEY for provider in self._providers.values())

    def supports(self, asset_class, symbol):
        provider_cls = self.PROVIDERS.get(asset_class)
        return provider_cls is not None and provider_cls.supports_symbol(symbol)

    def replace_subscribers(self, kind, counts):
        """Replace all subscriptions of one kind with {(asset_class, symbol): count}"""
        unsupported = [f"{asset_class}:{symbol}" for asset_class, symbol in counts
                       if not self.supports(asset_class, symbol)]
        if unsupported:
            raise ValueError(f"{self.SOURCE} does not support {', '.join(unsupported)}")
        self._events.put((kind, {key: int(count) for key, count in counts.items() if count > 0}))

    def refresh(self):
        """Poll all subscribed symbols now instead of waiting for the next round"""
        self._events.put(("REFRESH", None))

    def probe(self, asset_class, symbol, last_timestamp=None):
        """One request now (API thread); raises ProviderError / NormalizationError. The tick is published unless the
        provider quote time equals last_timestamp (ISO), and seeds a following subscription (no second request)"""
        provider = self._providers[asset_class]
        tick = self._normalizer.normalize(provider.request(symbol), provider, symbol)
        self._events.put(("PROBE", ((asset_class, symbol), tick)))
        if tick.timestamp.isoformat() == last_timestamp:
            return tick
        try:
            self._on_tick(tick)
        except Exception:
            self.log.exception("tick_handler_failed", asset_class=asset_class, symbol=symbol)
        return tick

    def health(self):
        """ProviderHealth per asset class (request/success/error counters of the API calls)"""
        return {asset_class: provider.health.to_dict() for asset_class, provider in self._providers.items()}

    @property
    def status(self):
        with self._status_lock:
            return {**self._status, "enabled": self.enabled}

    def run(self, stop):
        if not self.enabled:
            self.log.warning("polling_disabled", reason="API key is not set")
            return
        self.log.info("polling_started")
        while not stop.is_set():
            round_started = time.perf_counter()
            self._apply_pending()
            keys = [key for key in self._polled_keys() if self._closed_until.get(key, 0.0) <= round_started]
            for key in keys:
                if stop.is_set():
                    break
                self._poll(key, stop)
            self._round_interval = self._next_interval(len(keys))
            deadline = round_started + self._round_interval
            self._next_round_at = _utcnow() + timedelta(seconds=max(deadline - time.perf_counter(), 0))
            self._publish_status()
            self._wait(deadline, stop)
        self.log.info("polling_stopped")

    # --- polling thread --------------------------------------------------

    def _apply(self, event):
        """Apply a subscription snapshot or REFRESH; return symbols to poll right away"""
        kind, counts = event
        if kind == "REFRESH":
            return self._polled_keys()
        if kind == "PROBE":
            key, tick = counts
            self._roll_day()
            self._requests_today += 1
            if key in self._subscribed_keys():
                self._is_repeated(key, tick)  # manual refresh: same bookkeeping as a regular poll
            else:
                self._probed[key] = (tick.timestamp, time.perf_counter())
            return []
        before = set(self._polled_keys())
        self._subscribers[kind] = counts
        subscribed = self._subscribed_keys()
        self._rejected = {key: status for key, status in self._rejected.items() if key in subscribed}
        self._quotes = {key: quote for key, quote in self._quotes.items() if key in subscribed}
        self._closed_until = {key: until for key, until in self._closed_until.items() if key in subscribed}
        now = time.perf_counter()
        self._probed = {key: probe for key, probe in self._probed.items() if now - probe[1] < PROBE_TTL}
        for key in subscribed - before:
            if key in self._probed:
                self._quotes[key] = self._probed.pop(key)
        return [key for key in self._polled_keys() if key not in before and key not in self._quotes]

    def _apply_pending(self):
        while True:
            try:
                self._apply(self._events.get_nowait())
            except queue.Empty:
                return

    def _subscribed_keys(self):
        return set().union(*self._subscribers.values())

    def _polled_keys(self):
        return [key for key in sorted(self._subscribed_keys()) if key not in self._rejected]

    def _roll_day(self):
        today = _utcnow().date()
        if today != self._day:
            self._day = today
            self._requests_today = 0

    def _next_interval(self, request_count):
        """Seconds between round starts: daily budget spread evenly until the UTC reset"""
        spacing = 60.0 / self.REQUESTS_PER_MINUTE if self.REQUESTS_PER_MINUTE else 0.0
        if self.REQUESTS_PER_DAY:
            self._roll_day()
            budget = self.REQUESTS_PER_DAY * (1 - self._budget_reserve) - self._requests_today
            spacing = max(spacing, _seconds_to_utc_midnight() / max(budget, 1))
        return max(max(request_count, 1) * spacing, self._min_interval)

    def _wait(self, deadline, stop):
        """Interruptible pause; a symbol subscribed for the first time is polled right away"""
        while not stop.is_set():
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                return
            try:
                event = self._events.get(timeout=min(remaining, WAKE_INTERVAL))
            except queue.Empty:
                continue
            for key in self._apply(event):
                self._poll(key, stop)
            self._publish_status()

    def _poll(self, key, stop):
        asset_class, symbol = key
        stop.wait(max(self._next_request_at - time.perf_counter(), 0))
        if stop.is_set():
            return
        self._roll_day()
        self._requests_today += 1
        if self.REQUESTS_PER_MINUTE:
            self._next_request_at = time.perf_counter() + 60.0 / self.REQUESTS_PER_MINUTE
        provider = self._providers[asset_class]
        try:
            tick = self._normalizer.normalize(provider.request(symbol), provider, symbol)
        except ProviderError as exc:
            if exc.status == RATE_LIMIT:
                self._next_request_at = time.perf_counter() + self._rate_limit_backoff
            elif exc.status in (PREMIUM, NO_DATA):
                self._rejected[key] = exc.status
            self.log.warning("poll_failed", asset_class=asset_class, symbol=symbol,
                             status=exc.status, error=exc.message)
            return
        except NormalizationError as exc:
            self.log.warning("normalization_failed", asset_class=asset_class, symbol=symbol, error=str(exc))
            return
        if self._is_repeated(key, tick):
            return
        try:
            self._on_tick(tick)
        except Exception:
            self.log.exception("tick_handler_failed", asset_class=asset_class, symbol=symbol)

    def _is_repeated(self, key, tick):
        """Same provider timestamp as last time = no new trade: not published. Unchanged for MARKET_CLOSED_AFTER
        means the market is closed (or the feed is EOD only): the symbol is then checked every MARKET_CLOSED_INTERVAL"""
        now = time.perf_counter()
        previous = self._quotes.get(key)
        if previous is None or previous[0] != tick.timestamp:
            self._quotes[key] = (tick.timestamp, now)
            if self._closed_until.pop(key, None) is not None:
                self.log.info("market_reopened", asset_class=key[0], symbol=key[1])
            return False
        if now - previous[1] >= self._market_closed_after:
            if key not in self._closed_until:
                self.log.info("market_closed", asset_class=key[0], symbol=key[1], quote_time=tick.timestamp.isoformat())
            self._closed_until[key] = now + self._market_closed_interval
        return True

    def _publish_status(self):
        subscribers = {}
        for kind, counts in sorted(self._subscribers.items()):
            for (asset_class, symbol), count in counts.items():
                subscribers.setdefault(f"{asset_class}:{symbol}", {})[kind] = count
        status = {
            "source": self.SOURCE,
            "asset_classes": sorted(self.PROVIDERS),
            "subscribers": dict(sorted(subscribers.items())),
            "rejected": {f"{asset_class}:{symbol}": reason
                         for (asset_class, symbol), reason in sorted(self._rejected.items())},
            "market_closed": [f"{asset_class}:{symbol}" for asset_class, symbol in sorted(self._closed_until)],
            "requests_today": self._requests_today,
            "requests_per_day": self.REQUESTS_PER_DAY or None,
            "requests_per_minute": self.REQUESTS_PER_MINUTE or None,
            "round_interval": round(self._round_interval, 1) if self._round_interval else None,
            "next_round_at": self._next_round_at.isoformat() if self._next_round_at else None,
        }
        with self._status_lock:
            self._status = status


class AlphaVantageScheduler(SourcePollingScheduler):
    """25 req/day: two symbols -> one round every ~2 h"""
    SOURCE = AlphaVantageProvider.SOURCE
    PROVIDERS = {cls.ASSET_CLASS: cls for cls in (
        AlphaVantageEquityProvider, AlphaVantageForexProvider, AlphaVantageCommodityProvider,
        AlphaVantageFuturesProvider, AlphaVantageEuropeanOptionProvider)}
    NORMALIZER = AlphaVantageNormalizer
    REQUESTS_PER_MINUTE = ALPHA_VANTAGE_REQUESTS_PER_MINUTE
    REQUESTS_PER_DAY = ALPHA_VANTAGE_REQUESTS_PER_DAY


class FinnhubScheduler(SourcePollingScheduler):
    """60 req/min, no daily limit: rounds every POLL_MIN_INTERVAL"""
    SOURCE = FinnhubProvider.SOURCE
    PROVIDERS = {cls.ASSET_CLASS: cls for cls in (
        FinnhubEquityProvider, FinnhubFuturesProvider, FinnhubEuropeanOptionProvider)}
    NORMALIZER = FinnhubNormalizer
    REQUESTS_PER_MINUTE = FINNHUB_REQUESTS_PER_MINUTE
    REQUESTS_PER_DAY = FINNHUB_REQUESTS_PER_DAY


class TwelveDataScheduler(SourcePollingScheduler):
    """8 req/min, 800/day: ~2 min per symbol per round"""
    SOURCE = TwelveDataProvider.SOURCE
    PROVIDERS = {cls.ASSET_CLASS: cls for cls in (
        TwelveDataEquityProvider, TwelveDataForexProvider, TwelveDataCommodityProvider,
        TwelveDataFuturesProvider, TwelveDataEuropeanOptionProvider)}
    NORMALIZER = TwelveDataNormalizer
    REQUESTS_PER_MINUTE = TWELVE_DATA_REQUESTS_PER_MINUTE
    REQUESTS_PER_DAY = TWELVE_DATA_REQUESTS_PER_DAY


class NBPScheduler(SourcePollingScheduler):
    """Official PLN fixings (table A, once per business day), no API key; unchanged fixing -> market_closed pacing"""
    SOURCE = NBPProvider.SOURCE
    PROVIDERS = {NBPForexProvider.ASSET_CLASS: NBPForexProvider}
    NORMALIZER = NBPNormalizer
    REQUESTS_PER_MINUTE = NBP_REQUESTS_PER_MINUTE
    REQUESTS_PER_DAY = NBP_REQUESTS_PER_DAY


class ECBScheduler(SourcePollingScheduler):
    """Official EUR/XXX reference rates (EXR, once per business day), no API key; unchanged rate -> market_closed pacing"""
    SOURCE = ECBProvider.SOURCE
    PROVIDERS = {ECBForexProvider.ASSET_CLASS: ECBForexProvider}
    NORMALIZER = ECBNormalizer
    REQUESTS_PER_MINUTE = ECB_REQUESTS_PER_MINUTE
    REQUESTS_PER_DAY = ECB_REQUESTS_PER_DAY


class PollingScheduler:
    """One scheduler (thread) per source; fans out subscription snapshots to the source chosen by the user"""
    SCHEDULERS = (AlphaVantageScheduler, FinnhubScheduler, TwelveDataScheduler, NBPScheduler, ECBScheduler)

    def __init__(self, on_tick, schedulers=SCHEDULERS):
        self.sources = {cls.SOURCE: cls(on_tick) for cls in schedulers}

    def validate(self, source, asset_class, symbol):
        """Raise ValueError (user-facing message) unless source can poll the symbol"""
        if not source:
            raise ValueError(f"source is required for {asset_class}:{symbol}, one of {sorted(self.sources)}")
        scheduler = self.sources.get(source)
        if scheduler is None:
            raise ValueError(f"unknown source {source!r}, expected one of {sorted(self.sources)}")
        if not scheduler.enabled:
            raise ValueError(f"{source} is disabled (API key is not set)")
        if not scheduler.supports(asset_class, symbol):
            raise ValueError(f"{source} does not support {asset_class}:{symbol}")

    def probe(self, source, asset_class, symbol, last_timestamp=None):
        """Validate, then request the symbol once (see SourcePollingScheduler.probe)"""
        self.validate(source, asset_class, symbol)
        return self.sources[source].probe(asset_class, symbol, last_timestamp)

    def replace_subscribers(self, kind, entries):
        """entries: validated (source, asset_class, symbol, count); sources not listed lose all subscriptions of kind"""
        per_source = {name: {} for name in self.sources}
        for source, asset_class, symbol, count in entries:
            counts = per_source[source]
            counts[(asset_class, symbol)] = counts.get((asset_class, symbol), 0) + count
        for name, counts in per_source.items():
            self.sources[name].replace_subscribers(kind, counts)

    def status(self):
        return [scheduler.status for scheduler in self.sources.values()]

    def threads(self, stop):
        return [threading.Thread(target=scheduler.run, args=(stop,), name=f"poll-{source.lower()}", daemon=True)
                for source, scheduler in self.sources.items()]


class CurveSourceScheduler:
    """Polls one official source of rates once daily at DAILY_AT (in TIMEZONE) and publishes CURVE_POINT events.

    Each (provider, symbol) is fetched and normalized independently so one failed tenor does not block the others.
    A point is published only when its observation date (as_of_date) changes.
    """
    SOURCE = None
    REQUESTS = ()      # (provider class, symbols)
    NORMALIZER = None
    DAILY_AT = CURVE_POLL_TIME
    TIMEZONE = CURVE_POLL_TIMEZONE

    def __init__(self, on_curve, daily_at=None, timezone_name=None):
        self._on_curve = on_curve
        self._daily_at = self.DAILY_AT if daily_at is None else daily_at
        self._timezone_name = self.TIMEZONE if timezone_name is None else timezone_name
        self._requests = [(cls(), symbols) for cls, symbols in self.REQUESTS]
        self._normalizer = self.NORMALIZER()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._as_of = {}            # (curve_name, tenor) -> as_of_date of the last published point
        self._next_round_at = None
        self.log = structlog.get_logger().bind(source=self.SOURCE, component="curves")

    @property
    def enabled(self):
        return all(provider.api_key or not provider.REQUIRES_API_KEY for provider, _ in self._requests)

    def seed(self, points):
        """Curve points restored from DB, so a restart does not republish the same observation date"""
        with self._lock:
            for point in points:
                if point.get("provider") == self.SOURCE and point.get("as_of_date") and point.get("tenor"):
                    self._as_of[(point["curve_name"], point["tenor"])] = point["as_of_date"]

    def refresh(self):
        """Poll now instead of waiting for the next daily run"""
        self._wake.set()

    @property
    def status(self):
        with self._lock:
            points = {f"{curve_name}:{tenor}": as_of for (curve_name, tenor), as_of in sorted(self._as_of.items())}
        return {
            "source": self.SOURCE,
            "enabled": self.enabled,
            "points": points,
            "daily_at": f"{self._daily_at} {self._timezone_name}",
            "next_round_at": self._next_round_at.isoformat() if self._next_round_at else None,
            "health": {provider.DATA_TYPE: provider.health.to_dict() for provider, _ in self._requests},
        }

    def run(self, stop):
        if not self.enabled:
            self.log.warning("curve_polling_disabled", reason="API key is not set")
            return
        self.log.info("curve_polling_started", daily_at=f"{self._daily_at} {self._timezone_name}")
        while not stop.is_set():
            self._wake.clear()
            for provider, symbols in self._requests:
                for symbol in symbols:
                    if stop.is_set():
                        break
                    self._poll_point(provider, symbol)
            now = _utcnow()
            self._next_round_at = _next_daily_run(self._daily_at, self._timezone_name, now)
            self._wait(stop, max((self._next_round_at - now).total_seconds(), 0.0))
        self.log.info("curve_polling_stopped")

    def _poll_point(self, provider, symbol):
        try:
            payload = provider.request(symbol)
            point = self._normalizer.normalize(payload, provider, symbol)
        except ProviderError as exc:
            self.log.warning("curve_poll_failed", data_type=provider.DATA_TYPE, symbol=symbol,
                             status=exc.status, error=exc.message)
            return
        except (ValueError, KeyError, IndexError, StopIteration) as exc:
            self.log.warning("curve_normalization_failed", data_type=provider.DATA_TYPE, symbol=symbol, error=repr(exc))
            return
        key = (point.curve_name, point.tenor)
        with self._lock:
            if self._as_of.get(key) == point.as_of_date:
                return
            self._as_of[key] = point.as_of_date
        try:
            self._on_curve(point)
        except Exception:
            self.log.exception("curve_handler_failed", curve_name=point.curve_name, tenor=point.tenor)
            return
        self.log.info("curve_point_published", curve_name=point.curve_name, tenor=point.tenor,
                      rate=point.rate, as_of_date=point.as_of_date)

    def _wait(self, stop, seconds):
        deadline = time.perf_counter() + seconds
        while not stop.wait(WAKE_INTERVAL):
            if self._wake.is_set() or time.perf_counter() >= deadline:
                return


class ECBCurveScheduler(CurveSourceScheduler):
    """EUR: government zero yield points (per tenor) + €STR; no API key"""
    SOURCE = "ECB"
    REQUESTS = (
        (ECBYieldCurveProvider, ECBYieldCurveProvider.TENORS),
        (ECBShortRateProvider, ("ESTR",)),
    )
    NORMALIZER = ECBCurveNormalizer


class FREDCurveScheduler(CurveSourceScheduler):
    """USD: Treasury par yield points (one request per tenor) + SOFR; requires FRED_API_KEY"""
    SOURCE = "FRED"
    REQUESTS = (
        (FREDTreasuryYieldProvider, tuple(FREDTreasuryYieldProvider.SERIES.values())),
        (FREDShortRateProvider, ("SOFR",)),
    )
    NORMALIZER = FREDCurveNormalizer


class NBPCurveScheduler(CurveSourceScheduler):
    """PLN: NBP reference rate from static XML; no API key"""
    SOURCE = "NBP"
    REQUESTS = ((NBPReferenceRateProvider, ("REFERENCE_RATE",)),)
    NORMALIZER = NBPCurveNormalizer


class CurvePollingScheduler:
    """One curve scheduler (thread) per official source"""
    SCHEDULERS = (ECBCurveScheduler, FREDCurveScheduler, NBPCurveScheduler)

    def __init__(self, on_curve, schedulers=SCHEDULERS):
        self.sources = {cls.SOURCE: cls(on_curve) for cls in schedulers}

    def seed(self, curves):
        for scheduler in self.sources.values():
            scheduler.seed(curves)

    def refresh(self):
        for scheduler in self.sources.values():
            scheduler.refresh()

    def status(self):
        return {source: scheduler.status for source, scheduler in self.sources.items()}

    def threads(self, stop):
        return [threading.Thread(target=scheduler.run, args=(stop,), name=f"curves-{source.lower()}", daemon=True)
                for source, scheduler in self.sources.items()]