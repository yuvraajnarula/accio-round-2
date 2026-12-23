"""REST commerce API + auth + the /api/eval/token test hook.

Every endpoint returns the same typed objects as the MCP tools. Auth is a bearer JWT in the
Authorization header; resources that do not belong to the caller are reported as not found.
"""
from __future__ import annotations

import json
import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import commerce
from . import guardrails as g
from .config import settings
from .db import get_db
from .models import Order, User, utcnow
from .schemas import (
    CartItemRequest,
    CartItemUpdate,
    EvalTokenRequest,
    LoginRequest,
    PlaceOrderRequest,
    PreviewRequest,
    ProfileUpdate,
    SignupRequest,
)
from .security import TokenError, create_token, decode_token, hash_password, verify_password

router = APIRouter(prefix="/api")
_bearer = HTTPBearer(auto_error=False, description="Bearer token from /api/auth/login, /api/auth/signup or /api/eval/token")


# --------------------------------------------------------------------------------------
# Auth dependencies
# --------------------------------------------------------------------------------------


def _unauthorized(message: str = "Missing or invalid bearer token") -> HTTPException:
    return HTTPException(status_code=401, detail=message, headers={"WWW-Authenticate": "Bearer"})


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if creds is None or creds.scheme.lower() != "bearer" or not creds.credentials:
        raise _unauthorized()
    try:
        user_id = decode_token(creds.credentials)
    except TokenError as exc:
        raise _unauthorized(f"Invalid token: {exc}") from exc
    user = db.get(User, user_id)
    if user is None:
        raise _unauthorized("User for this token no longer exists")
    return user


def _public_user(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "diet": user.diet,
        "allergens": commerce._user_allergens(user),
        "city": user.city,
        "address": user.address,
        "lat": user.lat,
        "lng": user.lng,
        "budget": user.budget,
        "is_eval": user.is_eval,
    }


def _apply_profile_fields(user: User, *, diet: Any = None, allergens: Any = None, city: Any = None, address: Any = None, lat: Any = None, lng: Any = None, budget: Any = None, name: Any = None) -> None:
    """Validate and set profile fields. Raises HTTPException(422) with a clear message."""
    if diet is not None:
        try:
            user.diet = g.normalize_diet(diet)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if allergens is not None:
        if not isinstance(allergens, list) or not all(isinstance(a, str) for a in allergens):
            raise HTTPException(status_code=422, detail="allergens must be a list of strings")
        user.allergens = json.dumps(g.normalize_allergens(allergens))
    if city is not None:
        resolved = commerce.resolve_city(city)
        if resolved is None:
            raise HTTPException(status_code=422, detail=f"Unsupported city '{city}'. Supported: {', '.join(commerce.CITY_CENTERS)}")
        if resolved != user.city:
            centre = commerce.city_center(resolved)
            user.city = resolved
            user.lat, user.lng = float(centre["lat"]), float(centre["lng"])
            user.address = centre["address"]
    if address is not None:
        user.address = str(address)[:255]
    if lat is not None:
        user.lat = float(lat)
    if lng is not None:
        user.lng = float(lng)
    if lat is not None or lng is not None:
        if not address:
            user.address = user.address or commerce.city_center(user.city)["address"]
    if budget is not None:
        try:
            budget_int = int(budget)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="budget must be an integer (INR)") from exc
        if budget_int < 1 or budget_int > 1_000_000:
            raise HTTPException(status_code=422, detail="budget must be between 1 and 1,000,000 INR")
        user.budget = budget_int
    if name is not None:
        user.name = str(name)[:120]


# --------------------------------------------------------------------------------------
# Auth endpoints
# --------------------------------------------------------------------------------------


@router.post("/auth/signup")
def signup(body: SignupRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    email = body.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1] or len(email) > 250:
        raise HTTPException(status_code=422, detail="A valid email is required")
    if len(body.password) < 6:
        raise HTTPException(status_code=422, detail="Password must be at least 6 characters")
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    centre = commerce.city_center(commerce.resolve_city(body.city) or "") if commerce.resolve_city(body.city) else None
    if commerce.resolve_city(body.city) is None:
        raise HTTPException(status_code=422, detail=f"Unsupported city '{body.city}'. Supported: {', '.join(commerce.CITY_CENTERS)}")

    user = User(email=email, password_hash=hash_password(body.password), name=body.name or email.split("@")[0])
    _apply_profile_fields(
        user,
        diet=body.diet,
        allergens=body.allergens,
        city=body.city,
        address=body.address or (centre or {}).get("address"),
        lat=body.lat if body.lat is not None else (centre or {}).get("lat"),
        lng=body.lng if body.lng is not None else (centre or {}).get("lng"),
        budget=body.budget,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"token": create_token(user.id), "token_type": "Bearer", "user": _public_user(user)}


