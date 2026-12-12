import json
import threading
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import structlog

from config import ACTIVE_TRADES_INTERVAL, ACTIVE_TRADES_URL, MAX_WATCHLIST_SIZE

MAX_SYMBOL_LENGTH = 32

# Trade/book asset class names differ from tick names (see market-data-service Input_AI.md §8)
TRADE_ASSET_CLASSES = {"FX": "FOREX", "BOND": "FIXED_INCOME"}

# Internal compose traffic must not go through the system proxy
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Watchlist:
    """Symbols watched in the UI; the browser owns the list (like the blotter watchlist) and PUTs it after start/reconnect"""
    KIND = "WATCHLIST"

    def __init__(self, scheduler, max_size=MAX_WATCHLIST_SIZE):
        self._scheduler = scheduler
        self._max_size = max_size
        self._lock = threading.Lock()
        self._items = []

    def items(self):
        with self._lock:
            return list(self._items)

    def replace(self, raw_items):
        """Validate every item (source is required), then swap the whole list; ValueError message is user-facing"""
        if not isinstance(raw_items, list):
            raise ValueError("watchlist must be a list")
        if len(raw_items) > self._max_size:
            raise ValueError(f"watchlist is limited to {self._max_size} symbols")
        items, seen = [], set()
        for raw in raw_items:
            if not isinstance(raw, dict):
                raise ValueError("watchlist items must be objects")
            asset_class = str(raw.get("asset_class") or "").strip().upper()
            symbol = str(raw.get("symbol") or "").strip().upper()
            source = str(raw.get("source") or "").strip().upper()
            if not asset_class or not symbol:
                raise ValueError("asset_class and symbol are required")
            if len(symbol) > MAX_SYMBOL_LENGTH:
                raise ValueError(f"symbol is longer than {MAX_SYMBOL_LENGTH} characters")
            if (source, asset_class, symbol) in seen:
                continue
            self._scheduler.validate(source, asset_class, symbol)
            seen.add((source, asset_class, symbol))
            items.append({"asset_class": asset_class, "symbol": symbol, "source": source})
        with self._lock:
            self._items = items
            self._scheduler.replace_subscribers(
                self.KIND, [(item["source"], item["asset_class"], item["symbol"], 1) for item in items])
        return items


class ActiveTradesFeed:
    """Per source: ACTIVE trades priced from it (blotter ?market_data_source=) count as TRADES subscribers"""
    KIND = "TRADES"

    def __init__(self, scheduler, url=ACTIVE_TRADES_URL, interval=ACTIVE_TRADES_INTERVAL):
        self._scheduler = scheduler
        self._url = url
        self._interval = interval
        self._lock = threading.Lock()
        self._entries = {}              # source -> [(source, asset_class, symbol, count)], kept on fetch errors
        self._unsupported = []
        self._last_refresh_at = None
        self._errors = {}
        self.log = structlog.get_logger().bind(feed=self.KIND)

    @property
    def status(self):
        with self._lock:
            return {
                "url": self._url,
                "unsupported": list(self._unsupported),
                "last_refresh_at": self._last_refresh_at,
                "errors": dict(self._errors),
            }

    def run(self, stop):
        while not stop.is_set():
            self.refresh()
            stop.wait(self._interval)

    def _source_url(self, source):
        parts = urlsplit(self._url)
        query = dict(parse_qsl(parts.query))
        query["market_data_source"] = source
        return urlunsplit(parts._replace(query=urlencode(query)))

    def refresh(self):
        errors, unsupported = {}, []
        for source, scheduler in self._scheduler.sources.items():
            try:
                with _opener.open(self._source_url(source), timeout=5) as response:
                    trades = json.loads(response.read().decode("utf-8")).get("trades", [])
            except Exception as exc:  # keep the last counts: a blotter outage must not stop quotes for PnL
                errors[source] = f"{type(exc).__name__}: {exc}"
                self.log.warning("active_trades_fetch_failed", source=source, error=str(exc))
                continue
            counts = Counter((TRADE_ASSET_CLASSES.get(trade["asset_class"], trade["asset_class"]), trade["symbol"])
                             for trade in trades if trade.get("asset_class") and trade.get("symbol"))
            entries = []
            for (asset_class, symbol), count in sorted(counts.items()):
                if scheduler.supports(asset_class, symbol):
                    entries.append((source, asset_class, symbol, count))
                else:
                    unsupported.append(f"{source}:{asset_class}:{symbol}")
            self._entries[source] = entries
        self._scheduler.replace_subscribers(
            self.KIND, [entry for entries in self._entries.values() for entry in entries])
        with self._lock:
            changed = unsupported != self._unsupported
            self._unsupported = unsupported
            self._errors = errors
            self._last_refresh_at = datetime.now(timezone.utc).isoformat()
        if changed and unsupported:
            self.log.warning("active_trades_unsupported", symbols=unsupported)
