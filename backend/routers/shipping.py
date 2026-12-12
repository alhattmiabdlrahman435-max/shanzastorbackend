"""Yemen governorates and districts shipping zones management router."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.db import db
from backend.helpers import serialize_row, serialize_rows
from backend.security import StaffPrincipal, require_permission

router = APIRouter(prefix="/api/shipping", tags=["Shipping Zones"])


class ShippingZonePayload(BaseModel):
    governorate: str = Field(..., min_length=2)
    district: Optional[str] = None
    shipping_fee: float = Field(..., ge=0)
    free_shipping_threshold: Optional[float] = Field(default=None, ge=0)
    estimated_days_min: int = Field(default=1, ge=0)
    estimated_days_max: int = Field(default=3, ge=0)
    is_active: bool = True


class BatchShippingZonesPayload(BaseModel):
    governorate: str = Field(..., min_length=2)
    districts: list[str] = Field(default_factory=list)
    shipping_fee: float = Field(..., ge=0)
    free_shipping_threshold: Optional[float] = Field(default=None, ge=0)
    estimated_days_min: int = Field(default=1, ge=0)
    estimated_days_max: int = Field(default=3, ge=0)
    is_active: bool = True


def _clean_district(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    cleaned = raw.strip()
    return cleaned if cleaned else None


def _validate_days(min_days: int, max_days: int) -> None:
    if max_days < min_days:
        raise HTTPException(status_code=400, detail="أقصى مدة توصيل يجب أن تكون >= أقل مدة توصيل")


@router.get("/zones")
def list_shipping_zones(
    search: Optional[str] = None,
    staff: StaffPrincipal = Depends(require_permission("shipping.read")),
) -> dict:
    if search:
        like = f"%{search.strip()}%"
        rows = db.query(
            """
            SELECT * FROM public.shipping_zones
            WHERE governorate ILIKE %s OR COALESCE(district, '') ILIKE %s
            ORDER BY governorate ASC, district NULLS FIRST
            """,
            (like, like),
            actor_id=staff.id,
        )
    else:
        rows = db.query(
            "SELECT * FROM public.shipping_zones ORDER BY governorate ASC, district NULLS FIRST",
            actor_id=staff.id,
        )
    return {"success": True, "data": serialize_rows(rows)}


@router.post("/zones")
def create_shipping_zone(
    payload: ShippingZonePayload,
    staff: StaffPrincipal = Depends(require_permission("shipping.write")),
) -> dict:
    _validate_days(payload.estimated_days_min, payload.estimated_days_max)
    gov = payload.governorate.strip()
    dist = _clean_district(payload.district)
    row = db.query_one(
        """
        INSERT INTO public.shipping_zones (
          governorate, district, shipping_fee, free_shipping_threshold,
          estimated_days_min, estimated_days_max, is_active
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            gov,
            dist,
            payload.shipping_fee,
            payload.free_shipping_threshold,
            payload.estimated_days_min,
            payload.estimated_days_max,
            payload.is_active,
        ),
        actor_id=staff.id,
    )
    db.audit(staff.id, "shipping_zone.created", "shipping_zone", row["id"], new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.post("/zones/batch")
def create_shipping_zones_batch(
    payload: BatchShippingZonesPayload,
    staff: StaffPrincipal = Depends(require_permission("shipping.write")),
) -> dict:
    """Create a governorate zone and/or multiple district zones under it in one transaction."""
    _validate_days(payload.estimated_days_min, payload.estimated_days_max)
    gov = payload.governorate.strip()
    seen: set[str] = set()
    targets: list[Optional[str]] = []
    for raw_d in payload.districts:
        cleaned = _clean_district(raw_d)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            targets.append(cleaned)
    if not targets:
        targets = [None]

    created_rows: list[dict] = []
    with db.transaction(actor_id=staff.id) as conn:
        for dist in targets:
            existing = conn.execute(
                """
                SELECT id FROM public.shipping_zones
                WHERE governorate = %s AND COALESCE(district, '') = COALESCE(%s, '')
                LIMIT 1
                """,
                (gov, dist),
            ).fetchone()
            if existing:
                row = conn.execute(
                    """
                    UPDATE public.shipping_zones
                    SET shipping_fee = %s,
                        free_shipping_threshold = %s,
                        estimated_days_min = %s,
                        estimated_days_max = %s,
                        is_active = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    RETURNING *
                    """,
                    (
                        payload.shipping_fee,
                        payload.free_shipping_threshold,
                        payload.estimated_days_min,
                        payload.estimated_days_max,
                        payload.is_active,
                        existing["id"],
                    ),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    INSERT INTO public.shipping_zones (
                      governorate, district, shipping_fee, free_shipping_threshold,
                      estimated_days_min, estimated_days_max, is_active
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING *
                    """,
                    (
                        gov,
                        dist,
                        payload.shipping_fee,
                        payload.free_shipping_threshold,
                        payload.estimated_days_min,
                        payload.estimated_days_max,
                        payload.is_active,
                    ),
                ).fetchone()
            if row:
                created_rows.append(dict(row))

    db.audit(
        staff.id,
        "shipping_zone.batch_created",
        "shipping_zone",
        gov,
        new_data={"governorate": gov, "count": len(created_rows), "districts": targets},
    )
    return {"success": True, "data": serialize_rows(created_rows)}


@router.put("/zones/{zone_id}")
def update_shipping_zone(
    zone_id: str,
    payload: ShippingZonePayload,
    staff: StaffPrincipal = Depends(require_permission("shipping.write")),
) -> dict:
    _validate_days(payload.estimated_days_min, payload.estimated_days_max)
    row = db.query_one(
        """
        UPDATE public.shipping_zones
        SET governorate = %s, district = %s, shipping_fee = %s,
            free_shipping_threshold = %s, estimated_days_min = %s,
            estimated_days_max = %s, is_active = %s, updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (
            payload.governorate.strip(),
            _clean_district(payload.district),
            payload.shipping_fee,
            payload.free_shipping_threshold,
            payload.estimated_days_min,
            payload.estimated_days_max,
            payload.is_active,
            zone_id,
        ),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="منطقة الشحن غير موجودة")
    db.audit(staff.id, "shipping_zone.updated", "shipping_zone", zone_id, new_data=row)
    return {"success": True, "data": serialize_row(row)}


@router.patch("/zones/{zone_id}/toggle")
def toggle_shipping_zone(
    zone_id: str,
    staff: StaffPrincipal = Depends(require_permission("shipping.write")),
) -> dict:
    row = db.query_one(
        """
        UPDATE public.shipping_zones
        SET is_active = NOT is_active, updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (zone_id,),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="منطقة الشحن غير موجودة")
    db.audit(staff.id, "shipping_zone.toggled", "shipping_zone", zone_id, new_data={"is_active": row["is_active"]})
    return {"success": True, "data": serialize_row(row)}


@router.delete("/zones/{zone_id}")
def delete_shipping_zone(
    zone_id: str,
    staff: StaffPrincipal = Depends(require_permission("shipping.write")),
) -> dict:
    deleted = db.query_one(
        "DELETE FROM public.shipping_zones WHERE id = %s RETURNING id, governorate, district",
        (zone_id,),
        actor_id=staff.id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="منطقة الشحن غير موجودة")
    db.audit(staff.id, "shipping_zone.deleted", "shipping_zone", zone_id, old_data=deleted)
    return {"success": True, "id": zone_id}


@router.delete("/zones/by-governorate/{governorate}")
def delete_governorate_zones(
    governorate: str,
    staff: StaffPrincipal = Depends(require_permission("shipping.write")),
) -> dict:
    rows = db.query(
        "DELETE FROM public.shipping_zones WHERE governorate = %s RETURNING id, governorate, district",
        (governorate.strip(),),
        actor_id=staff.id,
    )
    if not rows:
        raise HTTPException(status_code=404, detail="المحافظة غير موجودة")
    db.audit(
        staff.id,
        "shipping_zone.governorate_deleted",
        "shipping_zone",
        governorate.strip(),
        old_data={"deleted_count": len(rows)},
    )
    return {"success": True, "governorate": governorate.strip(), "deleted_count": len(rows)}
