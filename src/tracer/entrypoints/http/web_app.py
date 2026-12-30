"""Serves the built web application (apps/web) from the same origin as the API."""

import os
from typing import Any, Final

from starlette.responses import Response
from starlette.staticfiles import StaticFiles

_HEADERS: Final = {
    # Everything comes from this origin: an injected script or a foreign frame does not run.
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class WebApp(StaticFiles):
    def file_response(
        self, full_path: str | os.PathLike[str], *args: Any, **kwargs: Any
    ) -> Response:
        response = super().file_response(full_path, *args, **kwargs)
        response.headers.update(_HEADERS)
        # Built assets carry a hash in their name; the page that names them must be fresh.
        hashed = "assets" in os.fspath(full_path).replace("\\", "/").split("/")
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if hashed else "no-cache"
        )
        return response
