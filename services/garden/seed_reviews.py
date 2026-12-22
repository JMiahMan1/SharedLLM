"""Seed review cache for the Garden service (Phase 9).

Grower reviews of seed varieties (rating, germination takeaways, flavor reality,
climate/disease notes, yield/habit) kept strictly separate from household
harvest taste ratings on HarvestLog rows.
"""
from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, select

from services.garden.models import SeedReview, SeedReviewIn, SeedReviewOut

log = logging.getLogger("garden.seed_reviews")

_DEFAULT_LIMIT = 50
_MAX_LIMIT = 200
_GERMINATION_CODES = ("excellent", "good", "average", "poor", "failed")
_USDA_ZONE_RE = re.compile(r"^\d+[a-z]?$", re.IGNORECASE)


def _validate_zone(zone: str | None) -> str | None:
    if zone is None:
        return None
    cleaned = zone.strip().lower()
    if not _USDA_ZONE_RE.match(cleaned):
        return None
    return cleaned


def _validate_germination_quality(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = value.strip().lower()
    return cleaned if cleaned in _GERMINATION_CODES else None


def _compute_germination_rate(seeds_sown: int | None, plants_germinated: int | None) -> float | None:
    if seeds_sown and seeds_sown > 0 and plants_germinated is not None:
        return round(min(max(plants_germinated, 0) / seeds_sown * 100.0, 100.0), 1)
    return None


def create_review(
    session: Session,
    body: SeedReviewIn,
    grower: str,
) -> dict[str, Any]:
    """Create a new seed review."""
    species_key = (body.species_key or "").strip().lower()
    if not species_key:
        raise HTTPException(status_code=422, detail="species_key is required")
    if body.rating is None:
        raise HTTPException(status_code=422, detail="rating is required (1-5)")
    zone = _validate_zone(body.zone)
    germination_rate = _compute_germination_rate(body.seeds_sown, body.plants_germinated)
    row = SeedReview(
        species_key=species_key,
        grower=grower,
        rating=body.rating,
        would_buy_again=bool(body.would_buy_again),
        germination_quality=_validate_germination_quality(body.germination_quality),
        days_to_harvest=body.days_to_harvest,
        seeds_sown=body.seeds_sown,
        plants_germinated=body.plants_germinated,
        germination_rate_pct=germination_rate,
        flavor_notes=(body.flavor_notes or "").strip() or None,
        climate_notes=(body.climate_notes or "").strip() or None,
        disease_notes=(body.disease_notes or "").strip() or None,
        yield_habit_notes=(body.yield_habit_notes or "").strip() or None,
        zone=zone,
        tags=(body.tags or "").strip() or None,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return SeedReviewOut.model_validate(row).model_dump()


def get_review(session: Session, review_id: str) -> dict[str, Any]:
    """Get a single seed review."""
    row = session.get(SeedReview, review_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Seed review not found")
    return SeedReviewOut.model_validate(row).model_dump()


def list_reviews(
    session: Session,
    species_key: str | None = None,
    zone: str | None = None,
    min_rating: int | None = None,
    would_buy_again: bool | None = None,
    limit: int = _DEFAULT_LIMIT,
) -> dict[str, Any]:
    """List seed reviews with optional filters."""
    if limit <= 0 or limit > _MAX_LIMIT:
        limit = _DEFAULT_LIMIT
    query = select(SeedReview)
    if species_key:
        query = query.where(SeedReview.species_key == species_key.strip().lower())
    if zone:
        norm = _validate_zone(zone)
        if norm:
            query = query.where(SeedReview.zone == norm)
    if min_rating is not None:
        query = query.where(SeedReview.rating >= min_rating)
    if would_buy_again is not None:
        query = query.where(SeedReview.would_buy_again == would_buy_again)
    query = query.order_by(SeedReview.created_at.desc()).limit(limit)
    rows = session.exec(query).all()
    reviews = [SeedReviewOut.model_validate(r).model_dump() for r in rows]
    return {"reviews": reviews, "count": len(reviews)}


def list_species_reviews(session: Session, species_key: str) -> dict[str, Any]:
    """Aggregate review statistics for a species."""
    norm_key = species_key.strip().lower()
    rows = session.exec(
        select(SeedReview)
        .where(SeedReview.species_key == norm_key)
        .order_by(SeedReview.created_at.desc())
    ).all()
    if not rows:
        return {
            "species_key": norm_key,
            "total_reviews": 0,
            "avg_rating": None,
            "would_buy_again_pct": None,
            "avg_germination_rate_pct": None,
            "reviews": [],
        }
    ratings = [r.rating for r in rows]
    buy_again_count = sum(1 for r in rows if r.would_buy_again)
    germination_rates = [r.germination_rate_pct for r in rows if r.germination_rate_pct is not None]
    return {
        "species_key": norm_key,
        "total_reviews": len(rows),
        "avg_rating": round(sum(ratings) / len(ratings), 2),
        "would_buy_again_pct": round(buy_again_count / len(rows) * 100, 1),
        "avg_germination_rate_pct": round(sum(germination_rates) / len(germination_rates), 1)
        if germination_rates
        else None,
        "reviews": [SeedReviewOut.model_validate(r).model_dump() for r in rows[:20]],
    }


def patch_review(session: Session, review_id: str, body: SeedReviewIn) -> dict[str, Any]:
    """Patch a seed review."""
    row = session.get(SeedReview, review_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Seed review not found")
    fields = body.model_dump(exclude_unset=True)
    if fields.get("species_key"):
        fields["species_key"] = fields["species_key"].strip().lower()
    if "zone" in fields:
        fields["zone"] = _validate_zone(fields["zone"])
    if "germination_quality" in fields:
        fields["germination_quality"] = _validate_germination_quality(fields["germination_quality"])
    if "seeds_sown" in fields or "plants_germinated" in fields:
        sown = fields.get("seeds_sown", row.seeds_sown)
        germ = fields.get("plants_germinated", row.plants_germinated)
        fields["germination_rate_pct"] = _compute_germination_rate(sown, germ)
    for key, value in fields.items():
        setattr(row, key, value)
    row.updated_at = datetime.now(UTC).isoformat()
    session.commit()
    session.refresh(row)
    return SeedReviewOut.model_validate(row).model_dump()


def delete_review(session: Session, review_id: str) -> dict[str, str]:
    """Delete a seed review."""
    row = session.get(SeedReview, review_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Seed review not found")
    session.delete(row)
    session.commit()
    return {"deleted": review_id}
