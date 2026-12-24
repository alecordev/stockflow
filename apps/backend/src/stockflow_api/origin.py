"""Keeps other websites away from an API without logins.

A page that somebody visits can send requests to this computer. Two ways must be closed: a request
from the page itself, and a page whose own name was pointed at this address (DNS rebinding).
"""

from __future__ import annotations

import ipaddress
from collections.abc import Collection
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

_SAFE = {"GET", "HEAD", "OPTIONS"}


def host_name(address: str) -> str:
    """Name in a ``Host`` header, without port; empty if it cannot be read."""
    try:
        return (urlsplit(f"//{address}").hostname or "").rstrip(".")
    except ValueError:
        return ""


def _origin_name(origin: str) -> str | None:
    try:
        return host_name(urlsplit(origin).netloc)
    except ValueError:
        return None


def is_local(name: str) -> bool:
    """Whether nobody can register this name on the internet: an address, or a name without dots."""
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return bool(name) and ("." not in name or name.endswith((".localhost", ".docker.internal")))
    return True


class OriginGuard:
    def __init__(self, app: ASGIApp, hosts: Collection[str], origins: Collection[str]) -> None:
        self.app = app
        self.hosts = {host.lower() for host in hosts}
        self.origins = set(origins)

    def problem(self, method: str, headers: Headers) -> str | None:
        # The frontend passes on the name under which the browser reached it.
        shown = headers.get("x-forwarded-host") or headers.get("host", "")
        for address in (headers.get("host", ""), shown):
            name = host_name(address)
            if not is_local(name) and name not in self.hosts:
                return f"'{name}' is not a name of this server. Add it to STOCKFLOW_ALLOWED_HOSTS"
        origin = headers.get("origin")
        if method in _SAFE or origin in self.origins:
            return None
        site = headers.get("sec-fetch-site")
        if site is None:  # an old browser, or an address without TLS
            foreign = origin is not None and _origin_name(origin) != host_name(shown)
        else:
            foreign = site == "cross-site"
        return "Another website may not change anything here" if foreign else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            problem = self.problem(scope["method"], Headers(scope=scope))
            if problem:
                await JSONResponse({"detail": problem}, 403)(scope, receive, send)
                return
        await self.app(scope, receive, send)
