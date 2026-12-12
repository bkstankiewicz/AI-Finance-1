from config import STREAM_URL_TD, TWELVE_DATA_API_KEY, TWELVE_DATA_TIMEOUT
from providers.base import BaseProvider, ProviderError, http_status

# Free (Basic) plan: 8 credits/min, 800/day, 1 credit per symbol.
# Free: US stocks/ETF, FX pairs, crypto, XAU/USD. Premium: non-US stocks, indices, WTI/USD.
# /quote fields: symbol, name, exchange, currency (equity only), datetime, timestamp (bar start),
#   last_quote_at, open, high, low, close, volume, previous_close, change, percent_change,
#   is_market_open (no bid/ask)


class TwelveDataProvider(BaseProvider):
    """Twelve Data REST /quote; returns the raw payload"""
    SOURCE = "TWELVE_DATA"
    API_KEY = TWELVE_DATA_API_KEY
    BASE_URL = STREAM_URL_TD
    TIMEOUT = TWELVE_DATA_TIMEOUT
    PATH = "/quote"

    def _endpoint(self, symbol):
        return self.PATH, {"symbol": symbol}

    def _headers(self):
        return {**super()._headers(), "Authorization": f"apikey {self.api_key}"}

    def _check_payload(self, payload):
        super()._check_payload(payload)
        if isinstance(payload, dict) and payload.get("status") == "error":
            message = payload.get("message", "")
            raise ProviderError(http_status(payload.get("code"), message), message, http_code=payload.get("code"))


class TwelveDataEquityProvider(TwelveDataProvider):
    """US stocks/ETFs, symbol e.g. 'AAPL', 'SPY'"""
    ASSET_CLASS = "EQUITY"


class TwelveDataForexProvider(TwelveDataProvider):
    """FX pairs, symbol e.g. 'EUR/USD', 'EUR/PLN'"""
    ASSET_CLASS = "FOREX"


class TwelveDataCommodityProvider(TwelveDataProvider):
    """Spot commodities, symbol e.g. 'XAU/USD' (WTI/USD is premium)"""
    ASSET_CLASS = "COMMODITY"


class TwelveDataFuturesProvider(TwelveDataProvider):
    """Spot of the futures underlying, symbol = underlying_symbol (e.g. 'XAU/USD', 'SPY')"""
    ASSET_CLASS = "FUTURES"


class TwelveDataEuropeanOptionProvider(TwelveDataProvider):
    """Spot of the option underlying, symbol = underlying_symbol (e.g. 'AAPL')"""
    ASSET_CLASS = "EUROPEAN_OPTION"
