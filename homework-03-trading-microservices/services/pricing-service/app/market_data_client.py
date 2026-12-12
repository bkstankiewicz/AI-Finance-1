import json
import urllib.request
import threading
import time
import structlog
from config import STREAM_URL, RECONNECTING_INTERVAL, TICK_SETTLE_TIME, DEFAULT_MARKET_DATA_SOURCE
from shared.trading_shared.audit import log_audit_error, AuditEventType

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
urllib.request.install_opener(opener)

class MarketDataClient:
    def __init__(self):
        self.log = structlog.get_logger()
        self.lock = threading.Lock()
        self.connection_status = "DISCONNECTED"
        self.cache = {}
        self.curves = {}
        self.curve_points = {}
        self.tick_received = threading.Event()

    def start(self):
        """Start streaming thread"""
        threading.Thread(target=self.connect_to_market_data_stream, daemon=True).start()

    def log_stream_disconnected(self):
        """STREAM_ERROR goes to AuditLogs (via the log file); entity_id/entity_type are always the same here"""
        log_audit_error(self.log, AuditEventType.STREAM_ERROR, "Market data stream disconnected",
                        entity_type="Stream", entity_id=STREAM_URL)

    def connect_to_market_data_stream(self):
        """Connect to the market data stream and read events"""
        while True:
            try:
                request = urllib.request.Request(STREAM_URL, headers={'Accept': 'text/event-stream'})
                with urllib.request.urlopen(request, timeout=None) as response:
                    with self.lock:
                        previous_status = self.connection_status
                        self.connection_status = "CONNECTED"
                    self.log.info("connection_status_to_market_data_stream", status=self.connection_status)
                    if previous_status != "CONNECTED":
                        self.log.info("market_data_stream_connected", entity_type="Stream", entity_id=STREAM_URL)
                    self.read_events(response)
            except Exception:
                self.log.warning("connection_error_to_market_data_stream")
            finally:
                with self.lock:
                    previous_status = self.connection_status
                    self.connection_status = "DISCONNECTED"
                if previous_status != "DISCONNECTED":
                    self.log_stream_disconnected()
            time.sleep(RECONNECTING_INTERVAL)

    def read_events(self, received_data):
        """Reading events from market data stream and updating cache"""
        for line in received_data:
            line = line.decode('utf-8').strip()
            if not line.startswith('data: '):
                continue
            try:
                data = json.loads(line[6:])
            except json.JSONDecodeError:
                self.log.warning("invalid_market_data_event", line=line[:200])
                continue
            event_type = data.get("event_type")
            if event_type == "CURVE":
                with self.lock:
                    self.curves[data["curve_name"]] = data
                continue
            if event_type == "CURVE_POINT":
                curve_name = data.get("curve_name")
                tenor = data.get("tenor")
                if curve_name and tenor:
                    with self.lock:
                        self.curve_points.setdefault(curve_name, {})[tenor] = data
                continue
            symbol = data.get("symbol")
            if not symbol:
                continue
            source = data.get("source") or DEFAULT_MARKET_DATA_SOURCE
            with self.lock:
                self.cache[(source, symbol)] = data
            self.tick_received.set()

    def wait_for_tick(self, timeout):
        """True once new ticks arrived since the previous call; waits TICK_SETTLE_TIME so one call covers the whole round"""
        if not self.tick_received.wait(timeout):
            return False
        time.sleep(TICK_SETTLE_TIME)
        self.tick_received.clear()
        return True

    def get_price(self, symbol, source):
        """Get latest tick of a symbol from one market data source"""
        with self.lock:
            return self.cache.get((source, symbol))

    def get_connection_status(self):
        with self.lock:
            return self.connection_status

    def get_curve(self, curve_name):
        """Get latest curve by name, e.g. USD_DISCOUNT"""
        with self.lock:
            return self.curves.get(curve_name)

    def get_curve_points(self, curve_name):
        """Get latest CURVE_POINT events for a curve_name as {tenor: event}, or None if absent"""
        with self.lock:
            points = self.curve_points.get(curve_name)
            return dict(points) if points else None
