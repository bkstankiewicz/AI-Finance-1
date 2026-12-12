from config import STREAM_URL_AV, ALPHA_VANTAGE_API_KEY, ALPHA_VANTAGE_TIMEOUT
from providers.base import BaseProvider, ProviderError, ERROR, NO_ACCESS, NO_DATA, PREMIUM, RATE_LIMIT

# Free plan: 25 req/day (not enforced here - poll interval must respect it), max ~1 req/s.
# Free: GLOBAL_QUOTE (US + intl EOD, e.g. 'BMW.DEX'), CURRENCY_EXCHANGE_RATE (FX + crypto, has bid/ask),
#   commodities WTI/BRENT/NATURAL_GAS/COPPER (daily), TREASURY_YIELD, HISTORICAL_OPTIONS.
# Premium: FX_INTRADAY, REALTIME_BULK_QUOTES, REALTIME_OPTIONS, realtime US, indices.
# Errors come as HTTP 200 with "Information" (premium / limit), "Note" (limit) or "Error Message".


class AlphaVantageProvider(BaseProvider):
    """Alpha Vantage REST (single /query endpoint selected by `function`); returns the raw payload"""
    SOURCE = "ALPHA_VANTAGE"
    API_KEY = ALPHA_VANTAGE_API_KEY
    BASE_URL = STREAM_URL_AV
    TIMEOUT = ALPHA_VANTAGE_TIMEOUT
    FUNCTION = None

    def _endpoint(self, symbol):
        return "", {"function": self.FUNCTION, **self._params(symbol)}

    def _params(self, symbol):
        return {"symbol": symbol}

    def _url(self, path, params):
        return super()._url(path, {**params, "apikey": self.api_key})

    def _check_payload(self, payload):
        super()._check_payload(payload)
        if not isinstance(payload, dict):
            return
        if "Error Message" in payload:
            raise ProviderError(ERROR, payload["Error Message"])
        info = payload.get("Information") or payload.get("Note")
        if info:
            lowered = info.lower()
            if "premium endpoint" in lowered:
                status = PREMIUM
            elif "apikey" in lowered:
                status = NO_ACCESS
            else:
                status = RATE_LIMIT
            raise ProviderError(status, info)
        # Unknown symbols come back as e.g. {"Global Quote": {}}; commodities as {"data": []}
        if not any(payload.values()) or payload.get("data") == []:
            raise ProviderError(NO_DATA, "no quote for symbol")


class AlphaVantageEquityProvider(AlphaVantageProvider):
    """Stocks/ETFs incl. intl EOD, symbol e.g. 'AAPL', 'BMW.DEX'"""
    ASSET_CLASS = "EQUITY"
    FUNCTION = "GLOBAL_QUOTE"


class AlphaVantageForexProvider(AlphaVantageProvider):
    """FX pairs, symbol e.g. 'EUR/USD'"""
    ASSET_CLASS = "FOREX"
    FUNCTION = "CURRENCY_EXCHANGE_RATE"

    def _params(self, symbol):
        from_currency, sep, to_currency = symbol.partition("/")
        if not sep or not from_currency or not to_currency:
            raise ProviderError(ERROR, f"FX symbol must be 'BASE/QUOTE', got {symbol!r}")
        return {"from_currency": from_currency, "to_currency": to_currency}


class AlphaVantageCommodityProvider(AlphaVantageProvider):
    """Daily commodity series; the symbol is the API function itself, e.g. 'WTI', 'BRENT'"""
    ASSET_CLASS = "COMMODITY"
    SUPPORTED = ("WTI", "BRENT", "NATURAL_GAS", "COPPER")
    INTERVAL = "daily"

    @classmethod
    def supports_symbol(cls, symbol):
        return symbol.upper() in cls.SUPPORTED

    def _endpoint(self, symbol):
        function = symbol.upper()
        if function not in self.SUPPORTED:
            raise ProviderError(ERROR, f"unsupported commodity {symbol!r}, expected one of {self.SUPPORTED}")
        return "", {"function": function, "interval": self.INTERVAL}


class AlphaVantageFuturesProvider(AlphaVantageCommodityProvider):
    """Daily spot of the futures underlying commodity, symbol = underlying_symbol (e.g. 'WTI')"""
    ASSET_CLASS = "FUTURES"


class AlphaVantageEuropeanOptionProvider(AlphaVantageEquityProvider):
    """Spot of the option underlying stock, symbol = underlying_symbol (e.g. 'AAPL')"""
    ASSET_CLASS = "EUROPEAN_OPTION"