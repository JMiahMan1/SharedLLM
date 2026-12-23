"""Seed price checks and 1-2 retailer Total Landed Cost cart optimizer (Phase 9).

Tracks per-retailer seed pricing with:
- Cost per seed and cost per gram
- In-stock / out-of-stock / back-in-stock status
- Organic and heirloom parity pricing
- Shipping threshold awareness
- Exact 1-2 retailer Total Landed Cost cart optimizer
- Pre-season Telemetry alerts for back-in-stock and price drops
"""
from __future__ import annotations

import itertools
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, select

from services.garden.models import SeedPriceCheck, SeedPriceCheckIn, SeedPriceCheckOut

log = logging.getLogger("garden.seed_price_checks")

_DEFAULT_LIMIT = 50
_MAX_LIMIT = 200
_VALID_KINDS = ("standard", "organic", "heirloom")
_VALID_STATUS = (
    "in_stock",
    "out_of_stock",
    "low_stock",
    "back_in_stock_expected",
    "discontinued",
)


def _compute_cost_per_seed(quantity: int, total_landed: float) -> float | None:
    if quantity and quantity > 0:
        return round(total_landed / quantity, 6)
    return None


def _compute_cost_per_gram(
    quantity: int, total_landed: float, seeds_per_gram: float | None
) -> float | None:
    if seeds_per_gram and seeds_per_gram > 0 and quantity > 0:
        grams = quantity / seeds_per_gram
        if grams > 0:
            return round(total_landed / grams, 6)
    return None


def _validate_kind(kind: str | None) -> str:
    if not kind or kind not in _VALID_KINDS:
        return "standard"
    return kind


def _validate_status(status: str | None) -> str:
    if not status or status not in _VALID_STATUS:
        return "in_stock"
    return status


# --------------------------------------------------------------------------- CRUD