@router.post("/auth/login")
def login(body: LoginRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    email = body.email.strip().lower()
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return {"token": create_token(user.id), "token_type": "Bearer", "user": _public_user(user)}


@router.post("/eval/token")
def eval_token(body: EvalTokenRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Create a FRESH user with the requested profile and return a bearer token usable on /mcp and /api/*.

    Contract: POST /api/eval/token {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    -> {"token": "..."}. Extra response fields are informational.
    """
    resolved_city = commerce.resolve_city(body.city)
    if resolved_city is None:
        raise HTTPException(status_code=422, detail=f"Unsupported city '{body.city}'. Supported: {', '.join(commerce.CITY_CENTERS)}")
    centre = commerce.city_center(resolved_city)

    user = User(email=f"eval-{secrets.token_hex(8)}@eval.twiggy.local", password_hash=None, name=body.name or "Eval User", is_eval=True)
    _apply_profile_fields(
        user,
        diet=body.diet,
        allergens=body.allergens,
        city=resolved_city,
        address=body.address or (centre["address"] if body.lat is None and body.lng is None else f"Custom location, {resolved_city}"),
        lat=body.lat if body.lat is not None else centre["lat"],
        lng=body.lng if body.lng is not None else centre["lng"],
        budget=body.budget,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {
        "token": create_token(user.id),
        "token_type": "Bearer",
        "user_id": user.id,
        "profile": {"diet": user.diet, "allergens": commerce._user_allergens(user), "city": user.city, "address": user.address, "lat": user.lat, "lng": user.lng, "budget": user.budget},
        "mcp_url": "/mcp",
        "expires_in_days": settings.JWT_TTL_DAYS,
    }


# --------------------------------------------------------------------------------------
# Profile
# --------------------------------------------------------------------------------------


@router.get("/me")
def get_me(user: User = Depends(get_current_user)) -> dict[str, Any]:
    return {"user": _public_user(user)}


@router.patch("/me")
def patch_me(body: ProfileUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    _apply_profile_fields(
        user,
        diet=body.diet,
        allergens=body.allergens,
        city=body.city,
        address=body.address,
        lat=body.lat,
        lng=body.lng,
        budget=body.budget,
        name=body.name,
    )
    db.commit()
    db.refresh(user)
    return {"user": _public_user(user)}


@router.get("/profile")
def get_profile_alias(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.get_profile(user, db)


# --------------------------------------------------------------------------------------
# Catalogue
# --------------------------------------------------------------------------------------


@router.get("/restaurants")
def api_search_restaurants(
    q: str | None = Query(default=None, description="Free-text query"),
    cuisine: str | None = None,
    city: str | None = None,
    max_dish_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    sort_by: str = "best",
    limit: int = 6,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return commerce.search_restaurants(
        db, user, query=q, cuisine=cuisine, city=city, max_dish_price=max_dish_price,
        min_rating=min_rating, max_eta_minutes=max_eta_minutes, sort_by=sort_by, limit=limit,
    )


@router.get("/restaurants/{restaurant_id}/menu")
def api_get_menu(
    restaurant_id: str,
    max_price: int | None = None,
    only_safe: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return commerce.get_menu(db, user, restaurant_id, max_price=max_price, only_safe=only_safe)


# --------------------------------------------------------------------------------------
# Cart
# --------------------------------------------------------------------------------------

_STATUS_BY_CODE = {
    "restaurant_not_found": 404,
    "dish_not_found": 404,
    "order_not_found": 404,
    "no_orders": 404,
    "item_not_in_cart": 404,
    "confirmation_not_found": 404,
    "unknown_city": 422,
    "no_such_cuisine": 422,
    "invalid_filter": 422,
    "invalid_quantity": 422,
    "cart_empty": 409,
}


def _result_response(result):
    if result.ok:
        return result
    code = getattr(getattr(result, "error", None), "code", "")
    return JSONResponse(status_code=_STATUS_BY_CODE.get(code, 409), content=result.model_dump(mode="json"))


@router.get("/cart")
def api_view_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.view_cart(db, user)


@router.post("/cart/items")
def api_add_to_cart(body: CartItemRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    res = commerce.add_to_cart(db, user, body.dish_id, body.quantity, max_item_total=body.max_item_total, clear_existing=body.clear_existing)
    return _result_response(res)


@router.patch("/cart/items/{dish_id}")
def api_update_cart_item(dish_id: str, body: CartItemUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _result_response(commerce.update_cart_item(db, user, dish_id, body.quantity))


@router.delete("/cart/items/{dish_id}")
def api_delete_cart_item(dish_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _result_response(commerce.update_cart_item(db, user, dish_id, 0))


@router.delete("/cart")
def api_clear_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    cart = commerce.get_cart(db, user)
    if cart is not None:
        for item in commerce.cart_items(db, cart):
            db.delete(item)
        cart.restaurant_id = None
        cart.updated_at = utcnow()
        db.commit()
    return commerce.view_cart(db, user)


@router.post("/cart/preview")
def api_preview_order(body: PreviewRequest | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _result_response(commerce.preview_order(db, user, max_item_total=body.max_item_total if body else None))


# --------------------------------------------------------------------------------------
# Orders
# --------------------------------------------------------------------------------------


@router.post("/orders")
def api_place_order(body: PlaceOrderRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _result_response(commerce.place_order(db, user, body.confirmation_id, confirm_high_value=body.confirm_high_value))


@router.get("/orders")
def api_list_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    orders = list(db.execute(select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc())).scalars())
    out = [commerce._order_out(db, o).model_dump(mode="json") for o in orders]
    return {"ok": True, "count": len(out), "orders": out}


@router.get("/orders/{order_id}")
def api_track_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _result_response(commerce.track_order(db, user, order_id))


@router.post("/orders/{order_id}/cancel")
def api_cancel_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _result_response(commerce.cancel_order(db, user, order_id))
