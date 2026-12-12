from bottle import response

from config import SERVICE_NAME


def register_health_routes(app, hub, scheduler, trades_feed):
    def health():
        latest = max(hub.quotes(), key=lambda tick: tick["event_id"], default=None)
        return {
            "service": SERVICE_NAME,
            "status": "UP",
            "last_event_id": latest["event_id"] if latest else None,
            "last_event_time": latest["timestamp"] if latest else None,
        }

    def providers():
        result = []
        for source_scheduler in scheduler.sources.values():
            health_by_class = source_scheduler.health()
            result.append({**source_scheduler.status,
                           "healthy": any(item["healthy"] for item in health_by_class.values())})
        return {"providers": result, "trades_feed": trades_feed.status}

    def provider_health(provider):
        source_scheduler = scheduler.sources.get(provider.upper())
        if source_scheduler is None:
            response.status = 404
            return {"error": f"unknown provider {provider!r}, expected one of {sorted(scheduler.sources)}"}
        health_by_class = source_scheduler.health()
        return {
            "provider": source_scheduler.SOURCE,
            "enabled": source_scheduler.enabled,
            "healthy": any(item["healthy"] for item in health_by_class.values()),
            "asset_classes": health_by_class,
            "scheduler": source_scheduler.status,
        }

    app.route("/health", method="GET", callback=health)
    app.route("/providers", method="GET", callback=providers)
    app.route("/providers/<provider>/health", method="GET", callback=provider_health)
