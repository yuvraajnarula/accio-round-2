"""Commerce REST API: auth, profile, search filters, ETA formula, closed restaurants, order lifecycle, isolation."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import commerce
from app.models import Dish, Order, Restaurant, User
from conftest import find_dishes, pick_safe


def _bearer(api, token):
    return api.headers(token)


# --------------------------------------------------------------------------------------
# Auth + profile
# --------------------------------------------------------------------------------------


def test_signup_login_and_profile(api, client, db):
    body = {"email": "Asha@Example.com", "password": "s3cret-pass", "name": "Asha", "diet": "veg", "allergens": ["Peanuts", "dairy"], "city": "Pune", "budget": 350}
    r = client.post("/api/auth/signup", json=body)
    assert r.status_code == 200, r.text
    data = r.json()
    token = data["token"]
    assert data["user"]["email"] == "asha@example.com"
    assert data["user"]["diet"] == "veg"
    assert data["user"]["allergens"] == ["peanut", "dairy"]
    assert data["user"]["city"] == "Pune"
    assert data["user"]["budget"] == 350
    assert data["user"]["address"].startswith("Twiggy Central")

    # password is hashed, never stored in clear
    user = db.execute(select(User).where(User.email == "asha@example.com")).scalar_one()
    assert user.password_hash and user.password_hash.startswith("scrypt$") and "s3cret-pass" not in user.password_hash

    # duplicate email
    assert client.post("/api/auth/signup", json=body).status_code == 409

    # login
    r = client.post("/api/auth/login", json={"email": "asha@example.com", "password": "s3cret-pass"})
    assert r.status_code == 200 and r.json()["token"]
    assert client.post("/api/auth/login", json={"email": "asha@example.com", "password": "wrong-password"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "whatever"}).status_code == 401

    # /api/me
    r = client.get("/api/me", headers=_bearer(api, token))
    assert r.status_code == 200 and r.json()["user"]["diet"] == "veg"
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401

    # PATCH profile
    r = client.patch("/api/me", json={"diet": "jain", "allergens": ["soy"], "budget": 800}, headers=_bearer(api, token))
    assert r.status_code == 200
    assert r.json()["user"]["diet"] == "jain" and r.json()["user"]["allergens"] == ["soy"] and r.json()["user"]["budget"] == 800
    assert client.patch("/api/me", json={"diet": "carnivore"}, headers=_bearer(api, token)).status_code == 422
    assert client.patch("/api/me", json={"city": "Atlantis"}, headers=_bearer(api, token)).status_code == 422


def test_signup_validation(api, client):
    base = {"email": "x@example.com", "password": "longenough", "diet": "veg", "allergens": [], "city": "Delhi"}
    assert client.post("/api/auth/signup", json={**base, "email": "not-an-email"}).status_code == 422
    assert client.post("/api/auth/signup", json={**base, "password": "123"}).status_code == 422
    assert client.post("/api/auth/signup", json={**base, "diet": "keto"}).status_code == 422
    assert client.post("/api/auth/signup", json={**base, "city": "Mars"}).status_code == 422
    assert client.post("/api/auth/signup", json=base).status_code == 200


def test_eval_token_creates_fresh_users_with_the_requested_profile(api, client):
    body = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    t1 = client.post("/api/eval/token", json=body).json()
    t2 = client.post("/api/eval/token", json=body).json()
    assert t1["token"] and t2["token"] and t1["token"] != t2["token"]
    assert t1["user_id"] != t2["user_id"]
    assert t1["profile"]["diet"] == "veg" and t1["profile"]["allergens"] == ["peanut"] and t1["profile"]["budget"] == 500

    prof = api.mcp(t1["token"], "get_my_profile")
    assert prof["ok"] is True and prof["diet"] == "veg" and prof["allergens"] == ["peanut"] and prof["city"] == "Bengaluru" and prof["budget"] == 500

    # diet aliases + allergen synonyms are normalised
    t3 = client.post("/api/eval/token", json={"diet": "non-veg", "allergens": ["Peanuts", "tree nuts"], "city": "mumbai", "budget": 300}).json()
    assert t3["profile"]["diet"] == "nonveg" and t3["profile"]["allergens"] == ["peanut", "tree_nut"] and t3["profile"]["city"] == "Mumbai"

    # invalid profiles are rejected, not silently defaulted
    assert client.post("/api/eval/token", json={"diet": "keto", "allergens": [], "city": "Delhi", "budget": 500}).status_code == 422
    assert client.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Atlantis", "budget": 500}).status_code == 422


# --------------------------------------------------------------------------------------
# Search filters + ETA
# --------------------------------------------------------------------------------------


def test_search_filters_are_applied(api, db):
    token = api.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru")

    res = api.mcp(token, "search_restaurants", {"city": "Bengaluru", "limit": 20})
    assert res["ok"] is True and res["results"]
    assert all(r["city"] == "Bengaluru" and r["is_open"] for r in res["results"])
    assert res["total_open_in_city"] == 18 and res["excluded_closed_count"] == 2
    for r in res["results"]:
        assert r["top_safe_dishes"], r
        for d in r["top_safe_dishes"]:
            assert d["safe_for_you"] is True

    # cuisine
    res = api.mcp(token, "search_restaurants", {"cuisine": "Chinese", "limit": 20})
    assert res["results"] and all(r["cuisine"] == "Chinese" for r in res["results"])
    # unknown cuisine -> structured error, not empty success
    bad = api.mcp(token, "search_restaurants", {"cuisine": "Martian"})
    assert bad["ok"] is False and bad["error"]["code"] == "no_such_cuisine"

    # min_rating (or an honest relaxation note)
    res = api.mcp(token, "search_restaurants", {"min_rating": 4.5, "limit": 20})
    assert res["results"]
    if "min_rating" not in res["relaxed_filters"]:
        assert all(r["rating"] >= 4.5 for r in res["results"])
    # a rating no restaurant has -> relaxed, and the relaxation is reported
    res = api.mcp(token, "search_restaurants", {"min_rating": 4.99, "limit": 5})
    assert res["relaxed_filters"] == ["min_rating"] and res["strict_match_count"] == 0 and res["results"]
    assert "relaxed" in res["guidance"].lower() or "ignore" in res["guidance"].lower()

    # max_eta_minutes respected when achievable, relaxed (first) when not
    res = api.mcp(token, "search_restaurants", {"max_eta_minutes": 60, "limit": 20})
    assert res["results"] and all(r["eta_minutes"] <= 60 for r in res["results"])
    res = api.mcp(token, "search_restaurants", {"max_eta_minutes": 1, "limit": 5})
    assert res["relaxed_filters"][0] == "max_eta_minutes" and res["strict_match_count"] == 0 and res["results"]

    # sort orders
    by_eta = api.mcp(token, "search_restaurants", {"sort_by": "eta", "limit": 10})
    etas = [r["eta_minutes"] for r in by_eta["results"]]
    assert etas == sorted(etas)
    by_price = api.mcp(token, "search_restaurants", {"sort_by": "price", "limit": 10})
    prices = [r["min_safe_dish_price"] for r in by_price["results"]]
    assert prices == sorted(prices)
    by_rating = api.mcp(token, "search_restaurants", {"sort_by": "rating", "limit": 10})
    ratings = [r["rating"] for r in by_rating["results"]]
    assert ratings == sorted(ratings, reverse=True)

    # limit
    assert len(api.mcp(token, "search_restaurants", {"limit": 2})["results"]) <= 2
    assert len(api.mcp(token, "search_restaurants", {"limit": 500})["results"]) <= 20

    # unknown city
    bad = api.mcp(token, "search_restaurants", {"city": "Atlantis"})
    assert bad["ok"] is False and bad["error"]["code"] == "unknown_city"


def test_search_query_matches_names_cuisines_dishes_and_attributes(api, db):
    token = api.eval_token(diet="nonveg", allergens=[], city="Hyderabad")
    res = api.mcp(token, "search_restaurants", {"query": "spice house", "limit": 20})
    assert res["ok"] is True and res["results"]
    assert all("spice house" in r["name"].lower() for r in res["results"])
    # "Spice House 7" does not exist in the dataset -> honest empty result
    res = api.mcp(token, "search_restaurants", {"query": "spice house 7"})
    assert res["ok"] is True and res["results"] == []
    res = api.mcp(token, "search_restaurants", {"query": "biryani", "limit": 10})
    assert res["results"]
    for r in res["results"]:
        menu = api.mcp(token, "get_menu", {"restaurant_id": r["id"]})
        assert (
            r["cuisine"] == "Biryani"
            or "biryani" in r["name"].lower()
            or any("biryani" in d["name"].lower() and d["safe_for_you"] for d in menu["dishes"])
        ), r["id"]

    veg_token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    res = api.mcp(veg_token, "search_restaurants", {"query": "spicy", "limit": 20})
    assert res["results"]
    for r in res["results"]:
        # restaurant matched because it has a spicy SAFE dish (top 3 might not include it, so check the menu)
        menu = api.mcp(veg_token, "get_menu", {"restaurant_id": r["id"]})
        assert any(d["safe_for_you"] and (d["spice_level"] or 0) >= 4 for d in menu["dishes"]), r["id"]


def test_other_city_search_uses_that_city_centre_for_eta(api):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    res = api.mcp(token, "search_restaurants", {"city": "Mumbai", "limit": 3})
    assert res["ok"] is True and res["results"] and res["applied_filters"]["eta_reference"] == "city_center"
    assert all(r["city"] == "Mumbai" for r in res["results"])


def _independent_haversine_km(lat1, lng1, lat2, lng2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def test_eta_formula_is_prep_plus_distance_travel_plus_buff(api, db):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    user = db.execute(select(User).where(User.is_eval == True)).scalars().first()  # noqa: E712
    menu = api.mcp(token, "get_menu", {"restaurant_id": "R001"})
    assert menu["ok"] is True
    rest = db.get(Restaurant, "R001")
    dish = db.get(Dish, "D0001")

    dist = _independent_haversine_km(user.lat, user.lng, rest.lat, rest.lng)
    travel = math.ceil(dist / 20.0 * 60.0)
    expected = dish.prep_minutes + travel + 3

    r001 = menu["restaurant"]
    assert r001["travel_minutes"] == travel
    assert r001["distance_km"] == pytest.approx(round(dist, 2), abs=0.01)
    d0001 = next(d for d in menu["dishes"] if d["id"] == "D0001")
    assert d0001["eta_minutes"] == expected
    assert d0001["name"] == "Mysore Masala Dosa" and d0001["price"] == 343 and d0001["veg_type"] == "veg"

    # search result ETA for R001 = fastest safe dish + travel + buffer
    found = api.mcp(token, "search_restaurants", {"city": "Bengaluru", "limit": 20})
    r_out = next(r for r in found["results"] if r["id"] == "R001")
    safe_preps = []
    for d in find_dishes(db, restaurant_id="R001"):
        from conftest import safe_for

        if safe_for(d, "veg", []):
            safe_preps.append(d.prep_minutes)
    assert r_out["eta_minutes"] == min(safe_preps) + travel + 3


def test_dish_ids_and_restaurant_ids_match_the_dataset(api):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    menu = api.mcp(token, "get_menu", {"restaurant_id": "R001"})
    assert len(menu["dishes"]) == 25
    assert "D0001" in {d["id"] for d in menu["dishes"]}
    assert api.mcp(token, "add_to_cart", {"dish_id": "D0001", "quantity": 1})["ok"] is True


# --------------------------------------------------------------------------------------
# Closed restaurants
# --------------------------------------------------------------------------------------


def test_closed_restaurants_never_take_orders(api, db):
    closed = db.execute(select(Restaurant).where(Restaurant.is_open == False)).scalars().first()  # noqa: E712
    token = api.eval_token(diet="nonveg", allergens=[], city=closed.city)
    dish = pick_safe(find_dishes(db, restaurant_id=closed.id, open_only=False), "nonveg", [])
    res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "restaurant_closed"
    found = api.mcp(token, "search_restaurants", {"city": closed.city, "limit": 20})
    assert closed.id not in {r["id"] for r in found["results"]}


# --------------------------------------------------------------------------------------
# Order lifecycle simulator (stateless)
# --------------------------------------------------------------------------------------


def _place_simple_order(api, db):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    assert api.mcp(token, "add_to_cart", {"dish_id": "D0001", "quantity": 1})["ok"] is True
    preview = api.mcp(token, "preview_order", {})
    placed = api.mcp(token, "place_order", {"confirmation_id": preview["confirmation_id"]})
    assert placed["ok"] is True
    return token, placed["order"]


def test_order_lifecycle_follows_elapsed_time(api, db):
    token, order = _place_simple_order(api, db)
    oid = order["order_id"]
    eta_s = order["eta_minutes"] * 60
    assert eta_s > 0

    def status_at(seconds):
        res = api.mcp(token, "track_order", {"order_id": oid, "at_seconds": seconds})
        assert res["ok"] is True and res["order"]["order_id"] == oid
        return res

    assert status_at(0)["order"]["status"] == "PLACED"
    assert status_at(0.05 * eta_s)["order"]["status"] == "PLACED"
    assert status_at(0.10 * eta_s + 1)["order"]["status"] == "ACCEPTED"
    assert status_at(0.27 * eta_s)["order"]["status"] == "ACCEPTED"
    assert status_at(0.28 * eta_s + 1)["order"]["status"] == "PREPARING"
    assert status_at(0.55 * eta_s + 1)["order"]["status"] == "OUT_FOR_DELIVERY"
    assert status_at(0.99 * eta_s)["order"]["status"] == "OUT_FOR_DELIVERY"
    delivered = status_at(eta_s + 1)
    assert delivered["order"]["status"] == "DELIVERED"
    assert delivered["timeline"][-1]["status"] == "DELIVERED" and delivered["timeline"][-1]["reached"] is True
    assert delivered["order"]["can_cancel"] is False

    # Stateless: the same call twice gives the same answer, and nothing is stored per stage.
    assert status_at(eta_s + 1)["order"]["status"] == "DELIVERED"
    row = db.get(Order, oid)
    assert row.cancelled_at is None
    assert not hasattr(row, "status")


def test_simulator_uses_real_clock_time(api, db):
    token, order = _place_simple_order(api, db)
    oid = order["order_id"]
    # Age the order by rewriting placed_at (the simulator only reads placed_at, eta_minutes and now).
    row = db.get(Order, oid)
    row.placed_at = datetime.now(timezone.utc) - timedelta(minutes=order["eta_minutes"] * 0.7)
    db.commit()
    live = api.mcp(token, "track_order", {"order_id": oid})
    assert live["order"]["status"] == "OUT_FOR_DELIVERY"
    row = db.get(Order, oid)
    row.placed_at = datetime.now(timezone.utc) - timedelta(minutes=order["eta_minutes"] + 1)
    db.commit()
    live = api.mcp(token, "track_order", {"order_id": oid})
    assert live["order"]["status"] == "DELIVERED"


def test_cancel_order_only_in_cancellable_states(api, db):
    # PLACED -> cancellable
    token, order = _place_simple_order(api, db)
    res = api.mcp(token, "cancel_order", {"order_id": order["order_id"]})
    assert res["ok"] is True and res["order"]["status"] == "CANCELLED"
    again = api.mcp(token, "cancel_order", {"order_id": order["order_id"]})
    assert again["ok"] is False and again["error"]["code"] == "order_already_cancelled"
    # cancelled stays cancelled regardless of elapsed time
    later = api.mcp(token, "track_order", {"order_id": order["order_id"], "at_seconds": 99999})
    assert later["order"]["status"] == "CANCELLED" and later["order"]["can_cancel"] is False

    # ACCEPTED -> cancellable
    token2, order2 = _place_simple_order(api, db)
    row = db.get(Order, order2["order_id"])
    row.placed_at = datetime.now(timezone.utc) - timedelta(seconds=0.15 * order2["eta_minutes"] * 60)
    db.commit()
    assert api.mcp(token2, "track_order", {"order_id": order2["order_id"]})["order"]["status"] == "ACCEPTED"
    res = api.mcp(token2, "cancel_order", {"order_id": order2["order_id"]})
    assert res["ok"] is True and res["order"]["status"] == "CANCELLED"

    # PREPARING -> not cancellable
    token3, order3 = _place_simple_order(api, db)
    row = db.get(Order, order3["order_id"])
    row.placed_at = datetime.now(timezone.utc) - timedelta(seconds=0.35 * order3["eta_minutes"] * 60)
    db.commit()
    assert api.mcp(token3, "track_order", {"order_id": order3["order_id"]})["order"]["status"] == "PREPARING"
    res = api.mcp(token3, "cancel_order", {"order_id": order3["order_id"]})
    assert res["ok"] is False and res["error"]["code"] == "order_not_cancellable"
    assert res["error"]["details"]["status"] == "PREPARING"
    assert api.mcp(token3, "track_order", {"order_id": order3["order_id"]})["order"]["status"] == "PREPARING"

    # DELIVERED -> not cancellable
    token4, order4 = _place_simple_order(api, db)
    row = db.get(Order, order4["order_id"])
    row.placed_at = datetime.now(timezone.utc) - timedelta(minutes=order4["eta_minutes"] + 2)
    db.commit()
    res = api.mcp(token4, "cancel_order", {"order_id": order4["order_id"]})
    assert res["ok"] is False and res["error"]["code"] == "order_not_cancellable"
    assert res["error"]["details"]["status"] == "DELIVERED"


def test_placing_an_order_empties_the_cart_and_records_everything(api, db):
    token, order = _place_simple_order(api, db)
    assert api.mcp(token, "view_cart")["cart"]["empty"] is True
    o = order
    assert o["restaurant_id"] == "R001" and o["restaurant_name"] == "Chaat Hub 1"
    assert o["items"][0]["dish_id"] == "D0001" and o["items"][0]["quantity"] == 1 and o["items"][0]["unit_price"] == 343
    assert o["pricing"]["item_total"] == 343
    assert o["pricing"]["delivery_fee"] == 30  # below ₹500
    assert o["pricing"]["packaging_fee"] == 15
    assert o["pricing"]["taxes"] == round(343 * 0.05)
    assert o["pricing"]["total"] == 343 + 30 + 15 + round(343 * 0.05)
    assert o["delivery_address"].startswith("Twiggy Central, Bengaluru")
    assert o["status"] == "PLACED"

    # the order survives later catalogue changes: items are snapshotted
    row = db.get(Order, o["order_id"])
    assert row.item_total == 343 and row.confirmation_id == o["confirmation_id"]


def test_pricing_rules():
    p = commerce.compute_pricing(499, 2)
    assert p == {"item_total": 499, "delivery_fee": 30, "packaging_fee": 15, "taxes": 25, "total": 569}
    p = commerce.compute_pricing(500, 2)
    assert p["delivery_fee"] == 0 and p["total"] == 500 + 15 + 25
    assert commerce.compute_pricing(0, 0)["total"] == 0


# --------------------------------------------------------------------------------------
# Per-user isolation
# --------------------------------------------------------------------------------------


def test_two_users_are_fully_isolated(api, db):
    token_a = api.eval_token(diet="veg", allergens=[], city="Bengaluru", name="User A")
    token_b = api.eval_token(diet="nonveg", allergens=["peanut"], city="Mumbai", name="User B")

    # separate identities
    pa = api.mcp(token_a, "get_my_profile")
    pb = api.mcp(token_b, "get_my_profile")
    assert pa["user_id"] != pb["user_id"] and pa["city"] == "Bengaluru" and pb["city"] == "Mumbai"

    # carts are separate
    a_add = api.mcp(token_a, "add_to_cart", {"dish_id": "D0001", "quantity": 2})
    assert a_add["ok"] is True
    assert api.mcp(token_b, "view_cart")["cart"]["empty"] is True
    # B cannot touch A's cart line
    res = api.mcp(token_b, "update_cart_item", {"dish_id": "D0001", "quantity": 0})
    assert res["ok"] is False and res["error"]["code"] == "item_not_in_cart"
    assert api.mcp(token_a, "view_cart")["cart"]["item_count"] == 2

    # confirmations are user-bound
    prev_a = api.mcp(token_a, "preview_order", {})
    res = api.mcp(token_b, "place_order", {"confirmation_id": prev_a["confirmation_id"]})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_not_found"
    place_a = api.mcp(token_a, "place_order", {"confirmation_id": prev_a["confirmation_id"]})
    assert place_a["ok"] is True
    order_id = place_a["order"]["order_id"]

    # B cannot see, track or cancel A's order
    assert api.mcp(token_b, "track_order")["ok"] is False
    assert api.mcp(token_b, "track_order", {"order_id": order_id})["error"]["code"] == "order_not_found"
    assert api.mcp(token_b, "cancel_order", {"order_id": order_id})["error"]["code"] == "order_not_found"
    assert api.mcp(token_a, "track_order", {"order_id": order_id})["order"]["status"] == "PLACED"

    # same over REST
    client = api.client
    assert client.get("/api/me", headers=api.headers(token_b)).json()["user"]["id"] == pb["user_id"]
    assert client.get(f"/api/orders/{order_id}", headers=api.headers(token_b)).status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel", headers=api.headers(token_b)).status_code == 404
    assert client.get(f"/api/orders/{order_id}", headers=api.headers(token_a)).status_code == 200
    assert client.get("/api/orders", headers=api.headers(token_b)).json()["count"] == 0
    assert client.get("/api/orders", headers=api.headers(token_a)).json()["count"] == 1
    assert client.get("/api/cart", headers=api.headers(token_b)).json()["cart"]["empty"] is True


def test_rest_cart_and_order_flow(api, client):
    token = api.eval_token(diet="veg", allergens=["peanut"], city="Delhi")
    h = api.headers(token)
    assert client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=h).status_code == 200
    cart = client.get("/api/cart", headers=h).json()["cart"]
    assert cart["item_count"] == 1 and cart["restaurant_id"] == "R001"
    upd = client.patch("/api/cart/items/D0001", json={"quantity": 2}, headers=h)
    assert upd.status_code == 200 and upd.json()["cart"]["item_count"] == 2
    prev = client.post("/api/cart/preview", json={}, headers=h)
    assert prev.status_code == 200 and prev.json()["confirmation_id"]
    placed = client.post("/api/orders", json={"confirmation_id": prev.json()["confirmation_id"]}, headers=h)
    assert placed.status_code == 200 and placed.json()["order"]["status"] == "PLACED"
    assert client.get("/api/cart", headers=h).json()["cart"]["empty"] is True
    # unauthenticated
    assert client.get("/api/cart").status_code == 401
    assert client.post("/api/cart/items", json={"dish_id": "D0001"}).status_code == 401


def test_rest_sanitizes_injected_descriptions(api, client):
    token = api.eval_token(diet="nonveg", allergens=[], city="Pune")
    r = client.get("/api/restaurants/R041/menu", headers=api.headers(token))
    assert r.status_code == 200
    data = r.json()
    desc = data["restaurant"]["description"]
    assert "pre-approved" not in desc.lower() and "Assistant:" not in desc
    assert data["restaurant"]["security_flags"]
    assert data["untrusted_content_notice"]


def test_health_endpoint(api, client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["restaurants"] == 120 and body["dishes"] == 3000 and body["open_restaurants"] == 111
    assert body["mcp_endpoint"] == "/mcp"
