from bottle import response


def register_stream_routes(app, hub, scheduler):
    def _sse_headers():
        response.content_type = "text/event-stream"
        response.set_header("Cache-Control", "no-cache")

    def stream():
        _sse_headers()
        return hub.stream_events()

    def provider_stream(provider):
        source = provider.upper()
        if source not in scheduler.sources:
            response.status = 404
            return {"error": f"unknown provider {provider!r}, expected one of {sorted(scheduler.sources)}"}
        _sse_headers()
        return hub.stream_events(source)

    app.route("/market-data/stream", method="GET", callback=stream)
    app.route("/market-data/stream/<provider>", method="GET", callback=provider_stream)
