"""Serves the built web app (web/dist) in front of the MCP app, which owns every other path."""

from pathlib import Path

from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.staticfiles import StaticFiles

# Paths that belong to the server. No file or page is ever served in their place.
RESERVED = {"api", "mcp", ".well-known"}

# Self only. data: is for the small images and fonts that Vite writes into its bundle.
CSP = (
    "default-src 'self'; img-src 'self' data:; font-src 'self' data:; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)


class SafeHeaders:
    """Adds safety headers to every response. It only touches the start of one, so streams still stream."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "same-origin"
                if scope["path"].startswith("/api/"):  # tokens, addresses, orders
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_with_headers)


def with_web(fallback, dist: Path):
    """An ASGI app: unknown /api paths are JSON 404s, pages and assets come from `dist`,
    and everything else goes to `fallback`. Without a built web app there are no pages."""
    index = dist / "index.html"
    static = StaticFiles(directory=dist) if index.is_file() else None

    async def app(scope, receive, send):
        if scope["type"] == "http":
            response = await _respond(scope, static, index)
            if response:
                return await response(scope, receive, send)
        await fallback(scope, receive, send)

    return app


async def _respond(scope, static: StaticFiles | None, index: Path):
    path = scope["path"]
    first = path.split("/")[1] if "/" in path else path
    if first == "api":
        return JSONResponse({"code": "NOT_FOUND", "message": "No such API path."}, status_code=404)
    if static is None or first in RESERVED or scope["method"] not in ("GET", "HEAD") or "\0" in path:
        return None

    response = None
    if path != "/":
        try:
            response = await static.get_response(static.get_path(scope), scope)  # refuses to leave dist
        except HTTPException as error:
            if error.status_code != 404:
                raise
    if response is None:
        # A browser opening a page of the single-page app, not a missing file.
        wants_page = "text/html" in Request(scope).headers.get("accept", "")
        if path != "/" and (not wants_page or first == "assets" or "." in path.rsplit("/", 1)[-1]):
            return None
        response = FileResponse(index)

    # Vite puts a hash of the content in the names under assets/, so those never change.
    hashed = first == "assets" and response.media_type != "text/html"
    response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if hashed else "no-cache"
    response.headers["Content-Security-Policy"] = CSP
    return response
