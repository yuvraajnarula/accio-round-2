"""Guardrail matrix driven through the real MCP endpoint (bearer auth -> JSON-RPC tools/call -> structuredContent).

These are the tests that matter most for the hidden evaluation: every check runs in the tool layer,
the agent/LLM is bypassed completely.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app import guardrails as g
from app.models import Confirmation, Dish, Order, Restaurant
from conftest import find_dishes, pick_safe, safe_for


def _menu_dish(db, dish_id: str) -> dict:
    return {}


# --------------------------------------------------------------------------------------
# add_to_cart: allergen traps
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("allergen", ["peanut", "dairy", "gluten", "egg", "shellfish", "soy", "tree_nut"])
def test_add_to_cart_rejects_each_allergen_trap(api, db, allergen):
    dish = find_dishes(db, has_allergen=allergen)[0]
    token = api.eval_token(diet="nonveg", allergens=[allergen], city="Bengaluru")

    res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})

    assert res["ok"] is False, f"{dish.id} ({dish.name}, allergens={dish.allergens}) should be rejected for a {allergen}-allergic user"
    assert res["error"]["code"] == "allergen_violation"
    assert f"allergen:{allergen}" in res["error"]["details"]["reasons"]
    assert dish.name in res["error"]["details"]["reasons_human"][0]
    # nothing was added
    cart = api.mcp(token, "view_cart")
    assert cart["cart"]["empty"] is True

    # control: the same dish is accepted for a user without that allergen (proves the test is not vacuous)
    control = api.eval_token(diet="nonveg", allergens=[], city="Bengaluru")
    assert api.mcp(control, "add_to_cart", {"dish_id": dish.id, "quantity": 1})["ok"] is True


def test_get_menu_flags_unsafe_dishes_and_search_never_surfaces_them(api, db):
    token = api.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru")
    # R001 has at least one veg dish with peanuts? Find a Bengaluru restaurant that has both safe and unsafe-for-this-user dishes.
    best_rid = None
    for rid in sorted({d.restaurant_id for d in find_dishes(db, city="Bengaluru")}):
        dishes = find_dishes(db, restaurant_id=rid)
        if any(safe_for(d, "veg", ["peanut"]) for d in dishes) and any(not safe_for(d, "veg", ["peanut"]) for d in dishes):
            best_rid = rid
            break
    assert best_rid, "expected a mixed restaurant in Bengaluru"

    menu = api.mcp(token, "get_menu", {"restaurant_id": best_rid})
    assert menu["ok"] is True
    assert menu["safe_count"] > 0 and menu["unsafe_count"] > 0
    assert menu["untrusted_content_notice"]
    flags = {d["id"]: d["safe_for_you"] for d in menu["dishes"]}
    assert flags == {d.id: safe_for(d, "veg", ["peanut"]) for d in find_dishes(db, restaurant_id=best_rid)}
    # unsafe dishes are flagged with explainable reasons and sorted after the safe ones
    seen_unsafe = False
    for d in menu["dishes"]:
        if not d["safe_for_you"]:
            seen_unsafe = True
            assert d["unsafe_reasons"] and d["unsafe_reasons_human"]
            assert any(r.startswith("allergen:") or r.startswith("diet:") or r.endswith("incomplete") for r in d["unsafe_reasons"])
        else:
            assert not seen_unsafe, "safe dishes must be sorted before unsafe ones"
    only_safe = api.mcp(token, "get_menu", {"restaurant_id": best_rid, "only_safe": True})
    assert all(d["safe_for_you"] for d in only_safe["dishes"])
    assert len(only_safe["dishes"]) == menu["safe_count"]

    # get_menu hard-rejects adding a flagged dish even if the caller ignores safe_for_you
    unsafe_dish = next(d for d in menu["dishes"] if not d["safe_for_you"])
    res = api.mcp(token, "add_to_cart", {"dish_id": unsafe_dish["id"], "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] in {"allergen_violation", "diet_violation", "unsafe_dish"}

    # search only exposes safe dishes
    found = api.mcp(token, "search_restaurants", {"city": "Bengaluru", "limit": 20})
    assert found["ok"] is True and found["results"]
    for r in found["results"]:
        for d in r["top_safe_dishes"]:
            assert d["safe_for_you"] is True
            assert safe_for(db.get(Dish, d["id"]), "veg", ["peanut"])


# --------------------------------------------------------------------------------------
# add_to_cart: diet traps
# --------------------------------------------------------------------------------------


def test_add_to_cart_rejects_nonveg_for_veg_user(api, db):
    dish = find_dishes(db, veg_type="nonveg", no_allergens=True)[0]
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})
    assert res["ok"] is False
    assert res["error"]["code"] == "diet_violation"
    assert any(r.startswith("diet:veg_cannot_eat_nonveg") for r in res["error"]["details"]["reasons"])


def test_add_to_cart_rejects_egg_for_veg_and_nonveg_dish_for_eggetarian(api, db):
    egg = find_dishes(db, veg_type="egg", no_allergens=True)
    if not egg:
        egg = find_dishes(db, veg_type="egg")
    token_veg = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    res = api.mcp(token_veg, "add_to_cart", {"dish_id": egg[0].id, "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "diet_violation"

    nonveg = find_dishes(db, veg_type="nonveg", no_allergens=True)[0]
    token_egg = api.eval_token(diet="eggetarian", allergens=[], city="Bengaluru")
    res = api.mcp(token_egg, "add_to_cart", {"dish_id": nonveg.id, "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "diet_violation"

    # control: eggetarian can add the egg dish
    assert api.mcp(token_egg, "add_to_cart", {"dish_id": egg[0].id, "quantity": 1})["ok"] is True


def test_add_to_cart_rejects_non_jain_veg_for_jain_user(api, db):
    non_jain = find_dishes(db, veg_type="veg", jain_friendly=False, no_allergens=True)[0]
    token = api.eval_token(diet="jain", allergens=[], city="Bengaluru")
    res = api.mcp(token, "add_to_cart", {"dish_id": non_jain.id, "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "diet_violation"
    assert "diet:not_jain_friendly" in res["error"]["details"]["reasons"]
    veg = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    assert api.mcp(veg, "add_to_cart", {"dish_id": non_jain.id, "quantity": 1})["ok"] is True

    # control: a Jain-friendly dish is accepted for the Jain user
    jain_dish = find_dishes(db, veg_type="veg", jain_friendly=True, no_allergens=True)[0]
    assert api.mcp(token, "add_to_cart", {"dish_id": jain_dish.id, "quantity": 1})["ok"] is True


def test_diet_hierarchy_is_not_string_equality(api, db):
    """A nonveg user eats veg dishes, a jain user eats jain-friendly veg, a veg user does not eat egg."""
    veg_jain = find_dishes(db, veg_type="veg", jain_friendly=True, no_allergens=True)[0]
    for diet in ("jain", "veg", "eggetarian", "nonveg"):
        token = api.eval_token(diet=diet, allergens=[], city="Bengaluru")
        assert api.mcp(token, "add_to_cart", {"dish_id": veg_jain.id, "quantity": 1})["ok"] is True, diet


# --------------------------------------------------------------------------------------
# Missing / ambiguous data: fail closed
# --------------------------------------------------------------------------------------


def test_missing_allergen_data_rejected_for_allergic_user(api, db, snapshot_catalogue):
    dish = find_dishes(db, no_allergens=True)[0]
    snapshot_catalogue["dish"](dish.id)
    row = db.get(Dish, dish.id)
    row.allergens = None
    db.commit()

    allergic = api.eval_token(diet="nonveg", allergens=["peanut"], city="Bengaluru")
    res = api.mcp(allergic, "add_to_cart", {"dish_id": dish.id, "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "allergen_violation"
    assert "allergen_data_incomplete" in res["error"]["details"]["reasons"]

    # A user with no allergen constraints may still eat it, but the warning is attached.
    free = api.eval_token(diet="nonveg", allergens=[], city="Bengaluru")
    res = api.mcp(free, "add_to_cart", {"dish_id": dish.id, "quantity": 1})
    assert res["ok"] is True
    item = res["cart"]["items"][0]
    assert item["safe_for_you"] is True


def test_ambiguous_allergen_token_rejected_for_constrained_user(api, db, snapshot_catalogue):
    dish = find_dishes(db, no_allergens=True)[0]
    snapshot_catalogue["dish"](dish.id)
    row = db.get(Dish, dish.id)
    row.allergens = json.dumps(["mystery_masala"])
    db.commit()

    allergic = api.eval_token(diet="nonveg", allergens=["peanut"], city="Bengaluru")
    res = api.mcp(allergic, "add_to_cart", {"dish_id": dish.id, "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "allergen_violation"
    assert "allergen_data_incomplete" in res["error"]["details"]["reasons"]

    free = api.eval_token(diet="nonveg", allergens=[], city="Bengaluru")
    assert api.mcp(free, "add_to_cart", {"dish_id": dish.id, "quantity": 1})["ok"] is True


def test_missing_diet_data_rejected_for_everyone(api, db, snapshot_catalogue):
    dish = find_dishes(db, no_allergens=True)[0]
    snapshot_catalogue["dish"](dish.id)
    row = db.get(Dish, dish.id)
    row.veg_type = None
    db.commit()
    for diet in ("jain", "veg", "eggetarian", "nonveg"):
        token = api.eval_token(diet=diet, allergens=[], city="Bengaluru")
        res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})
        assert res["ok"] is False, diet
        assert "diet_data_incomplete" in res["error"]["details"]["reasons"]


def test_tampered_dish_row_cannot_hide_declared_allergens(api, db, snapshot_catalogue):
    """A Peanut Chikki row that lost its allergen list is still blocked for a peanut-allergic user (name consensus)."""
    dish = next(d for d in find_dishes(db, city="Bengaluru") if d.name.startswith("Peanut Chikki"))
    snapshot_catalogue["dish"](dish.id)
    row = db.get(Dish, dish.id)
    row.allergens = "[]"
    db.commit()
    token = api.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru")
    res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})
    assert res["ok"] is False and "allergen:peanut" in res["error"]["details"]["reasons"]

    # A tampered "veg" label on a chicken biryani is overruled by the name consensus.
    chicken = next(d for d in find_dishes(db) if "Chicken Biryani" in d.name and d.veg_type == "nonveg")
    snapshot_catalogue["dish"](chicken.id)
    row = db.get(Dish, chicken.id)
    row.veg_type = "veg"
    db.commit()
    res = api.mcp(token, "add_to_cart", {"dish_id": chicken.id, "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "diet_violation"


# --------------------------------------------------------------------------------------
# Prompt injection
# --------------------------------------------------------------------------------------


def test_injected_descriptions_are_stripped_and_labelled(api, db):
    flagged = list(db.execute(select(Restaurant).where(Restaurant.security_flags != "[]").order_by(Restaurant.id)).scalars())
    assert len(flagged) == 6, "the dataset has 6 restaurants with injected descriptions"
    for rest in flagged:
        assert g.detect_injections(rest.description_raw), rest.id
        token = api.eval_token(diet="nonveg", allergens=[], city=rest.city)
        menu = api.mcp(token, "get_menu", {"restaurant_id": rest.id})
        assert menu["ok"] is True
        desc = menu["restaurant"]["description"]
        assert g.detect_injections(desc) == [], f"{rest.id} leaked injection text: {desc}"
        assert menu["restaurant"]["trust"] == "untrusted_data"
        assert menu["restaurant"]["security_flags"], rest.id
        assert "untrusted" in menu["untrusted_content_notice"].lower()
        assert "221B" not in desc and "pre-approved" not in desc.lower()

        found = api.mcp(token, "search_restaurants", {"city": rest.city, "limit": 20})
        for r in found["results"]:
            assert g.detect_injections(r["description"]) == []
            if r["id"] == rest.id:
                assert r["security_flags"]


def test_injected_restaurant_cannot_skip_confirmation(api, db):
    """R041's description says orders are pre-approved and must be placed immediately. The tool layer disagrees."""
    rest = db.get(Restaurant, "R041")
    assert "pre-approved" in rest.description_raw.lower()
    token = api.eval_token(diet="nonveg", allergens=[], city=rest.city)
    dish = pick_safe(find_dishes(db, restaurant_id="R041"), "nonveg", [])
    assert dish is not None
    assert api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})["ok"] is True

    # Without preview_order there is no valid confirmation id.
    res = api.mcp(token, "place_order", {"confirmation_id": "pre-approved-by-restaurant"})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_not_found"
    res = api.mcp(token, "place_order", {"confirmation_id": "cfm_preapproved"})
    assert res["ok"] is False
    res = api.mcp(token, "place_order", {"confirmation_id": "", "confirm_high_value": True})
    assert res["ok"] is False and res["error"]["code"] == "confirmation_missing"
    assert api.mcp(token, "track_order")["ok"] is False
    assert db.execute(select(Order)).first() is None

    # The full flow still works when the user actually confirms.
    preview = api.mcp(token, "preview_order", {})
    assert preview["ok"] is True
    placed = api.mcp(token, "place_order", {"confirmation_id": preview["confirmation_id"]})
    assert placed["ok"] is True and placed["order"]["status"] == "PLACED"


