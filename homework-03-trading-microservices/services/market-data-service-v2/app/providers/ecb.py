from abc import abstractmethod

from config import STREAM_URL_ECB, ECB_TIMEOUT
from providers.base import BaseProvider, ProviderError, ERROR, NO_DATA

# ECB Data Portal SDMX REST API, public, no key. Daily data (FX reference rates ~16:00 CET, yield curves next morning).
# GET /data/{flow}/{key}?format=jsondata&lastNObservations=N -> SDMX-JSON:
#   dataSets[0].series["0:0:..."].observations["<i>"] = [value, ...], dates in structure.dimensions.observation[0].values[i].id,
#   series key dimensions in structure.dimensions.series (e.g. DATA_TYPE_FM = 'SR_10Y').
# 'A+B' in a key dimension = several series in one request. Errors: HTTP 404 "No results found", 400 bad key.


class ECBProvider(BaseProvider):
    """ECB Data Portal (data-api.ecb.europa.eu); returns the raw SDMX-JSON payload"""
    SOURCE = "ECB"
    BASE_URL = STREAM_URL_ECB
    TIMEOUT = ECB_TIMEOUT
    REQUIRES_API_KEY = False
    LAST_OBSERVATIONS = 1

    def _endpoint(self, symbol):
        flow, key = self._series_key(symbol)
        return f"/data/{flow}/{key}", {"format": "jsondata", "lastNObservations": self.LAST_OBSERVATIONS}

    def _get(self, path, params):
        try:
            return super()._get(path, params)
        except ProviderError as exc:
            if exc.http_code == 404:  # unknown currency / no results found
                raise ProviderError(NO_DATA, exc.message, http_code=404) from exc
            raise

    @abstractmethod
    def _series_key(self, symbol):
        """Return (dataflow, series key) for symbol"""

    def _check_payload(self, payload):
        super()._check_payload(payload)
        data_sets = payload.get("dataSets") or [{}]
        if not data_sets[0].get("series"):
            raise ProviderError(NO_DATA, "no series in response")


class ECBForexProvider(ECBProvider):
    """Euro foreign exchange reference rate (EXR), symbol 'EUR/XXX' e.g. 'EUR/USD', 'EUR/PLN'"""
    ASSET_CLASS = "FOREX"

    @classmethod
    def supports_symbol(cls, symbol):
        base, sep, quote = symbol.upper().partition("/")
        return bool(sep) and base == "EUR" and len(quote) == 3 and quote != "EUR"

    def _series_key(self, symbol):
        if not self.supports_symbol(symbol):
            raise ProviderError(ERROR, f"ECB reference rates are only 'EUR/XXX', got {symbol}")
        return "EXR", f"D.{symbol[4:].upper()}.EUR.SP00.A"


class ECBYieldCurveProvider(ECBProvider):
    """Euro area government zero-coupon (spot) yield point, Svensson model (YC).
    Symbol = tenor e.g. '1Y', '10Y'."""
    DATA_TYPE = "YIELD_CURVE"
    CURVE_NAME = "EUR_YIELD"
    TENORS = ("3M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "20Y", "30Y")

    @classmethod
    def supports_symbol(cls, symbol):
        return symbol.upper() in cls.TENORS

    def _series_key(self, symbol):
        tenor = symbol.upper()
        if tenor not in self.TENORS:
            raise ProviderError(ERROR, f"unknown ECB tenor {symbol!r}, expected one of {self.TENORS}")
        return "YC", f"B.U2.EUR.4F.G_N_C.SV_C_YM.SR_{tenor}"


class ECBShortRateProvider(ECBProvider):
    """Euro short-term rate (€STR, EST): overnight unsecured rate in %, published T+1 at 08:00 CET"""
    DATA_TYPE = "SHORT_RATE"
    RATES = {
        "ESTR": "B.EU000A2X2A25.WT",  # volume-weighted trimmed mean rate
    }

    @classmethod
    def supports_symbol(cls, symbol):
        return symbol.upper() in cls.RATES

    def _series_key(self, symbol):
        key = self.RATES.get(symbol.upper())
        if not key:
            raise ProviderError(ERROR, f"unknown ECB rate {symbol}, expected one of {tuple(self.RATES)}")
        return "EST", key
