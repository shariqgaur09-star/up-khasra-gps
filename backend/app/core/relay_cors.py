"""CORS for the Bhu-Naksha sync relay only.

The bookmarklet runs on the Bhu-Naksha page and calls ``/api/v1/relay/<token>/...`` on
this app (often ``localhost``), so those paths — and only those — accept that origin,
without credentials. Chrome's Private Network Access preflight is answered too.
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

RELAY_PREFIX = "/api/v1/relay/"


class RelayCorsMiddleware:
    def __init__(self, app: ASGIApp, origin: str) -> None:
        self.app = app
        self.origin = origin.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(RELAY_PREFIX):
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        allowed = headers.get(b"origin") == self.origin
        extra = (
            [
                (b"access-control-allow-origin", self.origin),
                (b"vary", b"Origin"),
            ]
            if allowed
            else []
        )
        if scope["method"] == "OPTIONS":
            preflight = [
                (b"access-control-allow-methods", b"GET, POST"),
                (b"access-control-allow-headers", b"Content-Type"),
                (b"access-control-allow-private-network", b"true"),
                (b"access-control-max-age", b"600"),
            ]
            await send(
                {
                    "type": "http.response.start",
                    "status": 204 if allowed else 403,
                    "headers": extra + (preflight if allowed else []),
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = dict(message)
                message["headers"] = [*message.get("headers", []), *extra]
            await send(message)

        await self.app(scope, receive, send_with_cors)
