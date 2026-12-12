from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class MarketDataTick:
    symbol: str                 # canonical symbol, e.g. 'AAPL', 'EUR/USD', 'XAU/USD'
    asset_class: str            # v1 names: 'EQUITY' | 'FOREX' | 'COMMODITY' | 'FIXED_INCOME' | ...
    source: str                 # provider SOURCE, e.g. 'FINNHUB', 'ALPHA_VANTAGE', 'TWELVE_DATA'
    timestamp: datetime         # provider quote time (UTC, tz-aware) -> event_time
    currency: Optional[str] = None
    event_id: Optional[int] = None
    bid: Optional[float] = None
    ask: Optional[float] = None
    mid: Optional[float] = None
    spot: Optional[float] = None
    last: Optional[float] = None
    extra: Dict[str, Any] = field(default_factory=dict, compare=False)
    provider_payload: Dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def snapshot_type(self) -> str:
        return f"{self.asset_class}_DATA_SNAPSHOT"

    def with_event_id(self, event_id: int) -> "MarketDataTick":
        return replace(self, event_id=event_id)

    def to_dict(self) -> Dict[str, Any]:
        """Tick in v1 shape; this dict is stored as MarketDataSpotPrices.raw_payload"""
        event_time = self.timestamp.isoformat()
        return {
            "event_id": self.event_id,
            "timestamp": event_time,
            "asset_class": self.asset_class,
            "symbol": self.symbol,
            "currency": self.currency,
            "source": self.source,
            "bid": self.bid,
            "ask": self.ask,
            "mid": self.mid,
            "spot": self.spot,
            "last": self.last,
            **self.extra,
            "snapshot_type": self.snapshot_type,
            "snapshot_time": event_time,
        }


@dataclass(frozen=True)
class MarketDataCurvePoint:
    provider: str               # 'FRED' | 'ECB' | 'NBP'
    curve_name: str             # e.g. 'USD_TREASURY', 'USD_SOFR', 'EUR_YIELD', 'EUR_ESTR', 'PLN_REFERENCE_RATE'
    currency: str               # 'USD' | 'EUR' | 'PLN'
    tenor: str                  # e.g. '10Y', '1Y', '1D'
    rate: float                 # decimal rate, e.g. 0.0415
    as_of_date: str             # observation date published by the provider, 'YYYY-MM-DD'
    event_id: Optional[int] = None
    received_at: Optional[datetime] = None  # UTC timestamp set by SseHub
    raw_payload: Dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    def with_event_id(self, event_id: int, received_at: datetime) -> "MarketDataCurvePoint":
        return replace(self, event_id=event_id, received_at=received_at)

    def to_dict(self) -> Dict[str, Any]:
        """CURVE_POINT event; this dict is stored as MarketDataCurves.raw_payload"""
        return {
            "event_type": "CURVE_POINT",
            "event_id": self.event_id,
            "provider": self.provider,
            "curve_name": self.curve_name,
            "currency": self.currency,
            "tenor": self.tenor,
            "rate": self.rate,
            "as_of_date": self.as_of_date,
            "received_at": self.received_at.isoformat() if self.received_at else None,
            "raw_payload": self.raw_payload,
        }