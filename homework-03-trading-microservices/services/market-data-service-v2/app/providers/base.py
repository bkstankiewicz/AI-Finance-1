import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from functools import wraps

# System proxy intercepts only localhost; uncomment to bypass it for provider calls as well
# opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
# urllib.request.install_opener(opener)

# Provider error statuses (ProviderError.status)
PREMIUM = "PREMIUM"          # endpoint/symbol outside the free plan
RATE_LIMIT = "RATE_LIMIT"
NO_ACCESS = "NO_ACCESS"      # missing/invalid API key
NO_DATA = "NO_DATA"          # empty body, unknown symbol, all-zero quote
HTTP_ERROR = "HTTP_ERROR"
NETWORK = "NETWORK"          # DNS, connection refused, timeout
ERROR = "ERROR"              # provider in-body error or unexpected exception

_PREMIUM_HINTS = ("upgrad", "available starting with", "subscription required", "have access")


class ProviderError(Exception):
    def __init__(self, status, message, http_code=None):
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message
        self.http_code = http_code


def http_status(code, detail=""):
    """Map an HTTP (or in-body) error code + message to a ProviderError status"""
    if code == 401:
        return NO_ACCESS
    if code == 429:
        return RATE_LIMIT
    if code == 403 or any(hint in detail.lower() for hint in _PREMIUM_HINTS):
        return PREMIUM
    return HTTP_ERROR


def _utcnow():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.isoformat() if value else None


class ProviderHealth:
    """Thread-safe health state: written by the polling thread, read by the API"""

    def __init__(self):
        self._lock = threading.Lock()
        self.last_request_at = None
        self.last_success_at = None
        self.last_error_at = None
        self.last_error = None
        self.last_error_status = None
        self.request_count = 0
        self.error_count = 0

    def mark_request(self):
        with self._lock:
            self.last_request_at = _utcnow()
            self.request_count += 1

    def mark_success(self):
        with self._lock:
            self.last_success_at = _utcnow()

    def mark_error(self, error):
        with self._lock:
            self.last_error_at = _utcnow()
            self.last_error = error.message
            self.last_error_status = error.status
            self.error_count += 1

    @property
    def is_healthy(self):
        """True when the most recent request succeeded"""
        with self._lock:
            if self.last_success_at is None:
                return False
            return self.last_error_at is None or self.last_success_at > self.last_error_at

    def to_dict(self):
        healthy = self.is_healthy
        with self._lock:
            return {
                "healthy": healthy,
                "last_request_at": _iso(self.last_request_at),
                "last_success_at": _iso(self.last_success_at),
                "last_error_at": _iso(self.last_error_at),
                "last_error_status": self.last_error_status,
                "last_error": self.last_error,
                "request_count": self.request_count,
                "error_count": self.error_count,
            }


def track_health(func):
    """Record request/success/error on self.health; any failure is re-raised as ProviderError"""
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        self.health.mark_request()
        try:
            result = func(self, *args, **kwargs)
        except ProviderError as exc:
            self.health.mark_error(exc)
            raise
        except Exception as exc:
            error = ProviderError(ERROR, f"{type(exc).__name__}: {exc}")
            self.health.mark_error(error)
            raise error from exc
        self.health.mark_success()
        return result
    return wrapper


MIN_INTERVAL = 7.5  # slowest free plan (Twelve Data, 8 req/min) applied to every provider
_throttle_lock = threading.Lock()
_last_call_at = 0.0


def throttled(func):
    """Keep at least MIN_INTERVAL seconds between any two API calls, across all providers and threads"""
    @wraps(func)
    def wrapper(*args, **kwargs):
        global _last_call_at
        with _throttle_lock:
            wait = _last_call_at + MIN_INTERVAL - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            _last_call_at = time.perf_counter()
        return func(*args, **kwargs)
    return wrapper


class BaseProvider(ABC):
    """Common HTTP/JSON client; subclasses define an asset class or data type and an endpoint"""
    SOURCE = None
    ASSET_CLASS = None
    DATA_TYPE = None
    API_KEY = ""
    BASE_URL = ""
    TIMEOUT = 10.0
    REQUIRES_API_KEY = True

    def __init__(self, symbol=None, api_key=None, base_url=None, timeout=None):
        self._symbol = symbol
        self.api_key = self.API_KEY if api_key is None else api_key
        self.base_url = base_url or self.BASE_URL
        self.timeout = timeout or self.TIMEOUT
        self._health = ProviderHealth()

    @property
    def symbol(self):
        return self._symbol

    @classmethod
    def supports_symbol(cls, symbol):
        return True

    @property
    def health(self):
        return self._health

    @property
    def health_state(self):
        kind = {"data_type": self.DATA_TYPE} if self.DATA_TYPE else {"asset_class": self.ASSET_CLASS}
        return {"source": self.SOURCE, **kind, "symbol": self.symbol,
                **self._health.to_dict()}

    @track_health
    def request(self, symbol=None):
        """Fetch the raw quote payload for symbol (defaults to the configured one); raises ProviderError"""
        symbol = symbol or self._symbol
        if not symbol:
            raise ProviderError(ERROR, "symbol is not set")
        if self.REQUIRES_API_KEY and not self.api_key:
            raise ProviderError(NO_ACCESS, f"API key for {self.SOURCE} is not set")
        path, params = self._endpoint(symbol)
        return self._get(path, params)

    @abstractmethod
    def _endpoint(self, symbol):
        """Return (path, query params) for a quote of symbol"""

    def _url(self, path, params):
        return f"{self.base_url}{path}?{urllib.parse.urlencode(params)}"

    def _headers(self):
        return {"Accept": "application/json"}

    def _check_payload(self, payload):
        """Raise ProviderError for provider-specific in-body errors (often sent with HTTP 200)"""
        if not payload:
            raise ProviderError(NO_DATA, "empty response")

    @throttled
    def _get(self, path, params):
        request = urllib.request.Request(self._url(path, params), headers=self._headers())
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise ProviderError(http_status(exc.code, detail), f"HTTP {exc.code}: {detail[:200]}",
                                http_code=exc.code) from exc
        except OSError as exc:  # URLError, socket timeout, connection reset
            raise ProviderError(NETWORK, str(getattr(exc, "reason", exc))) from exc
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError(NO_DATA, "empty or non-JSON response body") from exc
        self._check_payload(payload)
        return payload
