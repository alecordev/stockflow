"""Files and pages that routes answer with."""

from __future__ import annotations

from fastapi import Response

# Documents rendered from user models run in an opaque origin, without access to this API.
SANDBOX = {"Content-Security-Policy": "sandbox allow-scripts allow-downloads allow-popups"}


def attachment(name: str) -> dict[str, str]:
    return {"Content-Disposition": f'attachment; filename="{name}"'}


def page(text: str, name: str) -> Response:
    return Response(text, media_type="text/html", headers=SANDBOX | attachment(f"{name}.html"))
