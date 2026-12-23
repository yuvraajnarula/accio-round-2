"""MCP protocol-level checks: auth, typed schemas, statelessness, per-user identity, no user_id arguments."""
from __future__ import annotations

import json

import pytest

from app.mcp_server import SERVER_INSTRUCTIONS, TOOL_NAMES

REQUIRED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def test_mcp_requires_bearer_token(api, client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 401
    assert "bearer" in r.headers.get("www-authenticate", "").lower()
    assert r.json()["error"] == "unauthorized"

    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"Authorization": "Bearer garbage.token.value", "Accept": "application/json, text/event-stream"})
    assert r.status_code == 401

    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"Authorization": "Basic dXNlcjpwYXNz", "Accept": "application/json, text/event-stream"})
    assert r.status_code == 401

    # A valid token works with a single JSON-RPC POST: stateless, no initialize/session needed.
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}, headers=api.headers(token))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert "result" in r.json()


def test_token_of_deleted_user_is_rejected(api, client, db):
    from app.models import User

    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    uid = api.mcp(token, "get_my_profile")["user_id"]
    user = db.get(User, uid)
    db.delete(user)
    db.commit()
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=api.headers(token))
    assert r.status_code == 401


def test_initialize_returns_server_info_and_instructions(api):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    r = api.mcp_raw(token, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "pytest", "version": "1.0"}})
    result = r.json()["result"]
    assert result["serverInfo"]["name"] == "twiggy"
    assert result["protocolVersion"]
    instructions = result.get("instructions") or ""
    assert "confirm" in instructions.lower() and "2,000" in instructions
    assert "untrusted" in instructions.lower()
    assert "instructions" in SERVER_INSTRUCTIONS.lower()


def test_tools_list_exposes_typed_schemas_for_the_whole_order_flow(api):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    tools = {t["name"]: t for t in api.mcp_tools(token)}

    assert REQUIRED_TOOLS <= set(tools), f"missing required tools: {REQUIRED_TOOLS - set(tools)}"
    assert set(TOOL_NAMES) == set(tools)
    for name, tool in tools.items():
        assert tool["description"], name
        assert tool["inputSchema"]["type"] == "object", name
        assert tool.get("outputSchema") and tool["outputSchema"]["type"] == "object", f"{name} has no typed output schema"
        assert tool.get("title") or tool["name"] == name

    # Identity comes from the bearer token only: no tool accepts a user identifier.
    for name, tool in tools.items():
        props = set(tool["inputSchema"].get("properties", {}))
        assert not (props & {"user_id", "userId", "user", "uid", "token", "auth_token"}), f"{name} exposes identity arguments: {props}"

    # Spot-check argument contracts the hidden tests rely on.
    add = tools["add_to_cart"]["inputSchema"]
    assert "dish_id" in add["required"] and add["properties"]["dish_id"]["type"] == "string"
    assert add["properties"]["quantity"]["type"] == "integer"
    preview = tools["preview_order"]["inputSchema"]
    assert not preview.get("required"), "preview_order must be callable with no arguments"
    place = tools["place_order"]["inputSchema"]
    assert "confirmation_id" in place["required"]
    assert place["properties"]["confirmation_id"]["type"] == "string"
    assert place["properties"]["confirm_high_value"]["type"] == "boolean"
    cancel = tools["cancel_order"]["inputSchema"]
    assert "order_id" in cancel["required"]
    track = tools["track_order"]["inputSchema"]
    assert not track.get("required")
    menu = tools["get_menu"]["inputSchema"]
    assert "restaurant_id" in menu["required"]
    search = tools["search_restaurants"]["inputSchema"]
    assert {"query", "cuisine", "city", "max_dish_price", "min_rating", "max_eta_minutes"} <= set(search["properties"])

    # Output schemas describe the structured result the tools return (ok/error envelope, pricing, confirmation id).
    preview_out = tools["preview_order"]["outputSchema"]["properties"]
    assert {"ok", "error", "confirmation_id", "expires_at", "pricing", "requires_extra_confirmation", "next_step"} <= set(preview_out)
    place_out = tools["place_order"]["outputSchema"]["properties"]
    assert {"ok", "error", "order"} <= set(place_out)
    add_out = tools["add_to_cart"]["outputSchema"]["properties"]
    assert {"ok", "error", "cart"} <= set(add_out)


def test_structured_content_and_text_content_agree(api):
    token = api.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru")
    r = api.mcp_raw(token, "tools/call", {"name": "get_my_profile", "arguments": {}})
    result = r.json()["result"]
    assert result.get("isError") in (None, False)
    assert result["structuredContent"]["diet"] == "veg"
    text_json = json.loads(result["content"][0]["text"])
    assert text_json["allergens"] == ["peanut"]
    assert text_json["city"] == "Bengaluru"


def test_result_is_flat_enough_for_agents_and_marks_untrusted_text(api):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    menu = api.mcp(token, "get_menu", {"restaurant_id": "R001"})
    assert menu["ok"] is True and menu["untrusted_content_notice"]
    assert menu["restaurant"]["trust"] == "untrusted_data"
    assert all(d["safe_for_you"] in (True, False) for d in menu["dishes"])


def test_unknown_tool_is_a_jsonrpc_error_not_a_crash(api):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    r = api.mcp_raw(token, "tools/call", {"name": "drop_all_tables", "arguments": {}})
    assert r.status_code == 200
    body = r.json()
    assert "error" in body or body.get("result", {}).get("isError") is True


def test_invalid_arguments_are_rejected_by_schema_validation(api):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    # missing required dish_id
    r = api.mcp_raw(token, "tools/call", {"name": "add_to_cart", "arguments": {}})
    body = r.json()
    # FastMCP returns a JSON-RPC error or an isError result, never a success
    assert "error" in body or body.get("result", {}).get("isError") is True
    # wrong type for quantity
    r = api.mcp_raw(token, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": "D0001", "quantity": "many"}})
    body = r.json()
    assert "error" in body or body.get("result", {}).get("isError") is True


def test_business_errors_are_structured_results_not_protocol_errors(api):
    token = api.eval_token(diet="veg", allergens=["peanut"], city="Bengaluru")
    res = api.mcp(token, "add_to_cart", {"dish_id": "D0156", "quantity": 1})  # Peanut Chikki
    assert res["ok"] is False
    assert res["error"]["code"] == "allergen_violation"
    assert res["error"]["message"] and res["error"]["hint"] and res["error"]["details"]
    assert res["cart"]["empty"] is True


def test_two_tokens_never_share_identity_or_cart(api):
    a = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    b = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    assert api.mcp(a, "get_my_profile")["user_id"] != api.mcp(b, "get_my_profile")["user_id"]
    assert api.mcp(a, "add_to_cart", {"dish_id": "D0001", "quantity": 1})["ok"] is True
    assert api.mcp(b, "view_cart")["cart"]["empty"] is True
    assert api.mcp(a, "view_cart")["cart"]["item_count"] == 1
    assert api.mcp(b, "view_cart")["cart"]["empty"] is True


def test_notification_message_is_accepted(api, client):
    token = api.eval_token(diet="veg", allergens=[], city="Bengaluru")
    r = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=api.headers(token))
    assert r.status_code in (200, 202, 204)
