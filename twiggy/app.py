"""Builds the app: REST under /api, MCP at /mcp, the web app on other paths. Run with `uvicorn twiggy.main:app`."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from twiggy import api, chat_api
from twiggy.config import Settings
from twiggy.db import make_sessions
from twiggy.errors import ServiceError
from twiggy.mcp_server import build_mcp
from twiggy.models import Restaurant
from twiggy.web import SafeHeaders, with_web


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    sessions = make_sessions(settings.database_url)
    mcp = build_mcp(sessions, settings)
    # stateless_http: Vercel may send each request to a different instance.
    mcp_app = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=settings.mcp_hosts(), allowed_origins=settings.mcp_origins()
        ),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with mcp.session_manager.run():
            yield

    # No docs pages: they load scripts from another site.
    app = FastAPI(title="Twiggy Genie", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(SafeHeaders)
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.mcp = mcp
    app.state.llm_transport = None  # tests put a fake model here
    app.state.weather_transport = None  # and a fake weather service here

    @app.exception_handler(ServiceError)
    def service_error(request: Request, error: ServiceError):
        return JSONResponse({"code": error.code, "message": error.message}, status_code=error.status)

    @app.exception_handler(RequestValidationError)
    def invalid_request(request: Request, error: RequestValidationError):
        # FastAPI's default echoes the input back, passwords included.
        fields = [{"loc": e["loc"], "msg": e["msg"]} for e in error.errors()]
        return JSONResponse({"code": "INVALID_REQUEST", "detail": fields}, status_code=422)

    @app.get("/api/health")
    def health():
        """Is the database reachable and seeded?"""
        try:
            with sessions.begin() as session:
                restaurants = session.scalar(select(func.count()).select_from(Restaurant))
        except SQLAlchemyError:
            restaurants = 0
        if not restaurants:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ok", "restaurants": restaurants}

    app.include_router(api.router)
    app.include_router(chat_api.router)
    app.mount("/", with_web(mcp_app, Path(settings.web_dist)))  # last, so it doesn't swallow the routes above
    return app
