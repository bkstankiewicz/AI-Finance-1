import os
from pathlib import Path


def load_dotenv(path):
    """Local dev only: Docker has no .env in the image, real env vars always take precedence"""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip())


load_dotenv(Path(__file__).resolve().parents[3] / ".env")

SERVICE_NAME = "market-data-service"  # replaces v1: same logs dir, monitoring and consumers
HOST = os.getenv("MARKET_DATA_HOST", "0.0.0.0")
PORT = int(os.getenv("MARKET_DATA_PORT", "8001"))

# Active trades subscribe their symbols (blotter-service)
ACTIVE_TRADES_URL = os.getenv("ACTIVE_TRADES_URL", "http://localhost:8006/trades?status=ACTIVE&limit=1000")
ACTIVE_TRADES_INTERVAL = float(os.getenv("ACTIVE_TRADES_INTERVAL", "30"))

MAX_WATCHLIST_SIZE = int(os.getenv("MAX_WATCHLIST_SIZE", "50"))
HISTORY_SIZE = int(os.getenv("HISTORY_SIZE", "500"))  # in-memory ticks per symbol for /history

DB_PUSH_INTERVAL = float(os.getenv("DB_PUSH_INTERVAL", "10"))
TICK_BUFFER_SIZE = int(os.getenv("TICK_BUFFER_SIZE", "1000"))

STREAM_URL_AV = os.getenv("ALPHA_VANTAGE_URL", "https://www.alphavantage.co/query")
ALPHA_VANTAGE_API_KEY = os.getenv("ALPHA_VANTAGE_API_KEY", "")
ALPHA_VANTAGE_TIMEOUT = float(os.getenv("ALPHA_VANTAGE_TIMEOUT", "10.0"))

STREAM_URL_FHUB = os.getenv("FINNHUB_URL", "https://finnhub.io/api/v1")
FINNHUB_API_KEY = os.getenv("FINNHUB_API_KEY", "")
FINNHUB_TIMEOUT = float(os.getenv("FINNHUB_TIMEOUT", "10.0"))

STREAM_URL_TD = os.getenv("TWELVE_DATA_URL", "https://api.twelvedata.com")
TWELVE_DATA_API_KEY = os.getenv("TWELVE_DATA_API_KEY", "")
TWELVE_DATA_TIMEOUT = float(os.getenv("TWELVE_DATA_TIMEOUT", "10.0"))

# Official reference data for curves (daily/static, not trade prices); NBP and ECB need no API key
STREAM_URL_NBP = os.getenv("NBP_URL", "https://api.nbp.pl/api")
NBP_TIMEOUT = float(os.getenv("NBP_TIMEOUT", "10.0"))

STREAM_URL_ECB = os.getenv("ECB_URL", "https://data-api.ecb.europa.eu/service")
ECB_TIMEOUT = float(os.getenv("ECB_TIMEOUT", "15.0"))

STREAM_URL_FRED = os.getenv("FRED_URL", "https://api.stlouisfed.org/fred")
FRED_API_KEY = os.getenv("FRED_API_KEY", "")
FRED_TIMEOUT = float(os.getenv("FRED_TIMEOUT", "10.0"))

CURVE_POLL_TIME = os.getenv("CURVE_POLL_TIME", "08:00")
CURVE_POLL_TIMEZONE = os.getenv("CURVE_POLL_TIMEZONE", "Europe/Warsaw")

# Free plan API limits; 0 = no limit in that window
ALPHA_VANTAGE_REQUESTS_PER_MINUTE = int(os.getenv("ALPHA_VANTAGE_REQUESTS_PER_MINUTE", "5"))
ALPHA_VANTAGE_REQUESTS_PER_DAY = int(os.getenv("ALPHA_VANTAGE_REQUESTS_PER_DAY", "25"))
FINNHUB_REQUESTS_PER_MINUTE = int(os.getenv("FINNHUB_REQUESTS_PER_MINUTE", "60"))
FINNHUB_REQUESTS_PER_DAY = int(os.getenv("FINNHUB_REQUESTS_PER_DAY", "0"))
TWELVE_DATA_REQUESTS_PER_MINUTE = int(os.getenv("TWELVE_DATA_REQUESTS_PER_MINUTE", "8"))
TWELVE_DATA_REQUESTS_PER_DAY = int(os.getenv("TWELVE_DATA_REQUESTS_PER_DAY", "800"))
# NBP and ECB have no published limits; reference rates change once per business day
NBP_REQUESTS_PER_MINUTE = int(os.getenv("NBP_REQUESTS_PER_MINUTE", "10"))
NBP_REQUESTS_PER_DAY = int(os.getenv("NBP_REQUESTS_PER_DAY", "0"))
ECB_REQUESTS_PER_MINUTE = int(os.getenv("ECB_REQUESTS_PER_MINUTE", "10"))
ECB_REQUESTS_PER_DAY = int(os.getenv("ECB_REQUESTS_PER_DAY", "0"))

# Polling scheduler (seconds)
POLL_MIN_INTERVAL = float(os.getenv("POLL_MIN_INTERVAL", "10"))            # fastest round, like v1 TICK_INTERVAL
POLL_BUDGET_RESERVE = float(os.getenv("POLL_BUDGET_RESERVE", "0.1"))       # daily share kept for new symbols
POLL_RATE_LIMIT_BACKOFF = float(os.getenv("POLL_RATE_LIMIT_BACKOFF", "60"))
# Quote unchanged this long = market closed; then the symbol is checked only every MARKET_CLOSED_INTERVAL
MARKET_CLOSED_AFTER = float(os.getenv("MARKET_CLOSED_AFTER", "900"))
MARKET_CLOSED_INTERVAL = float(os.getenv("MARKET_CLOSED_INTERVAL", "1800"))