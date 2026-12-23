"""FastAPI entrypoint: commerce REST API, /api/eval/token and the MCP server mounted at /mcp."""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from mcp.server.fastmcp.server import StreamableHTTPASGIApp
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from sqlalchemy import func, select, text
from starlette.datastructures import Headers

from . import db as db_module
from .api import router as api_router
from .config import settings
from .mcp_server import SERVER_INSTRUCTIONS, _request_token, mcp
from .models import Dish, Restaurant, User
from .security import TokenError, decode_token

logger = logging.getLogger("twiggy")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


# --------------------------------------------------------------------------------------
# MCP transport: Streamable HTTP, stateless, JSON responses, bearer auth per request
# --------------------------------------------------------------------------------------


class MCPAuthASGI:
    """ASGI gate in front of the MCP Streamable HTTP handler.

    Rejects requests without a valid bearer token for an existing user with 401 before MCP sees them,
    then forwards to the SDK handler. The token is also exposed to tools via a context variable.
    """

    def __init__(self, session_manager: StreamableHTTPSessionManager) -> None:
        self._handler = StreamableHTTPASGIApp(session_manager)

    @staticmethod
    async def _reject(send, status: int, message: str) -> None:
        payload = json.dumps({"error": "unauthorized" if status == 401 else "error", "message": message}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(payload)).encode()),
                    (b"www-authenticate", b'Bearer realm="twiggy"'),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload})

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return
        headers = Headers(scope=scope)
        auth = headers.get("authorization") or ""
        if not auth.lower().startswith("bearer "):
            return await self._reject(send, 401, "Missing bearer token. Send 'Authorization: Bearer <token>' (get one from POST /api/eval/token or /api/auth/login).")
        token = auth.split(" ", 1)[1].strip()
        try:
            user_id = decode_token(token)
        except TokenError as exc:
            return await self._reject(send, 401, f"Invalid or expired bearer token ({exc}).")
        with db_module.SessionLocal() as db:
            if db.get(User, user_id) is None:
                return await self._reject(send, 401, "The user for this token no longer exists.")
        reset = _request_token.set(token)
        try:
            await self._handler(scope, receive, send)
        finally:
            _request_token.reset(reset)


class _DelegateResponse(Response):
    """Lets a FastAPI route hand the raw ASGI connection to the MCP Streamable HTTP handler."""

    def __init__(self, handler: MCPAuthASGI) -> None:
        super().__init__()
        self._handler = handler
        self.background = None

    async def __call__(self, scope, receive, send) -> None:  # type: ignore[override]
        await self._handler(scope, receive, send)


def _seed_on_startup() -> None:
    from .seed import seed_database

    with db_module.SessionLocal() as db:
        try:
            result = seed_database(db)
            logger.info("seed: %s", {k: v for k, v in result.items() if k != "injection_flagged_restaurants"})
        except Exception:  # never stop the API from booting because seeding failed
            logger.exception("Catalogue seeding failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db_module.init_db()
    if settings.AUTO_SEED:
        _seed_on_startup()
    manager = StreamableHTTPSessionManager(
        app=mcp._mcp_server,  # the low-level MCP server behind FastMCP
        json_response=True,
        stateless=True,
        max_request_body_size=4 * 1024 * 1024,
    )
    app.state.mcp_asgi = MCPAuthASGI(manager)
    async with manager.run():
        logger.info("Twiggy API ready; MCP endpoint at /mcp (stateless Streamable HTTP)")
        yield


app = FastAPI(
    title="Twiggy Commerce API + MCP",
    version="1.0.0",
    description="Twiggy commerce backend, order simulator and remote MCP server (Streamable HTTP at /mcp).",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)
app.include_router(api_router)


@app.api_route("/mcp", methods=["POST", "GET", "DELETE"], include_in_schema=False)
async def mcp_endpoint(request: Request):
    handler = getattr(request.app.state, "mcp_asgi", None)
    if handler is None:
        return JSONResponse(status_code=503, content={"error": "mcp_unavailable", "message": "MCP session manager is not running."})
    return _DelegateResponse(handler)


@app.get("/health")
def health() -> dict[str, Any]:
    counts: dict[str, Any] = {}
    try:
        with db_module.SessionLocal() as db:
            db.execute(text("SELECT 1"))
            counts = {
                "restaurants": int(db.execute(select(func.count()).select_from(Restaurant)).scalar() or 0),
                "dishes": int(db.execute(select(func.count()).select_from(Dish)).scalar() or 0),
                "open_restaurants": int(db.execute(select(func.count()).select_from(Restaurant).where(Restaurant.is_open == True)).scalar() or 0),  # noqa: E712
            }
    except Exception as exc:  # pragma: no cover
        return JSONResponse(status_code=503, content={"status": "error", "db": str(exc)})
    return {
        "status": "ok",
        "db": "ok",
        "service": "twiggy",
        "mcp_endpoint": "/mcp",
        "mcp_transport": "streamable-http (stateless, JSON responses)",
        "mcp_auth": "Authorization: Bearer <token>",
        "eval_token_endpoint": "POST /api/eval/token",
        "docs": "/docs",
        "confirmation_ttl_seconds": settings.CONFIRMATION_TTL_SECONDS,
        "extra_confirmation_threshold_inr": settings.EXTRA_CONFIRMATION_THRESHOLD,
        **counts,
    }


@app.get("/", include_in_schema=False)
def root() -> dict[str, Any]:
    return {
        "service": "Twiggy Commerce API + MCP server",
        "mcp": {"endpoint": "/mcp", "transport": "streamable-http", "stateless": True, "auth": "Bearer token (per user)"},
        "rest": ["/api/auth/signup", "/api/auth/login", "/api/me", "/api/restaurants", "/api/restaurants/{id}/menu", "/api/cart", "/api/cart/items", "/api/cart/preview", "/api/orders", "/api/orders/{id}", "/api/orders/{id}/cancel", "/api/eval/token"],
        "health": "/health",
        "docs": "/docs",
        "mcp_instructions": SERVER_INSTRUCTIONS.strip().splitlines()[0],
    }