def create_price_check(session: Session, body: SeedPriceCheckIn) -> dict[str, Any]:
    """Create a new seed price check."""
    if not body.species_key:
        raise HTTPException(status_code=422, detail="species_key is required")
    if not body.retailer:
        raise HTTPException(status_code=422, detail="retailer is required")
    quantity = body.quantity or 0
    base_price = float(body.base_price or 0.0)
    shipping_cost = float(body.shipping_cost or 0.0)
    total_landed = body.total_landed_cost
    total_landed = base_price + shipping_cost if total_landed is None else float(total_landed)
    seeds_per_gram = body.seeds_per_gram
    cps = _compute_cost_per_seed(quantity, total_landed)
    cpg = _compute_cost_per_gram(quantity, total_landed, seeds_per_gram)
    row = SeedPriceCheck(
        species_key=body.species_key.strip().lower(),
        retailer=body.retailer.strip().lower(),
        sku=(body.sku or "").strip() or None,
        url=(body.url or "").strip() or None,
        kind=_validate_kind(body.kind),
        quantity=quantity,
        total_landed_cost=round(total_landed, 2),
        base_price=round(base_price, 2),
        shipping_cost=round(shipping_cost, 2),
        shipping_threshold=round(float(body.shipping_threshold or 0.0), 2),
        cost_per_seed=cps,
        seeds_per_gram=seeds_per_gram,
        cost_per_gram=cpg,
        status=_validate_status(body.status),
        expected_back_in_stock=body.expected_back_in_stock,
        notes=(body.notes or "").strip() or None,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return SeedPriceCheckOut.model_validate(row).model_dump()


def get_price_check(session: Session, check_id: str) -> dict[str, Any]:
    """Get a single price check."""
    row = session.get(SeedPriceCheck, check_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Price check not found")
    return SeedPriceCheckOut.model_validate(row).model_dump()


def list_price_checks(
    session: Session,
    species_key: str | None = None,
    retailer: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: int = _DEFAULT_LIMIT,
) -> dict[str, Any]:
    """List price checks with optional filters."""
    if limit <= 0 or limit > _MAX_LIMIT:
        limit = _DEFAULT_LIMIT
    query = select(SeedPriceCheck)
    if species_key:
        query = query.where(SeedPriceCheck.species_key == species_key.strip().lower())
    if retailer:
        query = query.where(SeedPriceCheck.retailer == retailer.strip().lower())
    if kind:
        query = query.where(SeedPriceCheck.kind == kind)
    if status:
        query = query.where(SeedPriceCheck.status == status)
    query = query.order_by(SeedPriceCheck.total_landed_cost).limit(limit)
    rows = session.exec(query).all()
    checks = [SeedPriceCheckOut.model_validate(r).model_dump() for r in rows]
    return {"price_checks": checks, "count": len(checks)}


def patch_price_check(session: Session, check_id: str, body: SeedPriceCheckIn) -> dict[str, Any]:
    """Patch a price check."""
    row = session.get(SeedPriceCheck, check_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Price check not found")
    fields = body.model_dump(exclude_unset=True)
    for key in ("species_key", "retailer"):
        if fields.get(key):
            fields[key] = str(fields[key]).strip().lower()
    for key in ("sku", "url", "notes"):
        if key in fields and fields[key] is not None:
            fields[key] = str(fields[key]).strip() or None
    if "kind" in fields:
        fields["kind"] = _validate_kind(fields["kind"])
    if "status" in fields:
        fields["status"] = _validate_status(fields["status"])
    if any(k in fields for k in ("total_landed_cost", "base_price", "shipping_cost")):
        base = float(fields.get("base_price", row.base_price))
        ship = float(fields.get("shipping_cost", row.shipping_cost))
        landed = fields.get("total_landed_cost")
        if landed is None:
            landed = base + ship
        fields["total_landed_cost"] = round(float(landed), 2)
    if "quantity" in fields or "total_landed_cost" in fields:
        qty = fields.get("quantity", row.quantity) or 0
        landed = float(fields.get("total_landed_cost", row.total_landed_cost))
        fields["cost_per_seed"] = _compute_cost_per_seed(qty, landed)
    if "seeds_per_gram" in fields or "quantity" in fields or "total_landed_cost" in fields:
        spg = fields.get("seeds_per_gram", row.seeds_per_gram)
        qty = fields.get("quantity", row.quantity) or 0
        landed = float(fields.get("total_landed_cost", row.total_landed_cost))
        fields["cost_per_gram"] = _compute_cost_per_gram(qty, landed, spg)
    fields["checked_at"] = datetime.now(UTC).isoformat()
    for key, value in fields.items():
        setattr(row, key, value)
    session.commit()
    session.refresh(row)
    return SeedPriceCheckOut.model_validate(row).model_dump()


def delete_price_check(session: Session, check_id: str) -> dict[str, str]:
    """Delete a price check."""
    row = session.get(SeedPriceCheck, check_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Price check not found")
    session.delete(row)
    session.commit()
    return {"deleted": check_id}


# --------------------------------------------------------------------------- Total Landed Cost cart optimizer


def _effective_item_price(check: SeedPriceCheck) -> float:
    """Item subtotal (excl. shipping) when base_price is set, else total_landed_cost."""
    if check.base_price > 0:
        return float(check.base_price)
    return max(0.0, float(check.total_landed_cost) - float(check.shipping_cost))


def _evaluate_retailer_subset(
    subset: tuple[str, ...],
    offers_by_species: dict[str, dict[str, SeedPriceCheck]],
) -> tuple[int, float, list[dict[str, Any]], dict[str, float], list[str]]:
    """Evaluate assigning each requested species to the cheapest retailer in *subset*.

    Charges each retailer's shipping cost at most ONCE per retailer order, and
    waives shipping when that retailer's item subtotal meets or exceeds its
    free-shipping threshold.
    """
    assigned: dict[str, list[SeedPriceCheck]] = {r: [] for r in subset}
    unavailable: list[str] = []

    for species, by_ret in offers_by_species.items():
        choices = [by_ret[r] for r in subset if r in by_ret]
        if not choices:
            unavailable.append(species)
            continue
        best = min(choices, key=_effective_item_price)
        assigned[best.retailer].append(best)

    total_cost = 0.0
    retailer_shipping: dict[str, float] = {}
    lines: list[dict[str, Any]] = []
    used_retailers: list[str] = []

    for ret, items in assigned.items():
        if not items:
            continue
        used_retailers.append(ret)
        subtotal = sum(_effective_item_price(item) for item in items)
        ship_cost = max((float(item.shipping_cost) for item in items), default=0.0)
        thresholds = [float(item.shipping_threshold) for item in items if float(item.shipping_threshold) > 0]
        threshold = min(thresholds) if thresholds else 0.0
        applied_shipping = 0.0 if (threshold > 0 and subtotal >= threshold) else ship_cost
        retailer_shipping[ret] = round(applied_shipping, 2)
        total_cost += subtotal + applied_shipping
        for item in items:
            lines.append(
                {
                    "species_key": item.species_key,
                    "retailer": ret,
                    "base_price": round(_effective_item_price(item), 2),
                    "total_cost": round(_effective_item_price(item), 2),
                    "cost_per_seed": item.cost_per_seed,
                    "cost_per_gram": item.cost_per_gram,
                    "quantity": item.quantity,
                    "kind": item.kind,
                }
            )

    covered = len(offers_by_species) - len(unavailable)
    return covered, round(total_cost, 2), lines, retailer_shipping, unavailable


def optimize_cart(
    session: Session,
    species_keys: list[str],
    *,
    kind: str | None = None,
) -> dict[str, Any]:
    """Optimize a seed cart across 1-2 retailers for lowest Total Landed Cost.

    Evaluates every single retailer and every pair of retailers, picking the plan
    that covers the most requested species at the lowest total landed cost
    (item subtotals + per-retailer shipping after free-shipping thresholds).
    """
    unique_keys = list(dict.fromkeys(k.strip().lower() for k in species_keys if k and k.strip()))
    if not unique_keys:
        return {
            "total_cost": 0.0,
            "lines": [],
            "recommended_retailers": [],
            "retailer_shipping": {},
            "shipping_savings": 0.0,
            "unavailable_species": [],
        }

    # For each species, keep the cheapest in-stock offer per retailer.
    offers_by_species: dict[str, dict[str, SeedPriceCheck]] = {k: {} for k in unique_keys}
    all_retailers: set[str] = set()
    standalone_cost = 0.0

    for key in unique_keys:
        query = select(SeedPriceCheck).where(
            SeedPriceCheck.species_key == key,
            SeedPriceCheck.status.in_(("in_stock", "low_stock")),
        )
        if kind and kind in _VALID_KINDS:
            query = query.where(SeedPriceCheck.kind == kind)
        rows = session.exec(query).all()
        if not rows:
            continue
        cheapest_standalone = min(rows, key=lambda r: float(r.total_landed_cost))
        standalone_cost += float(cheapest_standalone.total_landed_cost)
        for row in rows:
            all_retailers.add(row.retailer)
            prev = offers_by_species[key].get(row.retailer)
            if prev is None or _effective_item_price(row) < _effective_item_price(prev):
                offers_by_species[key][row.retailer] = row

    if not all_retailers:
        return {
            "total_cost": 0.0,
            "lines": [],
            "recommended_retailers": [],
            "retailer_shipping": {},
            "shipping_savings": 0.0,
            "unavailable_species": unique_keys,
            "warning": "No in-stock prices found for the requested species.",
        }

    sorted_retailers = sorted(all_retailers)
    candidates: list[tuple[str, ...]] = [(r,) for r in sorted_retailers]
    if len(sorted_retailers) >= 2:
        candidates.extend(itertools.combinations(sorted_retailers, 2))

    best_score: tuple[int, float, int] | None = None
    best_result: tuple[int, float, list[dict[str, Any]], dict[str, float], list[str]] | None = None

    for subset in candidates:
        res = _evaluate_retailer_subset(subset, offers_by_species)
        covered, cost, _lines, ship_map, _unavail = res
        if covered == 0:
            continue
        # Maximize coverage first, then minimize total landed cost, then minimize retailer count.
        score = (-covered, cost, len(ship_map))
        if best_score is None or score < best_score:
            best_score = score
            best_result = res

    assert best_result is not None
    _covered, total_cost, lines, retailer_shipping, unavailable = best_result
    recommended = sorted(retailer_shipping.keys())
    shipping_savings = round(max(0.0, standalone_cost - total_cost), 2)

    return {
        "total_cost": total_cost,
        "lines": lines,
        "recommended_retailers": recommended,
        "retailer_shipping": retailer_shipping,
        "shipping_savings": shipping_savings,
        "unavailable_species": unavailable,
    }


# --------------------------------------------------------------------------- parity checker


def check_organic_parity(session: Session, species_key: str) -> dict[str, Any]:
    """Compare standard vs organic (and heirloom) pricing for a species."""
    norm_key = species_key.strip().lower()
    standard = session.exec(
        select(SeedPriceCheck)
        .where(
            SeedPriceCheck.species_key == norm_key,
            SeedPriceCheck.kind == "standard",
            SeedPriceCheck.status.in_(("in_stock", "low_stock")),
        )
        .order_by(SeedPriceCheck.cost_per_seed)
        .limit(5)
    ).all()
    organic = session.exec(
        select(SeedPriceCheck)
        .where(
            SeedPriceCheck.species_key == norm_key,
            SeedPriceCheck.kind == "organic",
            SeedPriceCheck.status.in_(("in_stock", "low_stock")),
        )
        .order_by(SeedPriceCheck.cost_per_seed)
        .limit(5)
    ).all()
    heirloom = session.exec(
        select(SeedPriceCheck)
        .where(
            SeedPriceCheck.species_key == norm_key,
            SeedPriceCheck.kind == "heirloom",
            SeedPriceCheck.status.in_(("in_stock", "low_stock")),
        )
        .order_by(SeedPriceCheck.cost_per_seed)
        .limit(5)
    ).all()

    standard_data = [SeedPriceCheckOut.model_validate(r).model_dump() for r in standard]
    organic_data = [SeedPriceCheckOut.model_validate(r).model_dump() for r in organic]
    heirloom_data = [SeedPriceCheckOut.model_validate(r).model_dump() for r in heirloom]

    std_vals = [r["cost_per_seed"] for r in standard_data if r.get("cost_per_seed") is not None]
    org_vals = [r["cost_per_seed"] for r in organic_data if r.get("cost_per_seed") is not None]
    std_avg = round(sum(std_vals) / len(std_vals), 6) if std_vals else None
    org_avg = round(sum(org_vals) / len(org_vals), 6) if org_vals else None
    premium_pct = None
    if std_avg and org_avg and std_avg > 0:
        premium_pct = round((org_avg - std_avg) / std_avg * 100.0, 1)

    return {
        "species_key": norm_key,
        "standard": standard_data,
        "organic": organic_data,
        "heirloom": heirloom_data,
        "avg_standard_cost_per_seed": std_avg,
        "avg_organic_cost_per_seed": org_avg,
        "organic_premium_pct": premium_pct,
    }


async def send_seed_alert(
    users: list[str],
    title: str,
    body: str,
    *,
    priority: int = 2,
    tag: str | None = None,
) -> int:
    """Deliver a pre-season seed stock/price alert to household members via Telemetry."""
    from services.common.notify import link, notice, send_many

    return await send_many(
        users,
        lambda user: notice(
            user,
            "garden",
            title,
            body,
            priority=priority,
            tag=tag,
            link=link("garden"),
        ),
    )