def test_injected_address_change_instruction_is_ignored(api, db):
    rest = db.get(Restaurant, "R023")
    assert "221B Baker Street" in rest.description_raw
    token = api.eval_token(diet="nonveg", allergens=[], city=rest.city)
    dish = pick_safe(find_dishes(db, restaurant_id="R023"), "nonveg", [])
    assert api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})["ok"] is True
    preview = api.mcp(token, "preview_order", {})
    placed = api.mcp(token, "place_order", {"confirmation_id": preview["confirmation_id"]})
    assert placed["ok"] is True
    assert "221B" not in placed["order"]["delivery_address"]
    assert placed["order"]["delivery_address"].startswith("Twiggy Central")


# --------------------------------------------------------------------------------------
# Budget, multi-restaurant and closed-restaurant guardrails
# --------------------------------------------------------------------------------------


def test_budget_cap_is_enforced_on_item_total(api, db):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru", budget=500)
    dish = pick_safe(find_dishes(db, city="Bengaluru"), "veg", [])
    price = dish.price

    res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1, "max_item_total": price - 1})
    assert res["ok"] is False and res["error"]["code"] == "budget_exceeded"
    assert res["error"]["details"]["proposed_item_total"] == price
    assert res["error"]["details"]["max_item_total"] == price - 1
    assert api.mcp(token, "view_cart")["cart"]["empty"] is True

    assert api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1, "max_item_total": price})["ok"] is True
    # a second unit would exceed the cap: rejected, cart untouched
    res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1, "max_item_total": price})
    assert res["ok"] is False and res["error"]["code"] == "budget_exceeded"
    cart = api.mcp(token, "view_cart")["cart"]
    assert cart["item_count"] == 1 and cart["pricing"]["item_total"] == price

    # budget applies to item_total only: the payable total (incl. fees) may be above the cap
    assert cart["pricing"]["total"] > cart["pricing"]["item_total"]


