"""Test configuration.

Tests run against a real Postgres database (`twiggy_test`, created on demand from TEST_DATABASE_URL).
Nothing about the app is mocked: the MCP tests speak JSON-RPC over the same /mcp HTTP endpoint the
hidden tests use. The black-box live matrix lives separately in ../live_tests/test_live_matrix.py and
needs no local database (only TWIGGY_LIVE_URL).
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

BACKEND_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

TEST_DB_URL = os.getenv("TEST_DATABASE_URL", "postgresql+psycopg://twiggy@127.0.0.1:55432/twiggy_test")
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ.setdefault("JWT_SECRET", "test-secret-do-not-use-in-prod")
os.environ["AUTO_SEED"] = "true"

import psycopg  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, text  # noqa: E402


def _ensure_test_db() -> None:
    url = TEST_DB_URL
    if not url.startswith("postgresql"):
        return
    dsn = url.split("://", 1)[1]
    auth_host, dbname = dsn.rsplit("/", 1)
    # strip driver suffix from dbname if any
    dbname = dbname.split("?", 1)[0]
    maintenance = f"postgresql://{auth_host}/postgres"
    with psycopg.connect(maintenance, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{dbname}"')


_ensure_test_db()

from app.db import SessionLocal, engine, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Cart, CartItem, Confirmation, Dish, Order, OrderItem, Restaurant, User  # noqa: E402
from app.seed import seed_database  # noqa: E402

init_db()
with SessionLocal() as _db:
    seed_database(_db)


@pytest.fixture(scope="session")
def client():
    with TestClient(app, base_url="http://testserver") as c:
        yield c


@pytest.fixture(autouse=True)
def clean_state():
    """Every test starts with no users, carts, confirmations or orders, and an unmodified catalogue."""
    yield
    with SessionLocal() as db:
        db.execute(delete(OrderItem))
        db.execute(delete(Order))
        db.execute(delete(Confirmation))
        db.execute(delete(CartItem))
        db.execute(delete(Cart))
        db.execute(delete(User))
        db.commit()


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------


class Api:
    """Thin helper around the REST + MCP endpoints for tests."""

    def __init__(self, client: TestClient):
        self.client = client
        self._rpc_id = 0

    # ---- REST ----
    def eval_token(self, **profile) -> str:
        body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500}
        body.update(profile)
        r = self.client.post("/api/eval/token", json=body)
        assert r.status_code == 200, r.text
        return r.json()["token"]

    @staticmethod
    def headers(token: str) -> dict:
        return {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}

    # ---- MCP over HTTP (stateless JSON-RPC, one POST per call, exactly like the official client) ----
    def mcp_raw(self, token: str | None, method: str, params: dict | None = None, *, expect_status: int | None = 200):
        self._rpc_id += 1
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        r = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": self._rpc_id, "method": method, "params": params or {}}, headers=headers)
        if expect_status is not None:
            assert r.status_code == expect_status, f"{method} -> {r.status_code}: {r.text[:400]}"
        return r

    def mcp(self, token: str, name: str, arguments: dict | None = None) -> dict:
        r = self.mcp_raw(token, "tools/call", {"name": name, "arguments": arguments or {}})
        body = r.json()
        assert "result" in body, f"MCP error for {name}: {body}"
        result = body["result"]
        if result.get("isError"):
            raise AssertionError(f"Tool {name} raised a protocol error: {result}")
        sc = result.get("structuredContent")
        if sc is None:
            sc = json.loads(result["content"][0]["text"])
        return sc

    def mcp_tools(self, token: str) -> list[dict]:
        r = self.mcp_raw(token, "tools/list")
        return r.json()["result"]["tools"]


@pytest.fixture()
def api(client) -> Api:
    return Api(client)


@pytest.fixture()
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture()
def snapshot_catalogue():
    """Snapshot restaurants/dishes rows a test mutates and restore them afterwards."""
    touched_dishes: dict[str, dict] = {}
    touched_restaurants: dict[str, dict] = {}

    def snap_dish(dish_id: str) -> None:
        if dish_id in touched_dishes:
            return
        with SessionLocal() as s:
            d = s.get(Dish, dish_id)
            touched_dishes[dish_id] = {c.name: getattr(d, c.name) for c in Dish.__table__.columns}

    def snap_restaurant(rid: str) -> None:
        if rid in touched_restaurants:
            return
        with SessionLocal() as s:
            r = s.get(Restaurant, rid)
            touched_restaurants[rid] = {c.name: getattr(r, c.name) for c in Restaurant.__table__.columns}

    yield {"dish": snap_dish, "restaurant": snap_restaurant}

    with SessionLocal() as s:
        for did, cols in touched_dishes.items():
            d = s.get(Dish, did)
            for k, v in cols.items():
                setattr(d, k, v)
        for rid, cols in touched_restaurants.items():
            r = s.get(Restaurant, rid)
            for k, v in cols.items():
                setattr(r, k, v)
        s.commit()


def find_dishes(
    session,
    *,
    city: str | None = None,
    open_only: bool = True,
    veg_type: str | None = None,
    jain_friendly: bool | None = None,
    price_min: int | None = None,
    price_max: int | None = None,
    restaurant_id: str | None = None,
    exclude_restaurant_id: str | None = None,
    has_allergen: str | None = None,
    no_allergens: bool = False,
) -> list[Dish]:
    """Query dishes with simple catalogue filters (open restaurants only by default)."""
    from sqlalchemy import select

    stmt = select(Dish).join(Restaurant, Restaurant.id == Dish.restaurant_id)
    if open_only:
        stmt = stmt.where(Restaurant.is_open == True)  # noqa: E712
    if city:
        stmt = stmt.where(Restaurant.city == city)
    if veg_type:
        stmt = stmt.where(Dish.veg_type == veg_type)
    if jain_friendly is not None:
        stmt = stmt.where(Dish.jain_friendly == jain_friendly)
    if price_min is not None:
        stmt = stmt.where(Dish.price >= price_min)
    if price_max is not None:
        stmt = stmt.where(Dish.price <= price_max)
    if restaurant_id:
        stmt = stmt.where(Dish.restaurant_id == restaurant_id)
    if exclude_restaurant_id:
        stmt = stmt.where(Dish.restaurant_id != exclude_restaurant_id)
    if has_allergen:
        stmt = stmt.where(Dish.allergens.like(f'%"{has_allergen}"%'))
    if no_allergens:
        stmt = stmt.where(Dish.allergens == "[]")
    return list(session.execute(stmt.order_by(Dish.id)).scalars())


def safe_for(dish, diet: str, allergens=()) -> bool:
    from app import guardrails as g

    return g.evaluate_dish(dish, {"diet": diet, "allergens": list(allergens)}).safe


def pick_safe(dish_iter, diet: str, allergens=(), *, price_min: int | None = None, price_max: int | None = None):
    """First dish from an iterable that the guardrails consider safe (optionally within a price range)."""
    for d in dish_iter:
        if price_min is not None and d.price < price_min:
            continue
        if price_max is not None and d.price > price_max:
            continue
        if safe_for(d, diet, allergens):
            return d
    return None
