import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from config import STREAM_URL_NBP, NBP_TIMEOUT
from providers.base import BaseProvider, ProviderError, ERROR, NETWORK, NO_DATA, http_status, throttled

# Public API, no key. Official PLN fixings published once per business day (table A ~11:45-12:15 CET,
# table C with bid/ask ~7:45-8:15). No interest rates/curves in the API (reference rate is a static XML).
# /exchangerates/rates/{table}/{code}/last/1/ -> {table, currency, code, rates: [{no, effectiveDate, mid | bid, ask}]}
# /exchangerates/tables/{table}/      -> [{table, no, effectiveDate, rates: [{currency, code, mid}]}]
# Errors: plain-text HTTP 404 "Brak danych" (no fixing for the date) / 400 (bad request).


class NBPProvider(BaseProvider):
    """NBP Web API (api.nbp.pl); returns the raw JSON payload"""
    SOURCE = "NBP"
    BASE_URL = STREAM_URL_NBP
    TIMEOUT = NBP_TIMEOUT
    REQUIRES_API_KEY = False

    def _get(self, path, params):
        try:
            return super()._get(path, params)
        except ProviderError as exc:
            if exc.http_code == 404:  # unknown currency / no fixing
                raise ProviderError(NO_DATA, exc.message, http_code=404) from exc
            raise


class NBPForexProvider(NBPProvider):
    """Official fixing of one PLN pair, symbol e.g. 'USD/PLN', 'EUR/PLN'; table A = mid, table C = bid/ask"""
    ASSET_CLASS = "FOREX"
    TABLE = "A"

    @classmethod
    def supports_symbol(cls, symbol):
        base, sep, quote = symbol.upper().partition("/")
        return bool(sep) and quote == "PLN" and len(base) == 3 and base != "PLN"

    def _endpoint(self, symbol):
        if not self.supports_symbol(symbol):
            raise ProviderError(ERROR, f"NBP quotes only 'XXX/PLN' pairs, got {symbol!r}")
        return f"/exchangerates/rates/{self.TABLE}/{symbol[:3].lower()}/last/1/", {}

    def _check_payload(self, payload):
        super()._check_payload(payload)
        if not payload.get("rates"):
            raise ProviderError(NO_DATA, "no fixing in response")


class NBPForexBidAskProvider(NBPForexProvider):
    """Table C: NBP buy/sell rates (bid/ask) for major currencies"""
    TABLE = "C"


class NBPForexTableProvider(NBPProvider):
    """Whole fixing table in one request (all PLN pairs, one effectiveDate), symbol = table 'A' / 'B' / 'C'"""
    DATA_TYPE = "FOREX_TABLE"
    TABLES = ("A", "B", "C")

    @classmethod
    def supports_symbol(cls, symbol):
        return symbol.upper() in cls.TABLES

    def _endpoint(self, symbol):
        if not self.supports_symbol(symbol):
            raise ProviderError(ERROR, f"unknown NBP table {symbol!r}, expected one of {self.TABLES}")
        return f"/exchangerates/tables/{symbol.upper()}/", {}

    def _check_payload(self, payload):
        super()._check_payload(payload)
        if not isinstance(payload, list) or not payload[0].get("rates"):
            raise ProviderError(NO_DATA, "empty fixing table")


class NBPReferenceRateProvider(NBPProvider):
    """Current NBP reference rate (PLN) from the static XML, not part of api.nbp.pl.
    request('REFERENCE_RATE') -> {rate (decimal, 3,75% -> 0.0375), effective_date, publication_date}"""
    DATA_TYPE = "SHORT_RATE"
    BASE_URL = "https://static.nbp.pl"

    @classmethod
    def supports_symbol(cls, symbol):
        return symbol.upper() == "REFERENCE_RATE"

    def _endpoint(self, symbol):
        if not self.supports_symbol(symbol):
            raise ProviderError(ERROR, f"unknown NBP rate {symbol!r}, expected 'REFERENCE_RATE'")
        return "/dane/stopy/stopy_procentowe.xml", {}

    def _headers(self):
        return {"Accept": "text/xml"}  # server answers 406 to application/xml

    @throttled
    def _get(self, path, params):
        request = urllib.request.Request(self._url(path, params), headers=self._headers())
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            raise ProviderError(http_status(exc.code), f"HTTP {exc.code}", http_code=exc.code) from exc
        except OSError as exc:  # URLError, socket timeout, connection reset
            raise ProviderError(NETWORK, str(getattr(exc, "reason", exc))) from exc
        return self._parse(body)

    @staticmethod
    def _parse(body):
        try:
            root = ET.fromstring(body)
            rate = root.find("./tabela[@id='stoproc']/pozycja[@id='ref']")
            return {
                "rate": float(rate.get("oprocentowanie").replace(",", ".")) / 100,
                "effective_date": rate.get("obowiazuje_od"),
                "publication_date": root.get("data_publikacji"),
            }
        except (ET.ParseError, AttributeError, ValueError) as exc:
            raise ProviderError(NO_DATA, "no reference rate in NBP rates XML") from exc