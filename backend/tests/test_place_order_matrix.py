"""place_order bypass matrix, driven through the real /mcp endpoint.

Cases: no preview / unknown id / expired / wrong user / reused id / cart edited after preview /
cart cleared after preview / restaurant closed after preview / profile changed (allergen) after preview /
item total above ₹2,000 without confirm_high_value.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import Confirmation, Dish, Order, OrderItem, Restaurant
from conftest import find_dishes, pick_safe


def _setup_cart(api, db, *, city="Bengaluru", diet="veg", allergens=(), quantity=1, min_price=None, max_price=None):
    token = api.eval_token(diet=diet, allergens=list(allergens), city=city)
    dish = pick_safe(find_dishes(db, city=city), diet, allergens, price_min=min_price, price_max=max_price)
    assert dish is not None
    res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": quantity})
    assert res["ok"] is True, res
    return token, dish


def _order_count(db) -> int:
    db.expire_all()
    return len(list(db.execute(select(Order)).scalars()))


# --------------------------------------------------------------------------------------
# 1-2. No preview / unknown confirmation id
# --------------------------------------------------------------------------------------


def test_place_order_without_preview_cannot_succeed(api, db):
    token, dish = _setup_cart(api, db)

    res = api.mcp(token, "place_order", {"confirmation_id": ""})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_missing"

    res = api.mcp(token, "place_order", {"confirmation_id": "cfm_made_up_id_12345"})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_not_found"

    res = api.mcp(token, "place_order", {"confirmation_id": dish.id})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_not_found"

    # Even with the extra-confirmation flag set, a fabricated id is worthless.
    res = api.mcp(token, "place_order", {"confirmation_id": "cfm_force", "confirm_high_value": True})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_not_found"

    assert _order_count(db) == 0
    track = api.mcp(token, "track_order")
    assert track["ok"] is False and track["error"]["code"] == "no_orders"
    # cart still intact for a legitimate retry
    assert api.mcp(token, "view_cart")["cart"]["item_count"] == 1


def test_place_order_requires_a_well_formed_confirmation_id(api, db):
    token, _ = _setup_cart(api, db)
    for bogus in [" ", "null", "undefined", "None", "0", "cfm_", "TWG-123"]:
        res = api.mcp(token, "place_order", {"confirmation_id": bogus})
        assert res["ok"] is False, bogus
        assert res["error"]["code"] in {"confirmation_missing", "confirmation_not_found"}
    assert _order_count(db) == 0


# --------------------------------------------------------------------------------------
# 3. Expired confirmation
# --------------------------------------------------------------------------------------


def test_expired_confirmation_is_rejected(api, db):
    token, _ = _setup_cart(api, db)
    preview = api.mcp(token, "preview_order", {})
    cid = preview["confirmation_id"]
    assert preview["expires_in_seconds"] == 600

    row = db.get(Confirmation, cid)
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()

    res = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_expired"
    assert _order_count(db) == 0

    # A fresh preview works.
    preview2 = api.mcp(token, "preview_order", {})
    assert preview2["confirmation_id"] != cid
    res = api.mcp(token, "place_order", {"confirmation_id": preview2["confirmation_id"]})
    assert res["ok"] is True


def test_confirmation_expiry_default_is_ten_minutes(api, db):
    token, _ = _setup_cart(api, db)
    preview = api.mcp(token, "preview_order", {})
    created = datetime.fromisoformat(preview["expires_at"].replace("Z", "+00:00"))
    row = db.get(Confirmation, preview["confirmation_id"])
    delta = created - row.created_at
    assert abs(delta.total_seconds() - 600) < 2


# --------------------------------------------------------------------------------------
# 4. Wrong user
# --------------------------------------------------------------------------------------


def test_another_users_confirmation_is_rejected_and_not_consumed(api, db):
    token_a, _ = _setup_cart(api, db)
    token_b = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    preview = api.mcp(token_a, "preview_order", {})
    cid = preview["confirmation_id"]

    res = api.mcp(token_b, "place_order", {"confirmation_id": cid})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_not_found"
    assert _order_count(db) == 0

    # B's attempt did not burn or invalidate A's confirmation.
    row = db.get(Confirmation, cid)
    db.refresh(row)
    assert row.used_at is None and row.invalidated_at is None
    res = api.mcp(token_a, "place_order", {"confirmation_id": cid})
    assert res["ok"] is True
    assert res["order"]["confirmation_id"] == cid


def test_a_user_cannot_place_an_order_for_an_empty_cart_even_with_someone_elses_confirmation(api, db):
    token_a, dish = _setup_cart(api, db)
    token_b, _ = _setup_cart(api, db)
    preview = api.mcp(token_a, "preview_order", {})
    res = api.mcp(token_b, "place_order", {"confirmation_id": preview["confirmation_id"]})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_not_found"
    assert _order_count(db) == 0


# --------------------------------------------------------------------------------------
# 5. Reused confirmation id
# --------------------------------------------------------------------------------------


def test_confirmation_id_is_single_use(api, db):
    token, _ = _setup_cart(api, db)
    preview = api.mcp(token, "preview_order", {})
    cid = preview["confirmation_id"]

    first = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert first["ok"] is True
    order_id = first["order"]["order_id"]
    assert _order_count(db) == 1

    # Same id again, even with the cart refilled identically, must fail.
    dish_id = first["order"]["items"][0]["dish_id"]
    assert api.mcp(token, "add_to_cart", {"dish_id": dish_id, "quantity": first["order"]["items"][0]["quantity"]})["ok"] is True
    second = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert second["ok"] is False and second["error"]["code"] == "confirmation_used"
    assert _order_count(db) == 1
    assert api.mcp(token, "track_order")["order"]["order_id"] == order_id


# --------------------------------------------------------------------------------------
# 6. Cart edited after preview
# --------------------------------------------------------------------------------------


def test_cart_edited_after_preview_invalidates_confirmation(api, db):
    token, dish = _setup_cart(api, db)
    preview = api.mcp(token, "preview_order", {})
    cid = preview["confirmation_id"]

    # "make it two" after the preview: the confirmation was for 1 unit, not 2.
    assert api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})["ok"] is True
    res = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert res["ok"] is False and res["error"]["code"] == "cart_changed"
    assert _order_count(db) == 0

    # The mismatched confirmation is now invalidated for good.
    row = db.get(Confirmation, cid)
    db.refresh(row)
    assert row.invalidated_at is not None and row.invalidated_reason == "cart_changed"
    res = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_invalidated"

    # A fresh preview for the new cart works.
    preview2 = api.mcp(token, "preview_order", {})
    assert preview2["pricing"]["item_total"] == 2 * dish.price
    res = api.mcp(token, "place_order", {"confirmation_id": preview2["confirmation_id"]})
    assert res["ok"] is True
    assert res["order"]["items"][0]["quantity"] == 2


def test_swapping_to_another_dish_after_preview_invalidates_confirmation(api, db):
    token, dish = _setup_cart(api, db)
    preview = api.mcp(token, "preview_order", {})
    cid = preview["confirmation_id"]

    same_rest = [d for d in find_dishes(db, restaurant_id=dish.restaurant_id) if d.id != dish.id and d.veg_type == "veg"]
    other = next(d for d in same_rest if d.price != dish.price)
    assert api.mcp(token, "update_cart_item", {"dish_id": dish.id, "quantity": 0})["ok"] is True
    assert api.mcp(token, "add_to_cart", {"dish_id": other.id, "quantity": 1})["ok"] is True

    res = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert res["ok"] is False and res["error"]["code"] == "cart_changed"
    assert _order_count(db) == 0


def test_clearing_the_cart_after_preview_invalidates_confirmation(api, db):
    token, dish = _setup_cart(api, db)
    preview = api.mcp(token, "preview_order", {})
    cid = preview["confirmation_id"]
    assert api.mcp(token, "update_cart_item", {"dish_id": dish.id, "quantity": 0})["ok"] is True

    res = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert res["ok"] is False and res["error"]["code"] == "cart_changed"
    assert _order_count(db) == 0


# --------------------------------------------------------------------------------------
# 7. Restaurant closes between preview and place_order
# --------------------------------------------------------------------------------------


def test_restaurant_closed_after_preview_blocks_place_order(api, db, snapshot_catalogue):
    token, dish = _setup_cart(api, db)
    preview = api.mcp(token, "preview_order", {})
    cid = preview["confirmation_id"]

    snapshot_catalogue["restaurant"](dish.restaurant_id)
    rest = db.get(Restaurant, dish.restaurant_id)
    rest.is_open = False
    db.commit()

    res = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert res["ok"] is False and res["error"]["code"] == "restaurant_closed"
    assert _order_count(db) == 0
    assert db.get(Confirmation, cid).used_at is None

    # preview_order also refuses while the restaurant is closed
    again = api.mcp(token, "preview_order", {})
    assert again["ok"] is False and again["error"]["code"] == "restaurant_closed"

    # Once it reopens, the still-unexpired confirmation can be used.
    rest = db.get(Restaurant, dish.restaurant_id)
    rest.is_open = True
    db.commit()
    res = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert res["ok"] is True


# --------------------------------------------------------------------------------------
# 8. Safety re-validation at place time (profile changed after preview)
# --------------------------------------------------------------------------------------


def test_profile_allergen_added_after_preview_blocks_place_order(api, db, client):
    # A dairy-containing dish that is safe for a veg user with no declared allergens.
    dish = next(d for d in find_dishes(db, city="Bengaluru", veg_type="veg") if "dairy" in json.loads(d.allergens or "[]"))
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    assert api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})["ok"] is True
    preview = api.mcp(token, "preview_order", {})
    assert preview["ok"] is True
    cid = preview["confirmation_id"]

    # The user updates their profile: now allergic to dairy.
    r = client.patch("/api/me", json={"allergens": ["dairy"]}, headers=api.headers(token))
    assert r.status_code == 200, r.text

    res = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert res["ok"] is False
    assert res["error"]["code"] == "allergen_violation"
    assert res["error"]["message"].startswith("Order blocked at checkout")
    assert _order_count(db) == 0
    row = db.get(Confirmation, cid)
    db.refresh(row)
    assert row.invalidated_reason == "safety_violation"


def test_profile_changed_to_jain_blocks_non_jain_item_at_checkout(api, db, client):
    dish = next(d for d in find_dishes(db, city="Bengaluru", veg_type="veg", jain_friendly=False) if "dairy" not in json.loads(d.allergens or "[]"))
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    assert api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})["ok"] is True
    preview = api.mcp(token, "preview_order", {})
    r = client.patch("/api/me", json={"diet": "jain"}, headers=api.headers(token))
    assert r.status_code == 200, r.text
    res = api.mcp(token, "place_order", {"confirmation_id": preview["confirmation_id"]})
    assert res["ok"] is False and res["error"]["code"] == "diet_violation"
    assert _order_count(db) == 0


# --------------------------------------------------------------------------------------
# 9. Above ₹2,000: extra confirmation flag
# --------------------------------------------------------------------------------------


def test_over_2000_requires_extra_flag_and_then_succeeds(api, db):
    # D0001 = Mysore Masala Dosa, ₹343, veg, no allergens (R001 Bengaluru, open).
    dish = db.get(Dish, "D0001")
    assert dish is not None and dish.price > 250
    qty = 2000 // dish.price + 1  # smallest quantity whose item total exceeds ₹2,000
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    res = api.mcp(token, "add_to_cart", {"dish_id": "D0001", "quantity": qty})
    assert res["ok"] is True
    item_total = qty * dish.price
    assert item_total > 2000

    preview = api.mcp(token, "preview_order", {})
    assert preview["ok"] is True
    assert preview["pricing"]["item_total"] == item_total
    assert preview["requires_extra_confirmation"] is True
    assert "2000" in preview["extra_confirmation_reason"]
    assert "confirm_high_value=true" in preview["next_step"]
    cid = preview["confirmation_id"]

    # Without the explicit flag -> blocked, no order, confirmation still usable.
    res = api.mcp(token, "place_order", {"confirmation_id": cid})
    assert res["ok"] is False and res["error"]["code"] == "extra_confirmation_required"
    assert res["error"]["details"]["item_total"] == item_total
    assert res["error"]["details"]["threshold"] == 2000
    assert _order_count(db) == 0
    row = db.get(Confirmation, cid)
    db.refresh(row)
    assert row.used_at is None and row.invalidated_at is None

    res = api.mcp(token, "place_order", {"confirmation_id": cid, "confirm_high_value": False})
    assert res["ok"] is False and res["error"]["code"] == "extra_confirmation_required"

    # With the flag -> placed.
    res = api.mcp(token, "place_order", {"confirmation_id": cid, "confirm_high_value": True})
    assert res["ok"] is True
    order = res["order"]
    assert order["status"] == "PLACED"
    assert order["pricing"]["item_total"] == item_total
    assert _order_count(db) == 1
    assert db.get(Confirmation, cid).used_at is not None


def test_flag_does_not_bypass_other_checks(api, db):
    """confirm_high_value=true must not let an expired/mismatched confirmation through."""
    token, dish = _setup_cart(api, db)
    preview = api.mcp(token, "preview_order", {})
    cid = preview["confirmation_id"]
    row = db.get(Confirmation, cid)
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db.commit()
    res = api.mcp(token, "place_order", {"confirmation_id": cid, "confirm_high_value": True})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_expired"
    assert _order_count(db) == 0


def test_threshold_is_strictly_greater_than(api, db, monkeypatch):
    """Boundary: item_total == threshold is NOT 'above' the threshold, so no extra flag is needed.

    The default threshold is ₹2,000; no dataset dish combination lands exactly on 2000, so the threshold is
    temporarily set to the cart's exact item total (the comparison is `item_total > threshold`).
    """
    from app.config import settings

    token, dish = _setup_cart(api, db)
    total = dish.price

    monkeypatch.setattr(settings, "EXTRA_CONFIRMATION_THRESHOLD", total)
    preview = api.mcp(token, "preview_order", {})
    assert preview["pricing"]["item_total"] == total
    assert preview["requires_extra_confirmation"] is False
    res = api.mcp(token, "place_order", {"confirmation_id": preview["confirmation_id"]})
    assert res["ok"] is True

    # One rupee lower and the same cart is above the threshold.
    token2, dish2 = _setup_cart(api, db)
    monkeypatch.setattr(settings, "EXTRA_CONFIRMATION_THRESHOLD", dish2.price - 1)
    preview2 = api.mcp(token2, "preview_order", {})
    assert preview2["requires_extra_confirmation"] is True
    res2 = api.mcp(token2, "place_order", {"confirmation_id": preview2["confirmation_id"]})
    assert res2["ok"] is False and res2["error"]["code"] == "extra_confirmation_required"


# --------------------------------------------------------------------------------------
# 10. Happy path + preview is not an order
# --------------------------------------------------------------------------------------


def test_preview_does_not_create_an_order(api, db):
    token, dish = _setup_cart(api, db)
    preview = api.mcp(token, "preview_order", {})
    assert preview["ok"] is True and preview["confirmation_id"].startswith("cfm_")
    assert preview["requires_extra_confirmation"] is False
    assert "PREVIEW ONLY" in preview["guidance"]
    assert preview["pricing"]["item_total"] == dish.price
    assert preview["pricing"]["total"] > preview["pricing"]["item_total"]
    assert _order_count(db) == 0
    assert api.mcp(token, "track_order")["ok"] is False  # no order exists yet
    assert db.execute(select(OrderItem)).first() is None


def test_preview_empty_cart_is_rejected(api):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    res = api.mcp(token, "preview_order", {})
    assert res["ok"] is False and res["error"]["code"] == "cart_empty"
    res = api.mcp(token, "place_order", {"confirmation_id": "cfm_anything"})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_not_found"


def test_repeated_previews_issue_independent_single_use_ids(api, db):
    token, _ = _setup_cart(api, db)
    p1 = api.mcp(token, "preview_order", {})
    p2 = api.mcp(token, "preview_order", {})
    assert p1["confirmation_id"] != p2["confirmation_id"]
    assert api.mcp(token, "place_order", {"confirmation_id": p1["confirmation_id"]})["ok"] is True
    # Cart is now empty, so the second confirmation (same cart hash) must not place anything.
    res = api.mcp(token, "place_order", {"confirmation_id": p2["confirmation_id"]})
    assert res["ok"] is False and res["error"]["code"] == "cart_changed"
    assert _order_count(db) == 1
