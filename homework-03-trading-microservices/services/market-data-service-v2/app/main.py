import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

import threading

import structlog
from bottle import Bottle

from shared.trading_shared.audit import AuditEventType, log_audit_error
from shared.trading_shared.bottle_server import run_server
from shared.trading_shared.logging_config import configure_logging

from api.routes_curves import register_curve_routes
from api.routes_health import register_health_routes
from api.routes_market_data import register_market_data_routes
from api.routes_streams import register_stream_routes
from config import DB_PUSH_INTERVAL, HISTORY_SIZE, HOST, PORT, SERVICE_NAME
from persistence.repositories import MarketDataRepository
from scheduling.polling_scheduler import CurvePollingScheduler, PollingScheduler
from scheduling.subscriptions import ActiveTradesFeed, Watchlist
from streaming.sse_hub import SseHub

log = structlog.get_logger()

# Docker kills the container 10 s after SIGTERM
JOIN_TIMEOUT = 3


def push(repository):
    try:
        repository.push()
    except Exception:
        log_audit_error(log, AuditEventType.DB_PUSH_ERROR, "Error pushing market data to DB", exc_info=True)


def push_data_to_db(repository, stop):
    while not stop.wait(DB_PUSH_INTERVAL):
        push(repository)
    push(repository)  # final flush on shutdown


if __name__ == '__main__':
    configure_logging(SERVICE_NAME)
    stop = threading.Event()

    repository = MarketDataRepository()
    hub = SseHub(repository.last_event_id())
    scheduler = PollingScheduler(on_tick=lambda tick: repository.add(hub.publish(tick)))
    hub.restore(repository.recent_ticks(list(scheduler.sources), HISTORY_SIZE))
    curve_scheduler = CurvePollingScheduler(on_curve=lambda curve: repository.add_curve(hub.publish_curve(curve)))
    restored_curves = repository.latest_curves(list(curve_scheduler.sources))
    hub.restore_curves(restored_curves)
    curve_scheduler.seed(restored_curves)
    watchlist = Watchlist(scheduler)
    trades_feed = ActiveTradesFeed(scheduler)

    app = Bottle()
    register_health_routes(app, hub, scheduler, trades_feed)
    register_stream_routes(app, hub, scheduler)
    register_market_data_routes(app, hub, scheduler, watchlist)
    register_curve_routes(app, hub, curve_scheduler)

    threads = [
        *scheduler.threads(stop),
        *curve_scheduler.threads(stop),
        threading.Thread(target=trades_feed.run, args=(stop,), name="active-trades", daemon=True),
        threading.Thread(target=push_data_to_db, args=(repository, stop), name="db-push", daemon=True),
    ]
    for thread in threads:
        thread.start()

    log.info("service_started", host=HOST, port=PORT)
    try:
        run_server(app, host=HOST, port=PORT)
    finally:
        log.info("service_stopping")
        stop.set()
        for thread in threads:
            thread.join(timeout=JOIN_TIMEOUT)
        log.info("service_stopped")
