"""FastAPI entry point: REST API, MCP server and Genie in one service."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from starlette.routing import Route
from starlette.staticfiles import StaticFiles

from app.api import auth, chat, commerce, groups, meta
from app.config import get_settings
from app.domain.errors import DomainError
from app.limiter import limiter
from app.mcp_server.server import McpEndpoint, create_mcp_server
from app.seed import init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app() -> FastAPI:
    mcp = create_mcp_server()
    mcp_endpoint = McpEndpoint(mcp)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        init_db()
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Twiggy Genie", version="0.1.0", lifespan=lifespan)
    app.state.limiter = limiter

    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError):
        headers = {"WWW-Authenticate": "Bearer"} if exc.http_status == 401 else None
        return JSONResponse(status_code=exc.http_status, content={"error": exc.to_dict()}, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        errors = [
            {"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "VALIDATION_ERROR", "message": "Invalid request.", "details": errors}},
        )

    @app.exception_handler(RateLimitExceeded)
    async def rate_limited(_: Request, exc: RateLimitExceeded):
        return JSONResponse(
            status_code=429,
            content={"error": {"code": "RATE_LIMITED", "message": f"Too many requests: {exc.detail}"}},
        )

    app.include_router(meta.router)
    app.include_router(auth.router)
    app.include_router(commerce.router)
    app.include_router(groups.router)
    app.include_router(chat.router)
    app.router.routes.append(Route("/mcp", endpoint=mcp_endpoint, include_in_schema=False))
    app.router.routes.append(Route("/mcp/", endpoint=mcp_endpoint, include_in_schema=False))

    web_dir = get_settings().web_dir
    if web_dir.is_dir():
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")  # last: matches everything
    return app


app = create_app()
