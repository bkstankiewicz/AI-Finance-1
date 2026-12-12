import itertools
import json
import queue
import threading
from collections import deque
from datetime import datetime, timezone

import structlog

from config import HISTORY_SIZE

HEARTBEAT_INTERVAL = 30


def _sse(event):
    return f"data: {json.dumps(event)}\n\n".encode("utf-8")


def _key(event):
    return event["source"], event["asset_class"], event["symbol"]


class SseHub:
    """Ticks and CURVE events -> SSE clients (v1 /stream format) + last tick and short in-memory history per
    (source, asset_class, symbol), last event per curve_name"""

    def __init__(self, last_event_id, history_size=HISTORY_SIZE):
        self._lock = threading.Lock()
        self._ids = itertools.count(last_event_id + 1)
        self._clients = []              # (queue, source filter or None)
        self._latest = {}
        self._curves = {}               # curve_name -> last CURVE event
        self._history = {}
        self._history_size = history_size
        self.log = structlog.get_logger()

    def restore(self, events):
        """Stored ticks (oldest first) after a restart: replayed to new clients, so PnL does not wait for the next poll"""
        with self._lock:
            for event in events:
                self._remember(event)

    def restore_curves(self, points):
        with self._lock:
            for point in points:
                self._curves[(point["curve_name"], point["tenor"])] = point

    def publish_curve(self, point):
        """Assign event_id + received_at to a MarketDataCurvePoint and fan it out; returns the CURVE_POINT dict"""
        with self._lock:
            event = point.with_event_id(next(self._ids), datetime.now(timezone.utc)).to_dict()
            self._curves[(event["curve_name"], event["tenor"])] = event
            clients = list(self._clients)
        for client, source in clients:
            if source is None or source == event["provider"]:
                client.put(event)
        return event

    def curves(self, source=None):
        with self._lock:
            return {f"{name}:{tenor}": point for (name, tenor), point in sorted(self._curves.items())
                    if source is None or point["provider"] == source}

    def publish(self, tick):
        """Assign event_id, fan out to SSE clients; returns the event (v1 tick dict)"""
        with self._lock:
            event = tick.with_event_id(next(self._ids)).to_dict()
            self._remember(event)
            clients = list(self._clients)
        for client, source in clients:
            if source is None or source == event["source"]:
                client.put(event)
        return event

    def _remember(self, event):
        key = _key(event)
        self._latest[key] = event
        self._history.setdefault(key, deque(maxlen=self._history_size)).append(
            {"event_id": event["event_id"], "timestamp": event["timestamp"], "received_at": event.get("received_at"),
             "spot": event["spot"]})

    def quotes(self, source=None, asset_class=None, symbol=None):
        """Last ticks matching all given filters"""
        with self._lock:
            events = list(self._latest.values())
        return [event for event in events
                if (source is None or event["source"] == source)
                and (asset_class is None or event["asset_class"] == asset_class)
                and (symbol is None or event["symbol"] == symbol)]

    def history(self, limit):
        with self._lock:
            return {":".join(key): list(points)[-limit:] for key, points in self._history.items()}

    def stream_events(self, source=None):
        """SSE generator: replay of the last ticks, then live ticks (optionally one source); unsubscribes on disconnect"""
        entry = (queue.SimpleQueue(), source)
        client = entry[0]
        with self._lock:
            self._clients.append(entry)
            replay = [event for event in (*self._curves.values(), *self._latest.values())
                      if source is None or (event.get("source") or event.get("provider")) == source]
            active = len(self._clients)
        self.log.info("client_subscribed", active_clients=active, source=source)
        try:
            for event in replay:
                yield _sse(event)
            while True:
                try:
                    yield _sse(client.get(timeout=HEARTBEAT_INTERVAL))
                except queue.Empty:
                    # A data event (not an SSE comment): real ticks may be hours apart, clients detect staleness from this
                    yield _sse({"event_type": "HEARTBEAT", "timestamp": datetime.now(timezone.utc).isoformat()})
        finally:
            with self._lock:
                self._clients.remove(entry)
                active = len(self._clients)
            self.log.info("client_disconnected", active_clients=active)
