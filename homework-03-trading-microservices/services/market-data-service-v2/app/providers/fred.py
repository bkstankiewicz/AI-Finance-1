from config import STREAM_URL_FRED, FRED_API_KEY, FRED_TIMEOUT
from providers.base import BaseProvider, ProviderError, ERROR, NO_DATA, http_status

# Free API key (fred.stlouisfed.org), 120 req/min. One series per request, daily data (Treasury yields D+1).
# GET /series/observations?series_id=DGS10&api_key=..&file_type=json&sort_order=desc&limit=N
#   -> {count, observations: [{date, value, realtime_start, realtime_end}]}; value '.' = no observation (holiday).
# Errors: HTTP 400 {"error_code", "error_message"} (bad series / api_key).


class FREDProvider(BaseProvider):
    """FRED (St. Louis Fed) series observations; returns the raw payload, newest first"""
    SOURCE = "FRED"
    API_KEY = FRED_API_KEY
    BASE_URL = STREAM_URL_FRED
    TIMEOUT = FRED_TIMEOUT
    PATH = "/series/observations"
    LIMIT = 5
    SERIES = {}

    @classmethod
    def supports_symbol(cls, symbol):
        return symbol.upper() in cls.SERIES.values()

    def _endpoint(self, symbol):
        if not self.supports_symbol(symbol):
            raise ProviderError(ERROR, f"unsupported FRED series {symbol!r}, expected one of {tuple(self.SERIES.values())}")
        return self.PATH, {"series_id": symbol.upper(), "file_type": "json",
                           "sort_order": "desc", "limit": self.LIMIT}

    def _url(self, path, params):
        return super()._url(path, {**params, "api_key": self.api_key})

    def _check_payload(self, payload):
        super()._check_payload(payload)
        if "error_message" in payload:
            message = payload["error_message"]
            raise ProviderError(http_status(payload.get("error_code"), message), message,
                                http_code=payload.get("error_code"))
        if not any(row.get("value") not in (None, ".") for row in payload.get("observations", [])):
            raise ProviderError(NO_DATA, "no observations")


class FREDTreasuryYieldProvider(FREDProvider):
    """US Treasury constant-maturity (par) yields in %, symbol = series id e.g. 'DGS10'; SERIES = tenor -> series"""
    DATA_TYPE = "YIELD_CURVE"
    CURVE_NAME = "USD_TREASURY"
    SERIES = {
        "1M": "DGS1MO", "3M": "DGS3MO", "6M": "DGS6MO", "1Y": "DGS1", "2Y": "DGS2", "3Y": "DGS3",
        "5Y": "DGS5", "7Y": "DGS7", "10Y": "DGS10", "20Y": "DGS20", "30Y": "DGS30",
    }


class FREDShortRateProvider(FREDProvider):
    """US overnight short-term reference rates in % (SOFR, EFFR), published T+1 by NY Fed"""
    DATA_TYPE = "SHORT_RATE"
    SERIES = {
        "SOFR": "SOFR",
        "EFFR": "EFFR",
    }
