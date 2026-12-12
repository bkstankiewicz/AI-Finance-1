from config import STREAM_URL_FHUB, FINNHUB_API_KEY, FINNHUB_TIMEOUT
from providers.base import BaseProvider, ProviderError, NO_DATA, PREMIUM, ERROR

# Free plan: 60 req/min, US only. Free: /quote for US stocks/ETFs and crypto (e.g. 'BINANCE:BTCUSDT').
# Premium: non-US stocks, all candles, indices, all forex, commodities, bonds.
# /quote fields: c (current), d (change), dp (% change), h, l, o (day high/low/open),
#   pc (previous close), t (Unix seconds); no bid/ask


class FinnhubProvider(BaseProvider):
    """Finnhub REST /quote; returns the raw payload"""
    SOURCE = "FINNHUB"
    API_KEY = FINNHUB_API_KEY
    BASE_URL = STREAM_URL_FHUB
    TIMEOUT = FINNHUB_TIMEOUT
    PATH = "/quote"

    def _endpoint(self, symbol):
        return self.PATH, {"symbol": symbol}

    def _headers(self):
        return {**super()._headers(), "X-Finnhub-Token": self.api_key}

    def _check_payload(self, payload):
        super()._check_payload(payload)
        if not isinstance(payload, dict):
            return
        if "error" in payload:
            message = payload["error"]
            lowered = message.lower()
            status = PREMIUM if "subscription required" in lowered or "have access" in lowered else ERROR
            raise ProviderError(status, message)
        # Unknown symbols come back as HTTP 200 with an all-zero quote
        if payload.get("s") == "no_data" or (payload.get("c") == 0 and not payload.get("t")):
            raise ProviderError(NO_DATA, "no quote for symbol")


class FinnhubEquityProvider(FinnhubProvider):
    """US stocks/ETFs, symbol e.g. 'AAPL', 'SPY'"""
    ASSET_CLASS = "EQUITY"


class FinnhubFuturesProvider(FinnhubProvider):
    """Spot of the futures underlying (US stock/ETF only), symbol = underlying_symbol"""
    ASSET_CLASS = "FUTURES"


class FinnhubEuropeanOptionProvider(FinnhubProvider):
    """Spot of the option underlying (US stock/ETF only), symbol = underlying_symbol"""
    ASSET_CLASS = "EUROPEAN_OPTION"
