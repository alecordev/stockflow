"""What one request may use: its size, checked while it arrives, and its share of the processor."""

from __future__ import annotations

import threading

from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: Set at shutdown: requests that still wait for their turn must not begin and hold it up.
CLOSING = threading.Event()


class Turns:
    """Lets some requests work and a few more wait; others are refused at once.

    Requests run in 40 threads. If all of them waited here, not even the health check would answer.
    """

    def __init__(self, working: int, waiting: int) -> None:
        self._work = threading.BoundedSemaphore(working)
        self._places = threading.BoundedSemaphore(working + waiting)

    def __enter__(self) -> None:
        if not self._places.acquire(blocking=False):
            raise HTTPException(503, "the server is busy; try again in a moment")
        self._work.acquire()
        if CLOSING.is_set():
            self.__exit__()
            raise HTTPException(503, "the server is stopping")

    def __exit__(self, *_: object) -> None:
        self._work.release()
        self._places.release()


# Together fewer than the 40 threads.
SLOW = Turns(2, 6)  # computations of several seconds
LIVE = Turns(4, 12)  # live simulations use the processor of the API itself
DRAWING = Turns(1, 9)  # Matplotlib is not thread-safe


class BodyLimit:
    """Refuses requests that are too large while they arrive, not after they filled the memory."""

    def __init__(self, app: ASGIApp, limit: int) -> None:
        self.app = app
        self.limit = limit
        self.problem = f"the request is larger than {limit:,} bytes"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        length = Headers(scope=scope).get("content-length", "")
        if length.isdecimal() and int(length) > self.limit:
            await JSONResponse({"detail": self.problem}, 413)(scope, receive, send)
            return
        received = 0

        async def counted() -> Message:
            # The length is missing when a proxy passes a request on in pieces.
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.limit:
                raise HTTPException(413, self.problem)
            return message

        await self.app(scope, counted, send)
