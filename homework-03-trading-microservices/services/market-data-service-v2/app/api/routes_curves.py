from bottle import response


def register_curve_routes(app, hub, poller):
    def curves():
        return {"curves": hub.curves(), "sources": poller.status()}

    def provider_curves(provider):
        source = provider.upper()
        if source not in poller.sources:
            response.status = 404
            return {"error": f"unknown curve provider {provider!r}, expected one of {sorted(poller.sources)}"}
        return {"curves": hub.curves(source), "source": poller.status()[source]}

    def refresh():
        poller.refresh()
        response.status = 202
        return {"refreshing": sorted(poller.sources)}

    app.route("/curves", method="GET", callback=curves)
    app.route("/curves/refresh", method="POST", callback=refresh)
    app.route("/curves/<provider>", method="GET", callback=provider_curves)
