"""Typed output/input schemas. The MCP server publishes these as tool outputSchemas."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ToolError(BaseModel):
    code: str = Field(description="Stable machine-readable error code.")
    message: str = Field(description="One-sentence explanation the agent can relay to the user.")
    hint: str | None = Field(default=None, description="What the agent should do next.")
    details: dict[str, Any] | None = Field(default=None, description="Extra structured context (ids, amounts, reasons).")


class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    price: int = Field(description="Price in INR (₹) for one unit.")
    veg_type: str | None = Field(description="veg | egg | nonveg, or null if unknown.")
    diet_tags: list[str] = Field(default_factory=list, description="e.g. ['veg', 'jain_friendly', 'eggetarian', 'nonveg']")
    jain_friendly: bool | None = None
    spice_level: int | None = Field(default=None, description="0 (mild) to 5 (very spicy), null if unknown.")
    allergens: list[str] = Field(default_factory=list, description="Declared allergens.")
    prep_minutes: int
    rating: float
    eta_minutes: int = Field(description="prep_minutes + travel time from this restaurant to the user's address + pickup buffer.")
    safe_for_you: bool = Field(description="True only if this dish passes the user's diet and allergen guardrails.")
    unsafe_reasons: list[str] = Field(default_factory=list, description="Machine codes, e.g. 'allergen:peanut', 'diet:veg_cannot_eat_nonveg'.")
    unsafe_reasons_human: list[str] = Field(default_factory=list, description="Plain-language reasons the agent can show the user.")
    warnings: list[str] = Field(default_factory=list)


class RestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int = Field(description="1 (cheapest) to 4.")
    is_open: bool
    eta_minutes: int | None = Field(default=None, description="Fastest deliverable safe dish: prep + travel + pickup buffer.")
    travel_minutes: int | None = None
    distance_km: float | None = None
    min_safe_dish_price: int | None = None
    safe_dish_count: int = Field(default=0, description="Dishes on this menu that pass the user's diet + allergen guardrails.")
    top_safe_dishes: list[DishOut] = Field(default_factory=list)
    description: str = Field(default="", description="Sanitised description (untrusted data).")
    trust: str = Field(default="untrusted_data")
    security_flags: list[str] = Field(default_factory=list, description="Non-empty when prompt-injection text was stripped.")


class SearchRestaurantsResult(BaseModel):
    ok: bool
    error: ToolError | None = None
    city: str | None = None
    applied_filters: dict[str, Any] = Field(default_factory=dict)
    relaxed_filters: list[str] = Field(
        default_factory=list,
        description="Soft filters dropped because strict matching returned nothing (max_eta_minutes, then min_rating). "
                    "Hard constraints (city, cuisine, query, max_dish_price, diet, allergens) are never relaxed.",
    )
    strict_match_count: int = 0
    results: list[RestaurantOut] = Field(default_factory=list)
    total_open_in_city: int = 0
    excluded_closed_count: int = 0
    untrusted_content_notice: str = ""
    guidance: str = ""


class MenuResult(BaseModel):
    ok: bool
    error: ToolError | None = None
    restaurant: RestaurantOut | None = None
    dishes: list[DishOut] = Field(default_factory=list, description="Sorted safe dishes first, then rating.")
    safe_count: int = 0
    unsafe_count: int = 0
    filtered_out_by_price: int = 0
    untrusted_content_notice: str = ""
    guidance: str = ""


class CartItemOut(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str | None = None
    allergens: list[str] = Field(default_factory=list)
    prep_minutes: int = 0
    safe_for_you: bool = True
    unsafe_reasons: list[str] = Field(default_factory=list)
    unsafe_reasons_human: list[str] = Field(default_factory=list)


class PricingOut(BaseModel):
    item_total: int = Field(description="Sum of price × quantity. Budgets ('under ₹300') and the ₹2,000 extra-confirmation rule apply to THIS number.")
    delivery_fee: int = 0
    packaging_fee: int = 0
    taxes: int = Field(default=0, description="5% GST on item_total.")
    total: int = Field(default=0, description="Payable amount = item_total + delivery_fee + packaging_fee + taxes.")
    currency: str = "INR"
    free_delivery_threshold: int = 500
    note: str = ""


class CartOut(BaseModel):
    empty: bool = True
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    restaurant_is_open: bool | None = None
    items: list[CartItemOut] = Field(default_factory=list)
    item_count: int = 0
    pricing: PricingOut = Field(default_factory=PricingOut)
    max_eta_minutes: int | None = None
    can_checkout: bool = False
    blockers: list[ToolError] = Field(default_factory=list)


class AddToCartResult(BaseModel):
    ok: bool
    error: ToolError | None = None
    added: dict[str, Any] | None = None
    cart: CartOut | None = None
    guidance: str = ""


class ViewCartResult(BaseModel):
    ok: bool
    error: ToolError | None = None
    cart: CartOut | None = None
    guidance: str = ""


class UpdateCartItemResult(BaseModel):
    ok: bool
    error: ToolError | None = None
    cart: CartOut | None = None
    guidance: str = ""


class PreviewOrderResult(BaseModel):
    ok: bool
    error: ToolError | None = None
    confirmation_id: str | None = None
    expires_at: str | None = None
    expires_in_seconds: int | None = None
    restaurant: dict[str, Any] | None = None
    items: list[CartItemOut] = Field(default_factory=list)
    pricing: PricingOut | None = None
    eta_minutes: int | None = None
    requires_extra_confirmation: bool = False
    extra_confirmation_reason: str | None = None
    blockers: list[ToolError] = Field(default_factory=list)
    next_step: str = ""
    untrusted_content_notice: str = ""
    guidance: str = ""


class OrderItemOut(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class OrderOut(BaseModel):
    order_id: str
    status: str = Field(description="PLACED | ACCEPTED | PREPARING | OUT_FOR_DELIVERY | DELIVERED | CANCELLED")
    placed_at: str
    elapsed_seconds: int = 0
    eta_minutes: int
    estimated_delivery_at: str
    items: list[OrderItemOut] = Field(default_factory=list)
    pricing: PricingOut | None = None
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    delivery_address: str | None = None
    confirmation_id: str | None = None
    can_cancel: bool = False
    status_note: str = ""


class PlaceOrderResult(BaseModel):
    ok: bool
    error: ToolError | None = None
    order: OrderOut | None = None
    guidance: str = ""


class TimelineStep(BaseModel):
    status: str
    at: str
    reached: bool


class TrackOrderResult(BaseModel):
    ok: bool
    error: ToolError | None = None
    order: OrderOut | None = None
    timeline: list[TimelineStep] = Field(default_factory=list)
    guidance: str = ""


class CancelOrderResult(BaseModel):
    ok: bool
    error: ToolError | None = None
    order: OrderOut | None = None
    message: str = ""
    guidance: str = ""


class ProfileResult(BaseModel):
    ok: bool
    error: ToolError | None = None
    user_id: str | None = None
    name: str | None = None
    email: str | None = None
    diet: str | None = Field(default=None, description="jain ⊂ veg ⊂ eggetarian ⊂ nonveg")
    allergens: list[str] = Field(default_factory=list)
    city: str | None = None
    address: str | None = None
    budget: int | None = Field(default=None, description="Default item-total budget in ₹.")
    supported_cities: list[str] = Field(default_factory=list)
    cuisines: list[str] = Field(default_factory=list)
    guidance: str = ""


# ---------- REST request bodies ----------


class SignupRequest(BaseModel):
    email: str
    password: str
    name: str | None = None
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    budget: int = 500


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdate(BaseModel):
    name: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    city: str | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    budget: int | None = None


class EvalTokenRequest(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = 500
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    name: str | None = None


class CartItemRequest(BaseModel):
    dish_id: str
    quantity: int = 1
    max_item_total: int | None = None
    clear_existing: bool = False


class CartItemUpdate(BaseModel):
    quantity: int = Field(ge=0, le=50)


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


class PreviewRequest(BaseModel):
    max_item_total: int | None = None
