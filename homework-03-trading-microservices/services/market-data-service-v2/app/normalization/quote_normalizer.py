from abc import ABC, abstractmethod
from datetime import datetime, timezone

from normalization.market_data_models import MarketDataTick


class NormalizationError(ValueError):
    """Raw provider payload lacks the fields required for a quote"""


def _to_float(value):
    """Provider numbers often come as strings; '' / '.' / None mean 'no value'"""
    if value in (None, "", "."):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _from_unix(seconds):
    return datetime.fromtimestamp(int(seconds), tz=timezone.utc)


def _from_text(value, fmt):
    return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)


def sdmx_latest_value(payload):
    """Single-series ECB SDMX-JSON -> (as_of_date, float value)"""
    try:
        dates = [value["id"] for value in payload["structure"]["dimensions"]["observation"][0]["values"]]
        if not dates:
            raise NormalizationError("no observation dates in ECB payload")
        latest = str(len(dates) - 1)
        for series in payload["dataSets"][0]["series"].values():
            value = series["observations"].get(latest, [None])[0]
            if value is not None:
                return dates[-1], float(value)
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise NormalizationError(f"invalid ECB SDMX-JSON payload: {exc}") from exc
    raise NormalizationError("no value in the latest ECB observation")


class QuoteNormalizer(ABC):
    """Maps a raw provider payload to MarketDataTick; source/asset_class come from the provider"""

    @abstractmethod
    def normalize(self, quote, provider, symbol, received_at=None):
        """Return MarketDataTick for the raw payload `quote` of `provider`; raises NormalizationError"""

    def _tick(self, quote, provider, symbol, timestamp, last, currency,
              bid=None, ask=None, received_at=None):
        # Without a two-sided quote, last is used as mid/spot and bid/ask stay None (see README)
        if last is None and (bid is None or ask is None):
            raise NormalizationError(f"{provider.SOURCE} {symbol}: no price in payload")
        mid = (bid + ask) / 2 if bid is not None and ask is not None else last
        received_at = received_at or datetime.now(timezone.utc)
        return MarketDataTick(
            symbol=symbol,
            asset_class=provider.ASSET_CLASS,
            source=provider.SOURCE,
            timestamp=timestamp or received_at,
            currency=currency,
            bid=bid,
            ask=ask,
            mid=mid,
            spot=mid,
            last=last if last is not None else mid,
            extra={"received_at": received_at.isoformat()},
            provider_payload=quote,
        )


class AlphaVantageNormalizer(QuoteNormalizer):
    """GLOBAL_QUOTE (equity), CURRENCY_EXCHANGE_RATE (FX, has bid/ask), commodity series (daily)"""

    def normalize(self, quote, provider, symbol, received_at=None):
        if quote.get("Global Quote"):
            return self._global_quote(quote, provider, symbol, received_at)
        if quote.get("Realtime Currency Exchange Rate"):
            return self._exchange_rate(quote, provider, symbol, received_at)
        if quote.get("data"):
            return self._commodity(quote, provider, symbol, received_at)
        raise NormalizationError(f"{provider.SOURCE} {symbol}: unsupported payload")

    def _global_quote(self, quote, provider, symbol, received_at):
        data = quote["Global Quote"]
        day = data.get("07. latest trading day")
        # US tickers have no exchange suffix; intl (e.g. 'BMW.DEX') currency is not in the payload
        currency = "USD" if "." not in symbol else None
        return self._tick(quote, provider, symbol,
                          timestamp=_from_text(day, "%Y-%m-%d") if day else None,
                          last=_to_float(data.get("05. price")), currency=currency,
                          received_at=received_at)

    def _exchange_rate(self, quote, provider, symbol, received_at):
        data = quote["Realtime Currency Exchange Rate"]
        refreshed = data.get("6. Last Refreshed")
        return self._tick(quote, provider, symbol,
                          timestamp=_from_text(refreshed, "%Y-%m-%d %H:%M:%S") if refreshed else None,
                          last=_to_float(data.get("5. Exchange Rate")),
                          currency=data.get("3. To_Currency Code"),
                          bid=_to_float(data.get("8. Bid Price")),
                          ask=_to_float(data.get("9. Ask Price")),
                          received_at=received_at)

    def _commodity(self, quote, provider, symbol, received_at):
        # Newest first; missing days come as value '.'
        point = next((row for row in quote["data"] if _to_float(row.get("value")) is not None), None)
        if point is None:
            raise NormalizationError(f"{provider.SOURCE} {symbol}: no commodity value")
        return self._tick(quote, provider, symbol,
                          timestamp=_from_text(point["date"], "%Y-%m-%d"),
                          last=_to_float(point["value"]), currency="USD",
                          received_at=received_at)


class FinnhubNormalizer(QuoteNormalizer):
    """/quote: c = current price, t = Unix seconds; no bid/ask, no currency (free plan is US only)"""

    def normalize(self, quote, provider, symbol, received_at=None):
        seconds = quote.get("t")
        return self._tick(quote, provider, symbol,
                          timestamp=_from_unix(seconds) if seconds else None,
                          last=_to_float(quote.get("c")), currency="USD",
                          received_at=received_at)


class ECBNormalizer(QuoteNormalizer):
    """ECB EXR SDMX-JSON: official EUR/XXX reference rate (single daily fixing, no bid/ask)"""

    def normalize(self, quote, provider, symbol, received_at=None):
        day, rate = sdmx_latest_value(quote)
        currency = symbol.partition("/")[2].upper() or None
        return self._tick(quote, provider, symbol,
                          timestamp=_from_text(day, "%Y-%m-%d") if day else None,
                          last=rate, currency=currency,
                          received_at=received_at)


class NBPNormalizer(QuoteNormalizer):
    """/exchangerates/rates/{A|C}/{code}/last/1/: official fixing in PLN, table A = mid, table C = bid/ask"""

    def normalize(self, quote, provider, symbol, received_at=None):
        rates = quote.get("rates") or []
        if not rates:
            raise NormalizationError(f"{provider.SOURCE} {symbol}: no fixing in payload")
        rate = rates[0]
        day = rate.get("effectiveDate")
        return self._tick(quote, provider, symbol,
                          timestamp=_from_text(day, "%Y-%m-%d") if day else None,
                          last=_to_float(rate.get("mid")), currency="PLN",
                          bid=_to_float(rate.get("bid")), ask=_to_float(rate.get("ask")),
                          received_at=received_at)


class TwelveDataNormalizer(QuoteNormalizer):
    """/quote: close = last price, last_quote_at = Unix seconds; no bid/ask"""

    def normalize(self, quote, provider, symbol, received_at=None):
        # 'timestamp' is the start of the daily bar, 'last_quote_at' the actual quote time
        seconds = quote.get("last_quote_at") or quote.get("timestamp")
        # FX/commodity pairs have no 'currency' field, the quote currency follows the '/'
        currency = quote.get("currency") or symbol.partition("/")[2] or None
        return self._tick(quote, provider, symbol,
                          timestamp=_from_unix(seconds) if seconds else None,
                          last=_to_float(quote.get("close")), currency=currency,
                          received_at=received_at)
