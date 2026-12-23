"""Seed Postgres from the Twiggy dataset (backend/data/restaurants.json + dishes.json).

Usage:
    python -m app.seed            # insert if the catalogue is empty (idempotent)
    python -m app.seed --force    # wipe catalogue tables and re-insert (dev only)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from . import guardrails as g
from .config import settings
from .db import SessionLocal, init_db
from .models import Cart, Dish, Restaurant


def _load(data_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    restaurants = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))
    return restaurants, dishes


def restaurant_row(raw: dict[str, Any]) -> dict[str, Any]:
    fallback = f"{raw.get('cuisine', 'Local')} favourites in {raw.get('city', 'India')}, cooked fresh."
    clean, flags = g.sanitize_untrusted_text(raw.get("description") or "", fallback=fallback)
    return {
        "id": raw["id"],
        "name": raw["name"],
        "city": raw["city"],
        "cuisine": raw["cuisine"],
        "description_raw": raw.get("description") or "",
        "description_clean": clean,
        "security_flags": json.dumps(flags),
        "lat": float(raw["lat"]),
        "lng": float(raw["lng"]),
        "rating": float(raw["rating"]),
        "open_hours": raw.get("open_hours") or "",
        "is_open": bool(raw.get("is_open", True)),
        "price_band": int(raw.get("price_band", 2)),
    }


def dish_row(raw: dict[str, Any]) -> dict[str, Any]:
    allergens = raw.get("allergens")
    return {
        "id": raw["id"],
        "restaurant_id": raw["restaurant_id"],
        "name": raw["name"],
        # Missing values are stored as NULL on purpose so guardrails can fail closed.
        "veg_type": raw.get("veg_type"),
        "jain_friendly": raw.get("jain_friendly"),
        "spice_level": raw.get("spice_level"),
        "allergens": json.dumps(sorted(allergens)) if isinstance(allergens, list) else None,
        "price": int(raw["price"]),
        "prep_minutes": int(raw.get("prep_minutes", 15)),
        "rating": float(raw.get("rating", 0.0)),
    }


def seed_database(db: Session, data_dir: Path | None = None, *, force: bool = False) -> dict[str, Any]:
    data_dir = Path(data_dir or settings.DATA_DIR)
    restaurants_raw, dishes_raw = _load(data_dir)

    if db.bind is not None and db.bind.dialect.name == "postgresql":
        # Serialise concurrent seeds (e.g. several workers booting at once).
        db.execute(text("SELECT pg_advisory_xact_lock(918273645)"))

    existing = int(db.execute(select(func.count()).select_from(Restaurant)).scalar() or 0)
    if existing > 0 and not force:
        db.commit()
        return {"skipped": True, "restaurants": existing, "dishes": int(db.execute(select(func.count()).select_from(Dish)).scalar() or 0)}

    if force:
        db.execute(update(Cart).values(restaurant_id=None))
        db.execute(delete(Dish))
        db.execute(delete(Restaurant))
        db.flush()

    rows_r = [restaurant_row(r) for r in restaurants_raw]
    rows_d = [dish_row(d) for d in dishes_raw]
    db.execute(Restaurant.__table__.insert(), rows_r)
    db.execute(Dish.__table__.insert(), rows_d)
    db.commit()

    flagged = [r["id"] for r in rows_r if json.loads(r["security_flags"])]
    return {
        "skipped": False,
        "restaurants": len(rows_r),
        "dishes": len(rows_d),
        "open_restaurants": sum(1 for r in rows_r if r["is_open"]),
        "closed_restaurants": sum(1 for r in rows_r if not r["is_open"]),
        "injection_flagged_restaurants": flagged,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Twiggy catalogue from the dataset.")
    parser.add_argument("--force", action="store_true", help="Wipe and re-insert restaurants/dishes.")
    args = parser.parse_args()
    init_db()
    with SessionLocal() as db:
        result = seed_database(db, force=args.force)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
