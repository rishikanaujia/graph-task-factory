"""How large a request the API reads (docs/SECURITY_REVIEW.md).

A route's body is read whole, and its JSON taken apart, before anything else
is done for it: before the session is looked at. With no bound, one caller
sending a few hundred megabytes at once held the API's memory and its loop.
A body larger than `MAX_REQUEST_BYTES` is refused: at once when it says its
size, and as soon as it passes the bound when it does not.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

# The largest body the API reads. What any form of the application sends is far less: the largest is an
# edit, of at most 24,200 characters, or a scope of the names of up to 5,000 tables.
MAX_REQUEST_BYTES = 2 * 1024 * 1024

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
App = Callable[[Scope, Receive, Send], Awaitable[None]]

TOO_LARGE = b'{"error":{"code":"request_too_large","message":"The request is larger than this application accepts."}}'


class BoundedBody:
    """ASGI middleware that refuses a request whose body is larger than `most` bytes."""

    def __init__(self, app: App, most: int = MAX_REQUEST_BYTES) -> None:
        self.app, self.most = app, most

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        said = dict(scope.get("headers") or []).get(b"content-length")
        if said is not None and (not said.isdigit() or int(said) > self.most):
            await _refuse(send)
            return
        seen, over, answered = 0, False, False

        async def bounded() -> Message:
            nonlocal seen, over
            if over:
                return {"type": "http.request", "body": b"", "more_body": False}
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.most:
                    # The body ends here for the route, which sees what it holds as incomplete; nothing
                    # more is read from the caller, and the answer is ours.
                    over = True
                    return {"type": "http.request", "body": b"", "more_body": False}
            return message

        async def answer(message: Message) -> None:
            nonlocal answered
            if not over:
                await send(message)
            elif not answered:
                answered = True
                await _refuse(send)

        await self.app(scope, bounded, answer)


async def _refuse(send: Send) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(TOO_LARGE)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": TOO_LARGE})
