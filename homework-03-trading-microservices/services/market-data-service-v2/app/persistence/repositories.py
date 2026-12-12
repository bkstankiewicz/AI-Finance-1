import threading
from collections import deque

import structlog
from sqlalchemy import func, select

from shared.trading_shared.db import SessionFactory
from shared.trading_shared.models import MarketDataCurves, MarketDataSnapshots, MarketDataSpotPrices

from config import TICK_BUFFER_SIZE


class MarketDataRepository:
    """Ticks in MarketDataSpotPrices + MarketDataSnapshots (same rows as v1) and curves in MarketDataCurves,
    buffered and written by the db-push thread"""

    def __init__(self, buffer_size=TICK_BUFFER_SIZE):
        self.log = structlog.get_logger()
        self._lock = threading.Lock()
        self._buffer = deque(maxlen=buffer_size)  # DB outage: the oldest ticks are dropped instead of growing memory
        self._curve_buffer = deque(maxlen=buffer_size)

    def last_event_id(self):
        """max(event_id) over v1 and v2 rows, so ids keep increasing across restarts and service versions"""
        with SessionFactory() as session:
            last = max(
                session.scalar(select(func.max(MarketDataSpotPrices.event_id))) or 0,
                session.scalar(select(func.max(MarketDataCurves.event_id))) or 0,
            )
        self.log.info("last_event_id_loaded", event_id=last)
        return last

    def recent_ticks(self, sources, limit):
        """Last `limit` stored ticks (raw_payload) per (source, asset_class, symbol) of the given sources, oldest first"""
        ranked = (
            select(
                MarketDataSpotPrices.raw_payload,
                MarketDataSpotPrices.event_id,
                func.row_number().over(
                    partition_by=(MarketDataSpotPrices.source, MarketDataSpotPrices.asset_class, MarketDataSpotPrices.symbol),
                    order_by=MarketDataSpotPrices.event_id.desc(),
                ).label("rn"),
            )
            .where(MarketDataSpotPrices.source.in_(sources), MarketDataSpotPrices.event_id.isnot(None))
            .subquery()
        )
        with SessionFactory() as session:
            rows = session.execute(
                select(ranked.c.raw_payload).where(ranked.c.rn <= limit).order_by(ranked.c.event_id)
            ).scalars().all()
        self.log.info("recent_ticks_loaded", count=len(rows))
        return rows

    def latest_curves(self, sources):
        """Last stored curve point (raw_payload) per (curve_name, tenor) published by the given sources"""
        ranked = (
            select(
                MarketDataCurves.raw_payload,
                func.row_number().over(
                    partition_by=(MarketDataCurves.curve_name, MarketDataCurves.raw_payload["tenor"].astext),
                    order_by=MarketDataCurves.event_id.desc(),
                ).label("rn"),
            )
            .where(MarketDataCurves.curve_type == "CURVE_POINT",
                   MarketDataCurves.raw_payload["provider"].astext.in_(sources),
                   MarketDataCurves.event_id.isnot(None))
            .subquery()
        )
        with SessionFactory() as session:
            rows = session.execute(select(ranked.c.raw_payload).where(ranked.c.rn == 1)).scalars().all()
        self.log.info("latest_curves_loaded", count=len(rows))
        return rows

    def add(self, event):
        with self._lock:
            self._buffer.append(event)

    def add_curve(self, curve):
        with self._lock:
            self._curve_buffer.append(curve)

    def push(self):
        """Write buffered ticks and curves in one transaction; on failure they go back to the buffers"""
        with self._lock:
            events, curves = list(self._buffer), list(self._curve_buffer)
            self._buffer.clear()
            self._curve_buffer.clear()
        if not events and not curves:
            return
        try:
            with SessionFactory() as session:
                for point in curves:
                    session.add(MarketDataCurves(
                        event_id=point["event_id"],
                        curve_name=point["curve_name"],
                        curve_type=point["event_type"],
                        currency=point["currency"],
                        tenors=[point["tenor"]],
                        rates=[point["rate"]],
                        event_time=point["received_at"],
                        raw_payload=point,
                    ))
                for event in events:
                    session.add(MarketDataSpotPrices(
                        event_id=event["event_id"],
                        symbol=event["symbol"],
                        asset_class=event["asset_class"],
                        bid=event.get("bid"),
                        ask=event.get("ask"),
                        mid=event.get("mid"),
                        last=event.get("last"),
                        spot=event.get("spot"),
                        currency=event.get("currency"),
                        source=event["source"],
                        event_time=event["timestamp"],
                        raw_payload=event,
                    ))
                    session.add(MarketDataSnapshots(
                        event_id=event["event_id"],
                        snapshot_type=event["snapshot_type"],
                        snapshot_time=event["snapshot_time"],
                        payload=event,
                    ))
                session.commit()
        except Exception:
            with self._lock:
                self._buffer = deque([*events, *self._buffer], maxlen=self._buffer.maxlen)
                self._curve_buffer = deque([*curves, *self._curve_buffer], maxlen=self._curve_buffer.maxlen)
            raise
