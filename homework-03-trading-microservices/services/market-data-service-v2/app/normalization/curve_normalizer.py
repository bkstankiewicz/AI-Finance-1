"""Official rates (ECB, FRED, NBP) -> MarketDataCurvePoint (one normalized point per tenor / rate, no I/O)."""
from abc import ABC, abstractmethod

from normalization.market_data_models import MarketDataCurvePoint
from normalization.quote_normalizer import NormalizationError, sdmx_latest_value


class CurvePointNormalizer(ABC):
    """Maps a single raw provider payload to MarketDataCurvePoint"""
    PROVIDER = None
    CURRENCY = None

    @abstractmethod
    def normalize(self, payload, provider, symbol):
        """Raw payload of `provider.request(symbol)` -> MarketDataCurvePoint; raises NormalizationError"""


class ECBCurveNormalizer(CurvePointNormalizer):
    """ECB YC tenor ('10Y') -> EUR_YIELD; ECB EST ('ESTR') -> EUR_ESTR (1D)"""
    PROVIDER, CURRENCY = "ECB", "EUR"

    def normalize(self, payload, provider, symbol):
        as_of_date, value = sdmx_latest_value(payload)
        if provider.DATA_TYPE == "YIELD_CURVE":
                curve_name, tenor = provider.CURVE_NAME, symbol.upper()
        elif provider.DATA_TYPE == "SHORT_RATE":
            curve_name, tenor = f"{self.CURRENCY}_{symbol.upper()}", "1D"
        else:
            raise NormalizationError(f"{self.PROVIDER}: unsupported data type {provider.DATA_TYPE}")
        return MarketDataCurvePoint(
            provider=self.PROVIDER,
            curve_name=curve_name,
            currency=self.CURRENCY,
            tenor=tenor,
            rate=round(value / 100, 8),
            as_of_date=as_of_date,
            raw_payload=payload,
        )


class FREDCurveNormalizer(CurvePointNormalizer):
    """FRED DGS* series ('DGS10') -> USD_TREASURY ('10Y'); short rates ('SOFR') -> USD_SOFR ('1D')"""
    PROVIDER, CURRENCY = "FRED", "USD"

    def normalize(self, payload, provider, symbol):
        series = symbol.upper()
        if provider.DATA_TYPE == "YIELD_CURVE":
            tenor_by_series = {series_id: tenor for tenor, series_id in provider.SERIES.items()}
            tenor = tenor_by_series.get(series)
            if not tenor:
                raise NormalizationError(f"{self.PROVIDER}: unknown series {symbol!r}")
            curve_name = provider.CURVE_NAME
        elif provider.DATA_TYPE == "SHORT_RATE":
            if not provider.supports_symbol(series):
                raise NormalizationError(f"{self.PROVIDER}: unknown series {symbol!r}")
            curve_name, tenor = f"{self.CURRENCY}_{series}", "1D"
        else:
            raise NormalizationError(f"{self.PROVIDER}: unsupported data type {provider.DATA_TYPE}")
        observation = next(
            (row for row in payload.get("observations", []) if row.get("value") not in (None, ".")),
            None,
        )
        if not observation:
            raise NormalizationError(f"{self.PROVIDER}: no valid observation for {symbol}")
        return MarketDataCurvePoint(
            provider=self.PROVIDER,
            curve_name=curve_name,
            currency=self.CURRENCY,
            tenor=tenor,
            rate=round(float(observation["value"]) / 100, 8),
            as_of_date=observation["date"],
            raw_payload=payload,
        )


class NBPCurveNormalizer(CurvePointNormalizer):
    """NBP static XML reference rate ('REFERENCE_RATE') -> PLN_REFERENCE_RATE (1D)"""
    PROVIDER, CURRENCY = "NBP", "PLN"

    def normalize(self, payload, provider, symbol):
        if provider.DATA_TYPE != "SHORT_RATE":
            raise NormalizationError(f"{self.PROVIDER}: unsupported data type {provider.DATA_TYPE}")
        as_of_date = payload.get("effective_date")
        rate = payload.get("rate")
        if not as_of_date or rate is None:
            raise NormalizationError(f"{self.PROVIDER}: missing effective_date or rate for {symbol}")
        return MarketDataCurvePoint(
            provider=self.PROVIDER,
            curve_name=f"{self.CURRENCY}_{symbol.upper()}",
            currency=self.CURRENCY,
            tenor="1D",
            rate=round(float(rate), 8),
            as_of_date=as_of_date,
            raw_payload=payload,
        )
