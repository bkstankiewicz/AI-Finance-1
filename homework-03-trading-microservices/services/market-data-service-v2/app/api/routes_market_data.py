from bottle import request, response

from config import HISTORY_SIZE
from normalization.quote_normalizer import NormalizationError
from providers.base import NO_DATA, PREMIUM, RATE_LIMIT, ProviderError

# Provider outcome of a watchlist check -> HTTP status (424: the provider failed, not this service)
_CHECK_STATUS = {NO_DATA: 404, PREMIUM: 403, RATE_LIMIT: 429}


def _check_message(exc, source, symbol):
    if exc.status == NO_DATA:
        return f"{symbol} not found at {source}"
    if exc.status == PREMIUM:
        return f"{symbol} is not available on the {source} free plan"
    if exc.status == RATE_LIMIT:
        return f"{source} rate limit reached - try again later"
    return f"{source} request failed: {exc.message}"


def _error(status, message):
    response.status = status
    return {"error": message}


def register_market_data_routes(app, hub, scheduler, watchlist):
    def _unknown_provider(provider):
        return _error(404, f"unknown provider {provider!r}, expected one of {sorted(scheduler.sources)}")

    def snapshot():
        return {"quotes": hub.quotes()}

    def quotes():
        symbol = (request.query.get("symbol") or "").strip().upper()  # type: ignore[attr-defined]
        asset_class = (request.query.get("asset_class") or "").strip().upper()  # type: ignore[attr-defined]
        if not symbol or not asset_class:
            return _error(400, "symbol and asset_class query parameters are required")
        found = hub.quotes(asset_class=asset_class, symbol=symbol)
        if not found:
            return _error(404, f"no quote for {asset_class}:{symbol} (add it to the watchlist with a source)")
        return {"quotes": found}

    def provider_quote(provider, symbol):
        source = provider.upper()
        if source not in scheduler.sources:
            return _unknown_provider(provider)
        asset_class = (request.query.get("asset_class") or "").strip().upper() or None  # type: ignore[attr-defined]
        found = hub.quotes(source=source, asset_class=asset_class, symbol=symbol.upper())
        if not found:
            return _error(404, f"no {source} quote for {symbol}")
        if len(found) > 1:
            classes = sorted(quote["asset_class"] for quote in found)
            return _error(400, f"{symbol} is quoted for several asset classes {classes}, add ?asset_class=")
        return found[0]

    def history():
        try:
            limit = int(request.query.get("limit", HISTORY_SIZE))  # type: ignore[attr-defined]
        except ValueError:
            return _error(400, "limit must be an integer")
        return hub.history(max(1, min(limit, HISTORY_SIZE)))

    def refresh():
        provider = (request.query.get("provider") or "").strip().upper()  # type: ignore[attr-defined]
        if provider and provider not in scheduler.sources:
            return _unknown_provider(provider)
        targets = [scheduler.sources[provider]] if provider else list(scheduler.sources.values())
        disabled = [target.SOURCE for target in targets if not target.enabled]
        if provider and disabled:
            return _error(400, f"{provider} is disabled (API key is not set)")
        for target in targets:
            if target.enabled:
                target.refresh()
        response.status = 202
        return {"refreshing": [target.SOURCE for target in targets if target.enabled], "disabled": disabled}

    def get_watchlist():
        return {"watchlist": watchlist.items()}

    def put_watchlist():
        body = request.json  # type: ignore[attr-defined]
        if not isinstance(body, dict):
            return _error(400, "expected JSON body {\"watchlist\": [{asset_class, symbol, source}]}")
        try:
            return {"watchlist": watchlist.replace(body.get("watchlist"))}
        except ValueError as exc:
            return _error(400, str(exc))

    def check_watchlist_item():
        body = request.json  # type: ignore[attr-defined]
        if not isinstance(body, dict):
            return _error(400, "expected JSON body {asset_class, symbol, source}")
        asset_class = str(body.get("asset_class") or "").strip().upper()
        symbol = str(body.get("symbol") or "").strip().upper()
        source = str(body.get("source") or "").strip().upper()
        if not asset_class or not symbol:
            return _error(400, "asset_class and symbol are required")
        try:
            tick = scheduler.probe(source, asset_class, symbol)
        except NormalizationError:
            return _error(404, f"{source} returned no price for {symbol}")
        except ValueError as exc:
            return _error(400, str(exc))
        except ProviderError as exc:
            return _error(_CHECK_STATUS.get(exc.status, 424), _check_message(exc, source, symbol))
        return {"asset_class": asset_class, "symbol": symbol, "source": source,
                "spot": tick.spot, "timestamp": tick.timestamp.isoformat()}

    def refresh_watchlist():
        """Request every watched instrument (optionally of one asset class) now; UPDATED = newer provider quote"""
        asset_class = (request.query.get("asset_class") or "").strip().upper()  # type: ignore[attr-defined]
        results = []
        for item in watchlist.items():
            if asset_class and item["asset_class"] != asset_class:
                continue
            source, symbol = item["source"], item["symbol"]
            last = hub.quotes(source=source, asset_class=item["asset_class"], symbol=symbol)
            last_timestamp = last[0]["timestamp"] if last else None
            try:
                tick = scheduler.probe(source, item["asset_class"], symbol, last_timestamp)
            except NormalizationError:
                results.append({**item, "status": "ERROR", "error": f"{source} returned no price for {symbol}"})
                continue
            except ValueError as exc:
                results.append({**item, "status": "ERROR", "error": str(exc)})
                continue
            except ProviderError as exc:
                results.append({**item, "status": "ERROR", "error": _check_message(exc, source, symbol)})
                continue
            timestamp = tick.timestamp.isoformat()
            results.append({**item, "status": "UNCHANGED" if timestamp == last_timestamp else "UPDATED",
                            "timestamp": timestamp, "spot": tick.spot})
        return {"results": results}

    app.route("/market-data/snapshot", method="GET", callback=snapshot)
    app.route("/market-data/quotes", method="GET", callback=quotes)
    app.route("/market-data/quotes/<provider>/<symbol:path>", method="GET", callback=provider_quote)
    app.route("/market-data/history", method="GET", callback=history)
    app.route("/market-data/refresh", method="POST", callback=refresh)
    app.route("/market-data/watchlist", method="GET", callback=get_watchlist)
    app.route("/market-data/watchlist", method="PUT", callback=put_watchlist)
    app.route("/market-data/watchlist/check", method="POST", callback=check_watchlist_item)
    app.route("/market-data/watchlist/refresh", method="POST", callback=refresh_watchlist)
