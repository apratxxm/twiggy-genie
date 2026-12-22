"""Serves the built web app (web/dist) in front of the MCP app, which owns every other path."""

from pathlib import Path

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
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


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
    response.headers.update(HEADERS)
    return response