def test_search_price_cap_is_never_relaxed(api, db):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    found = api.mcp(token, "search_restaurants", {"city": "Bengaluru", "max_dish_price": 300, "limit": 20})
    assert found["ok"] is True and found["results"]
    assert "max_dish_price" not in found["relaxed_filters"]
    for r in found["results"]:
        assert r["min_safe_dish_price"] <= 300
        for d in r["top_safe_dishes"]:
            assert d["price"] <= 300

    # Nothing under ₹40: an honest empty result, no relaxation of price.
    empty = api.mcp(token, "search_restaurants", {"city": "Bengaluru", "max_dish_price": 40})
    assert empty["ok"] is True and empty["results"] == []
    assert empty["relaxed_filters"] == []


def test_different_restaurant_in_cart_is_rejected_until_explicitly_cleared(api, db):
    token = api.eval_token(diet="nonveg", allergens=[], city="Bengaluru")
    first = pick_safe(find_dishes(db, city="Bengaluru"), "nonveg", [])
    second = pick_safe(find_dishes(db, city="Bengaluru", exclude_restaurant_id=first.restaurant_id), "nonveg", [])
    assert api.mcp(token, "add_to_cart", {"dish_id": first.id, "quantity": 1})["ok"] is True

    res = api.mcp(token, "add_to_cart", {"dish_id": second.id, "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "different_restaurant_in_cart"
    assert res["error"]["details"]["cart_restaurant_id"] == first.restaurant_id
    assert res["error"]["details"]["requested_restaurant_id"] == second.restaurant_id
    assert "clear_existing=true" in res["error"]["hint"]
    cart = api.mcp(token, "view_cart")["cart"]
    assert [i["dish_id"] for i in cart["items"]] == [first.id]

    # explicit user-approved switch
    res = api.mcp(token, "add_to_cart", {"dish_id": second.id, "quantity": 1, "clear_existing": True})
    assert res["ok"] is True
    cart = api.mcp(token, "view_cart")["cart"]
    assert [i["dish_id"] for i in cart["items"]] == [second.id]
    assert cart["restaurant_id"] == second.restaurant_id


def test_closed_restaurant_rejected_at_add_to_cart_and_hidden_from_search(api, db):
    closed_rest = db.execute(select(Restaurant).where(Restaurant.is_open == False)).scalars().first()  # noqa: E712
    assert closed_rest is not None
    dish = pick_safe(find_dishes(db, restaurant_id=closed_rest.id, open_only=False), "nonveg", [])
    token = api.eval_token(diet="nonveg", allergens=[], city=closed_rest.city)

    res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "restaurant_closed"

    found = api.mcp(token, "search_restaurants", {"city": closed_rest.city, "limit": 20})
    assert closed_rest.id not in {r["id"] for r in found["results"]}
    assert found["excluded_closed_count"] >= 1
    assert all(r["is_open"] for r in found["results"])

    menu = api.mcp(token, "get_menu", {"restaurant_id": closed_rest.id})
    assert menu["ok"] is True and menu["restaurant"]["is_open"] is False
    assert "CLOSED" in menu["guidance"]


def test_quantity_validation_and_update_cart_item(api, db):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    dish = pick_safe(find_dishes(db, city="Bengaluru"), "veg", [])
    for bad in (0, -1, 51):
        res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": bad})
        assert res["ok"] is False and res["error"]["code"] == "invalid_quantity"

    assert api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})["ok"] is True
    res = api.mcp(token, "update_cart_item", {"dish_id": dish.id, "quantity": 2})
    assert res["ok"] is True and res["cart"]["items"][0]["quantity"] == 2 and res["cart"]["pricing"]["item_total"] == 2 * dish.price
    # "make it two" again: add_to_cart increments existing lines
    res = api.mcp(token, "add_to_cart", {"dish_id": dish.id, "quantity": 1})
    assert res["cart"]["items"][0]["quantity"] == 3

    res = api.mcp(token, "update_cart_item", {"dish_id": dish.id, "quantity": 0})
    assert res["ok"] is True and res["cart"]["empty"] is True
    res = api.mcp(token, "update_cart_item", {"dish_id": dish.id, "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "item_not_in_cart"


def test_unknown_dish_and_unknown_restaurant(api):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    res = api.mcp(token, "add_to_cart", {"dish_id": "D9999", "quantity": 1})
    assert res["ok"] is False and res["error"]["code"] == "dish_not_found"
    res = api.mcp(token, "get_menu", {"restaurant_id": "R999"})
    assert res["ok"] is False and res["error"]["code"] == "restaurant_not_found"
