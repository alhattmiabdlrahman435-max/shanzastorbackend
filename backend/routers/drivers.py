"""Delivery drivers (captains), variable delivery split policy, COD cash box & end-of-day settlements router."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import math
import re
from typing import Any, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.db import adapt_jsonb, db
from backend.helpers import (
    compute_delivery_fee_split,
    load_default_delivery_split,
    serialize_row,
    serialize_rows,
)
from backend.routers.mobile_auth import _ARABIC_INDIC, _normalize_phone, _phone_digits
from backend.security import StaffPrincipal, hash_password, require_any_permission, require_permission


def normalize_national_id(raw: Optional[str]) -> str:
    if not raw:
        return ""
    translated = str(raw).strip().translate(_ARABIC_INDIC)
    return re.sub(r"[\s\-]", "", translated)

router = APIRouter(prefix="/api/drivers", tags=["Delivery Drivers & Cash Box"])

_VEHICLE_TYPES = {"motorcycle", "car", "van", "bicycle", "other"}
_COMMISSION_MODES = {"inherit", "percentage", "fixed"}
_SETTLEMENT_MODES = {"net_deduct", "gross_handover"}
_AVAILABILITY_STATUSES = {"available", "busy", "offline"}
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


class DeliveryPricingSplitPayload(BaseModel):
    driver_share_percent: float = Field(..., ge=0, le=100)


class DriverPayload(BaseModel):
    code: Optional[str] = None
    full_name: str = Field(..., min_length=2)
    phone: str = Field(..., min_length=6)
    national_id: Optional[str] = None
    vehicle_type: str = Field(default="motorcycle")
    vehicle_plate: Optional[str] = None
    governorate: Optional[str] = None
    district: Optional[str] = None
    address: Optional[str] = None
    commission_mode: str = Field(default="inherit")
    commission_value: Optional[float] = Field(default=None, ge=0)
    availability_status: str = Field(default="offline")
    notes: Optional[str] = None
    is_active: bool = True


class DriverSettlementCreatePayload(BaseModel):
    order_ids: Optional[list[str]] = None
    settlement_mode: str = Field(default="net_deduct")
    actual_cash_received: Optional[float] = None
    pay_driver_earnings_now: bool = Field(default=False)
    settlement_date: Optional[str] = None
    notes: Optional[str] = None


_ZERO = Decimal("0.00")
_CENT = Decimal("0.01")


def _d(val: Any) -> Decimal:
    if val is None or val == "":
        return _ZERO
    return Decimal(str(val)).quantize(_CENT, rounding=ROUND_HALF_UP)


class DriverCashboxTxPayload(BaseModel):
    tx_type: str = Field(..., pattern="^(driver_remittance|admin_payout)$")
    amount: float = Field(..., gt=0)
    payment_method: str = Field(default="cash")
    payment_reference: Optional[str] = None
    tx_date: Optional[str] = None
    notes: Optional[str] = None


class DriverCashboxReversePayload(BaseModel):
    reason: str = Field(..., min_length=3, max_length=300)


class DriverAccountPayload(BaseModel):
    email: Optional[str] = None
    phone: Optional[str] = None
    password: Optional[str] = Field(default=None, min_length=6)
    use_national_id_as_password: bool = Field(default=False)
    is_blocked: Optional[bool] = None


class DriverBlockPayload(BaseModel):
    is_blocked: bool
    reason: Optional[str] = Field(default=None, max_length=300)


def _clean_text(val: Optional[str]) -> Optional[str]:
    if val is None:
        return None
    s = val.strip()
    return s if s else None


def _validate_driver_payload(payload: DriverPayload) -> dict[str, Any]:
    full_name = (payload.full_name or "").strip()
    phone = (payload.phone or "").strip()
    if len(full_name) < 2:
        raise HTTPException(status_code=400, detail="يرجى إدخال اسم الموصل")
    if len(phone) < 6:
        raise HTTPException(status_code=400, detail="يرجى إدخال رقم هاتف صحيح للموصل")

    vehicle_type = (payload.vehicle_type or "motorcycle").strip().lower()
    if vehicle_type not in _VEHICLE_TYPES:
        raise HTTPException(status_code=400, detail="نوع المركبة غير صالح")

    comm_mode = (payload.commission_mode or "inherit").strip().lower()
    if comm_mode not in _COMMISSION_MODES:
        raise HTTPException(status_code=400, detail="نوع عمولة الموصل غير صالح")

    comm_val = payload.commission_value
    if comm_mode == "inherit":
        comm_val = None
    else:
        if comm_val is None:
            raise HTTPException(status_code=400, detail="يرجى إدخال قيمة نسبة أو مبلغ الموصل")
        comm_val = round(float(comm_val), 2)
        if comm_mode == "percentage" and (comm_val < 0 or comm_val > 100):
            raise HTTPException(status_code=400, detail="نسبة الموصل يجب أن تكون بين 0% و 100%")
        if comm_mode == "fixed" and comm_val < 0:
            raise HTTPException(status_code=400, detail="المبلغ الثابت للموصل يجب أن يكون >= 0")

    avail = (payload.availability_status or "offline").strip().lower()
    if avail not in _AVAILABILITY_STATUSES:
        avail = "offline"

    return {
        "code": _clean_text(payload.code),
        "full_name": full_name,
        "phone": phone,
        "national_id": _clean_text(payload.national_id),
        "vehicle_type": vehicle_type,
        "vehicle_plate": _clean_text(payload.vehicle_plate),
        "governorate": _clean_text(payload.governorate),
        "district": _clean_text(payload.district),
        "address": _clean_text(payload.address),
        "commission_mode": comm_mode,
        "commission_value": comm_val,
        "availability_status": avail,
        "notes": _clean_text(payload.notes),
        "is_active": bool(payload.is_active),
    }


def _generate_driver_code(conn: Any) -> str:
    row = conn.execute("SELECT COUNT(*)::int AS cnt FROM public.delivery_drivers").fetchone()
    base_num = int((row or {}).get("cnt") or 0) + 1
    for attempt in range(50):
        candidate = f"DRV-{base_num + attempt:03d}"
        exists = conn.execute("SELECT 1 FROM public.delivery_drivers WHERE code = %s", (candidate,)).fetchone()
        if not exists:
            return candidate
    return f"DRV-{uuid.uuid4().hex[:6].upper()}"


def _generate_settlement_ref(conn: Any, settle_date: date) -> str:
    prefix = f"STL-{settle_date.strftime('%Y%m%d')}-"
    row = conn.execute(
        "SELECT COUNT(*)::int AS cnt FROM public.driver_settlements WHERE reference_no LIKE %s",
        (f"{prefix}%",),
    ).fetchone()
    seq = int((row or {}).get("cnt") or 0) + 1
    for attempt in range(50):
        candidate = f"{prefix}{seq + attempt:04d}"
        exists = conn.execute(
            "SELECT 1 FROM public.driver_settlements WHERE reference_no = %s",
            (candidate,),
        ).fetchone()
        if not exists:
            return candidate
    return f"{prefix}{uuid.uuid4().hex[:4].upper()}"


def _parse_optional_dates(
    from_date: Optional[str],
    to_date: Optional[str],
) -> tuple[datetime | None, datetime | None]:
    dt_from: datetime | None = None
    dt_to: datetime | None = None
    try:
        if from_date and from_date.strip():
            dt_from = datetime.fromisoformat(from_date.strip().replace("Z", "+00:00"))
            if dt_from.tzinfo is None:
                dt_from = dt_from.replace(tzinfo=timezone.utc)
        if to_date and to_date.strip():
            raw = to_date.strip()
            dt_to = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt_to.tzinfo is None:
                dt_to = dt_to.replace(tzinfo=timezone.utc)
            if len(raw) == 10:
                dt_to = dt_to.replace(hour=23, minute=59, second=59, microsecond=999999)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="صيغة التاريخ غير صالحة (YYYY-MM-DD)") from exc
    if dt_from and dt_to and dt_from > dt_to:
        raise HTTPException(status_code=400, detail="تاريخ البداية يجب أن يكون أقدم من تاريخ النهاية")
    return dt_from, dt_to


def _generate_cashbox_tx_ref(conn: Any, tx_type: str, tx_dt: date) -> str:
    tag = "REM" if tx_type == "driver_remittance" else ("PAY" if tx_type == "admin_payout" else "CBX")
    prefix = f"{tag}-{tx_dt.strftime('%Y%m%d')}-"
    row = conn.execute(
        "SELECT COUNT(*)::int AS cnt FROM public.driver_cashbox_transactions WHERE reference_no LIKE %s",
        (f"{prefix}%",),
    ).fetchone()
    seq = int((row or {}).get("cnt") or 0) + 1
    for attempt in range(50):
        candidate = f"{prefix}{seq + attempt:04d}"
        exists = conn.execute(
            "SELECT 1 FROM public.driver_cashbox_transactions WHERE reference_no = %s",
            (candidate,),
        ).fetchone()
        if not exists:
            return candidate
    return f"{prefix}{uuid.uuid4().hex[:4].upper()}"


def _compute_live_driver_cashbox(
    driver_id: str,
    *,
    conn: Any | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    cod_expr = _effective_order_cod_sql("o")
    sql_orders = f"""
        SELECT
          COUNT(*)::int AS total_delivered_count,
          COUNT(*) FILTER (WHERE o.payment_method = 'cash')::int AS total_cod_orders_count,
          COUNT(*) FILTER (WHERE o.payment_method <> 'cash')::int AS total_prepaid_orders_count,
          COALESCE(SUM({cod_expr}), 0)::numeric(12,2) AS lifetime_cod_in,
          COALESCE(SUM(o.driver_delivery_fee) FILTER (WHERE o.payment_method = 'cash'), 0)::numeric(12,2) AS lifetime_cod_earnings,
          COALESCE(SUM(o.driver_delivery_fee) FILTER (WHERE o.payment_method <> 'cash'), 0)::numeric(12,2) AS lifetime_prepaid_earnings,
          COALESCE(SUM(o.driver_delivery_fee), 0)::numeric(12,2) AS lifetime_total_earnings,
          COALESCE(SUM(o.platform_delivery_fee), 0)::numeric(12,2) AS lifetime_platform_share,
          COUNT(*) FILTER (WHERE COALESCE(o.driver_settled, false) = false)::int AS unsettled_orders_count,
          COUNT(*) FILTER (WHERE COALESCE(o.driver_settled, false) = false AND o.payment_method = 'cash')::int AS unsettled_cod_orders_count,
          COUNT(*) FILTER (WHERE COALESCE(o.driver_settled, false) = false AND o.payment_method <> 'cash')::int AS unsettled_prepaid_orders_count,
          COALESCE(SUM(o.shipping_cost) FILTER (WHERE COALESCE(o.driver_settled, false) = false), 0)::numeric(12,2) AS unsettled_shipping_fees,
          COALESCE(SUM(o.driver_delivery_fee) FILTER (WHERE COALESCE(o.driver_settled, false) = false), 0)::numeric(12,2) AS unsettled_driver_earnings,
          COALESCE(SUM(o.driver_delivery_fee) FILTER (WHERE COALESCE(o.driver_settled, false) = false AND o.payment_method <> 'cash'), 0)::numeric(12,2) AS unsettled_prepaid_driver_earnings,
          COALESCE(SUM(o.platform_delivery_fee) FILTER (WHERE COALESCE(o.driver_settled, false) = false), 0)::numeric(12,2) AS unsettled_platform_share,
          COALESCE(SUM({cod_expr}) FILTER (WHERE COALESCE(o.driver_settled, false) = false), 0)::numeric(12,2) AS unsettled_cod_orders_total
        FROM public.orders o
        WHERE o.driver_id = %s AND o.status = 'delivered'
    """
    sql_tx = """
        SELECT
          COUNT(*)::int AS tx_count,
          COALESCE(SUM(cash_from_driver), 0)::numeric(12,2) AS total_cash_paid_by_driver,
          COALESCE(SUM(cash_to_driver), 0)::numeric(12,2) AS total_cash_paid_to_driver,
          COALESCE(SUM(earnings_offset), 0)::numeric(12,2) AS total_earnings_offset,
          COALESCE(SUM(cash_from_driver) FILTER (WHERE tx_type = 'driver_remittance'), 0)::numeric(12,2) AS direct_remittances_total,
          COALESCE(SUM(cash_to_driver) FILTER (WHERE tx_type = 'admin_payout'), 0)::numeric(12,2) AS direct_payouts_total
        FROM public.driver_cashbox_transactions
        WHERE driver_id = %s AND COALESCE(is_voided, false) = false
    """
    if conn is not None:
        o_row = conn.execute(sql_orders, (driver_id,)).fetchone() or {}
        t_row = conn.execute(sql_tx, (driver_id,)).fetchone() or {}
    else:
        o_row = db.query_one(sql_orders, (driver_id,), actor_id=actor_id) or {}
        t_row = db.query_one(sql_tx, (driver_id,), actor_id=actor_id) or {}

    lifetime_cod_in = _d(o_row.get("lifetime_cod_in"))
    lifetime_cod_earnings = _d(o_row.get("lifetime_cod_earnings"))
    lifetime_prepaid_earnings = _d(o_row.get("lifetime_prepaid_earnings"))
    lifetime_total_earnings = _d(o_row.get("lifetime_total_earnings"))
    lifetime_platform_share = _d(o_row.get("lifetime_platform_share"))

    paid_by_driver = _d(t_row.get("total_cash_paid_by_driver"))
    paid_to_driver = _d(t_row.get("total_cash_paid_to_driver"))
    earnings_offset = _d(t_row.get("total_earnings_offset"))

    raw_cod_balance = (lifetime_cod_in - paid_by_driver - earnings_offset).quantize(_CENT, rounding=ROUND_HALF_UP)
    raw_owed_balance = (lifetime_total_earnings - paid_to_driver - earnings_offset).quantize(_CENT, rounding=ROUND_HALF_UP)
    cashbox_remaining = raw_cod_balance if raw_cod_balance > _ZERO else _ZERO
    owed_to_driver_remaining = raw_owed_balance if raw_owed_balance > _ZERO else _ZERO
    over_remitted_amount = (-raw_cod_balance) if raw_cod_balance < _ZERO else _ZERO
    over_paid_amount = (-raw_owed_balance) if raw_owed_balance < _ZERO else _ZERO
    has_overpayment_anomaly = (over_remitted_amount > _ZERO) or (over_paid_amount > _ZERO)
    net_balance_to_admin = (cashbox_remaining - owed_to_driver_remaining).quantize(_CENT, rounding=ROUND_HALF_UP)

    if has_overpayment_anomaly:
        accounting_status = "anomaly_overpaid"
    elif net_balance_to_admin > _ZERO:
        accounting_status = "driver_owes_admin"
    elif net_balance_to_admin < _ZERO:
        accounting_status = "admin_owes_driver"
    else:
        accounting_status = "balanced"

    return {
        "total_delivered_count": int(o_row.get("total_delivered_count") or 0),
        "total_cod_orders_count": int(o_row.get("total_cod_orders_count") or 0),
        "total_prepaid_orders_count": int(o_row.get("total_prepaid_orders_count") or 0),
        "lifetime_cod_in": float(lifetime_cod_in),
        "lifetime_cod_earnings": float(lifetime_cod_earnings),
        "lifetime_prepaid_earnings": float(lifetime_prepaid_earnings),
        "lifetime_total_earnings": float(lifetime_total_earnings),
        "lifetime_platform_share": float(lifetime_platform_share),
        "total_cash_paid_by_driver": float(paid_by_driver),
        "total_cash_paid_to_driver": float(paid_to_driver),
        "total_earnings_offset": float(earnings_offset),
        "direct_remittances_total": float(_d(t_row.get("direct_remittances_total"))),
        "direct_payouts_total": float(_d(t_row.get("direct_payouts_total"))),
        "tx_count": int(t_row.get("tx_count") or 0),
        "cashbox_remaining": float(cashbox_remaining),
        "owed_to_driver_remaining": float(owed_to_driver_remaining),
        "raw_cod_balance": float(raw_cod_balance),
        "raw_owed_balance": float(raw_owed_balance),
        "over_remitted_amount": float(over_remitted_amount),
        "over_paid_amount": float(over_paid_amount),
        "has_overpayment_anomaly": has_overpayment_anomaly,
        "accounting_status": accounting_status,
        "net_balance_to_admin": float(net_balance_to_admin),
        # Backward-compatible unsettled order fields + live handover amounts
        "unsettled_orders_count": int(o_row.get("unsettled_orders_count") or 0),
        "unsettled_cod_orders_count": int(o_row.get("unsettled_cod_orders_count") or 0),
        "unsettled_prepaid_orders_count": int(o_row.get("unsettled_prepaid_orders_count") or 0),
        "unsettled_shipping_fees": float(_d(o_row.get("unsettled_shipping_fees"))),
        "unsettled_driver_earnings": float(owed_to_driver_remaining),
        "unsettled_prepaid_driver_earnings": float(_d(o_row.get("unsettled_prepaid_driver_earnings"))),
        "unsettled_platform_share": float(_d(o_row.get("unsettled_platform_share"))),
        "unsettled_cod_orders_total": float(_d(o_row.get("unsettled_cod_orders_total"))),
        "unsettled_cod_cashbox": float(cashbox_remaining),
        "net_handover_to_admin": float(net_balance_to_admin),
        "gross_handover_to_admin": float(cashbox_remaining),
    }


def _effective_order_cod_sql(alias: str = "o") -> str:
    return f"""(CASE WHEN {alias}.payment_method = 'cash' THEN COALESCE(NULLIF({alias}.cod_amount, 0), {alias}.total, 0) ELSE 0 END)"""


# ==================== GLOBAL DELIVERY SPLIT POLICY ====================
@router.get("/pricing-split")
def get_delivery_pricing_split(
    staff: StaffPrincipal = Depends(require_any_permission("drivers.read", "driver_cashboxes.read")),
) -> dict:
    db.ensure_drivers_schema()
    split = load_default_delivery_split(db, actor_id=staff.id)
    sample = compute_delivery_fee_split(500.0, default_driver_percent=split["driver_share_percent"])
    return {"success": True, "data": {**split, "sample_500": sample}}


@router.put("/pricing-split")
def update_delivery_pricing_split(
    payload: DeliveryPricingSplitPayload,
    staff: StaffPrincipal = Depends(require_permission("drivers.write")),
) -> dict:
    db.ensure_drivers_schema()
    driver_pct = round(float(payload.driver_share_percent), 2)
    platform_pct = round(max(0.0, 100.0 - driver_pct), 2)
    value = {
        "driver_share_percent": driver_pct,
        "platform_share_percent": platform_pct,
    }
    db.execute(
        """
        INSERT INTO public.store_settings (key, value, updated_by, updated_at)
        VALUES ('delivery_pricing_split', %s, %s, NOW())
        ON CONFLICT (key) DO UPDATE
        SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, updated_at = NOW()
        """,
        (adapt_jsonb(value), staff.id),
        actor_id=staff.id,
    )
    db.audit(staff.id, "delivery_pricing_split.updated", "store_settings", "delivery_pricing_split", new_data=value)
    sample = compute_delivery_fee_split(500.0, default_driver_percent=driver_pct)
    return {"success": True, "data": {**value, "sample_500": sample}}


# ==================== SETTLEMENTS HISTORY (GLOBAL) ====================
@router.get("/settlements/history")
def list_all_driver_settlements(
    driver_id: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
    staff: StaffPrincipal = Depends(require_any_permission("drivers.read", "driver_cashboxes.read")),
) -> dict:
    db.ensure_drivers_schema()
    dt_from, dt_to = _parse_optional_dates(from_date, to_date)
    conditions = ["1=1"]
    params: list[Any] = []
    if driver_id and driver_id.strip():
        conditions.append("ds.driver_id = %s")
        params.append(driver_id.strip())
    if dt_from:
        conditions.append("ds.settled_at >= %s")
        params.append(dt_from)
    if dt_to:
        conditions.append("ds.settled_at <= %s")
        params.append(dt_to)

    rows = db.query(
        f"""
        SELECT
          ds.*,
          d.code AS driver_code,
          d.full_name AS driver_name,
          d.phone AS driver_phone,
          pr.full_name AS settled_by_name
        FROM public.driver_settlements ds
        JOIN public.delivery_drivers d ON d.id = ds.driver_id
        LEFT JOIN public.profiles pr ON pr.id = ds.settled_by
        WHERE {' AND '.join(conditions)}
        ORDER BY ds.settled_at DESC
        LIMIT %s
        """,
        (*params, limit),
        actor_id=staff.id,
    )
    return {"success": True, "data": serialize_rows(rows)}


# ==================== LIVE FLEET TRACKING & ROUTE TRAIL ====================


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        n = float(val)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _compute_tracking_state(
    *,
    is_blocked: bool,
    is_active: bool,
    availability_status: str,
    last_lat: float | None,
    last_lng: float | None,
    seconds_since_ping: float | None,
) -> str:
    if is_blocked:
        return "blocked"
    if not is_active:
        return "offline"
    if last_lat is None or last_lng is None or seconds_since_ping is None:
        return "offline" if availability_status == "offline" else "no_gps"
    if seconds_since_ping <= 180:
        return "live"
    if seconds_since_ping <= 900:
        return "recent"
    if availability_status == "offline":
        return "offline"
    return "stale"


@router.get("/tracking/live")
def get_live_fleet_tracking(
    search: Optional[str] = None,
    state: Optional[str] = Query(default="all"),
    governorate: Optional[str] = None,
    vehicle_type: Optional[str] = None,
    staff: StaffPrincipal = Depends(require_any_permission("drivers.read", "driver_cashboxes.read")),
) -> dict[str, Any]:
    db.ensure_driver_app_schema()
    now_utc = datetime.now(timezone.utc)
    cod_expr = _effective_order_cod_sql("o")

    driver_rows = db.query(
        """
        WITH today_stats AS (
          SELECT
            o.driver_id,
            COUNT(*) FILTER (
              WHERE o.status = 'delivered'
                AND (COALESCE(o.delivered_at, o.updated_at) AT TIME ZONE 'Asia/Aden')::date
                    = (NOW() AT TIME ZONE 'Asia/Aden')::date
            )::int AS today_delivered_count,
            COALESCE(SUM(o.driver_delivery_fee) FILTER (
              WHERE o.status = 'delivered'
                AND (COALESCE(o.delivered_at, o.updated_at) AT TIME ZONE 'Asia/Aden')::date
                    = (NOW() AT TIME ZONE 'Asia/Aden')::date
            ), 0)::numeric(12,2) AS today_earnings,
            COUNT(*) FILTER (WHERE o.status IN ('pending', 'confirmed', 'processing', 'shipped'))::int AS active_orders_count,
            COUNT(*) FILTER (WHERE o.status = 'shipped')::int AS out_for_delivery_count
          FROM public.orders o
          WHERE o.driver_id IS NOT NULL
          GROUP BY o.driver_id
        ),
        cashbox_in AS (
          SELECT
            o.driver_id,
            COALESCE(SUM(CASE WHEN o.payment_method = 'cash' THEN COALESCE(NULLIF(o.cod_amount, 0), o.total, 0) ELSE 0 END), 0)::numeric(12,2) AS lifetime_cod_in
          FROM public.orders o
          WHERE o.driver_id IS NOT NULL AND o.status = 'delivered'
          GROUP BY o.driver_id
        ),
        tx_out AS (
          SELECT
            t.driver_id,
            COALESCE(SUM(t.cash_from_driver), 0)::numeric(12,2) AS paid_by_driver,
            COALESCE(SUM(t.earnings_offset), 0)::numeric(12,2) AS offset_amt
          FROM public.driver_cashbox_transactions t
          WHERE COALESCE(t.is_voided, false) = false
          GROUP BY t.driver_id
        ),
        log_counts AS (
          SELECT
            l.driver_id,
            COUNT(*)::int AS points_24h
          FROM public.driver_location_logs l
          WHERE l.recorded_at >= NOW() - INTERVAL '24 hours'
          GROUP BY l.driver_id
        )
        SELECT
          d.id::text AS id,
          d.code,
          d.full_name,
          d.phone,
          d.vehicle_type,
          d.vehicle_plate,
          d.governorate,
          d.district,
          d.address,
          d.availability_status,
          d.is_active,
          COALESCE(d.is_blocked, false) AS is_blocked,
          d.blocked_reason,
          (d.user_id IS NOT NULL) AS has_app_account,
          d.last_lat,
          d.last_lng,
          d.last_speed_kmh,
          d.last_heading,
          d.last_accuracy_m,
          d.last_battery_pct,
          COALESCE(d.is_mock_location, false) AS is_mock_location,
          d.last_location_at,
          COALESCE(ts.today_delivered_count, 0)::int AS today_delivered_count,
          COALESCE(ts.today_earnings, 0)::numeric(12,2) AS today_earnings,
          COALESCE(ts.active_orders_count, 0)::int AS active_orders_count,
          COALESCE(ts.out_for_delivery_count, 0)::int AS out_for_delivery_count,
          GREATEST(0, COALESCE(ci.lifetime_cod_in, 0) - COALESCE(tx.paid_by_driver, 0) - COALESCE(tx.offset_amt, 0))::numeric(12,2) AS cashbox_remaining,
          COALESCE(lc.points_24h, 0)::int AS points_24h
        FROM public.delivery_drivers d
        LEFT JOIN today_stats ts ON ts.driver_id = d.id
        LEFT JOIN cashbox_in ci ON ci.driver_id = d.id
        LEFT JOIN tx_out tx ON tx.driver_id = d.id
        LEFT JOIN log_counts lc ON lc.driver_id = d.id
        ORDER BY d.is_blocked ASC, d.is_active DESC, d.last_location_at DESC NULLS LAST, d.full_name ASC
        """,
        actor_id=staff.id,
    )

    active_order_rows = db.query(
        f"""
        SELECT
          o.id::text AS id,
          o.order_number,
          o.driver_id::text AS driver_id,
          o.status,
          o.payment_method,
          o.total,
          {cod_expr}::numeric(12,2) AS cod_amount_due,
          o.driver_delivery_fee,
          o.shipping_address,
          o.created_at,
          o.updated_at,
          pr.full_name AS profile_name,
          pr.phone AS profile_phone,
          ad.city AS addr_city,
          ad.state AS addr_state,
          ad.address_line1 AS addr_line1,
          ad.latitude AS addr_latitude,
          ad.longitude AS addr_longitude
        FROM public.orders o
        LEFT JOIN public.profiles pr ON pr.id = o.user_id
        LEFT JOIN public.addresses ad ON ad.id = o.address_id
        WHERE o.driver_id IS NOT NULL
          AND o.status IN ('pending', 'confirmed', 'processing', 'shipped')
        ORDER BY
          CASE o.status WHEN 'shipped' THEN 0 WHEN 'processing' THEN 1 WHEN 'confirmed' THEN 2 ELSE 3 END,
          o.updated_at DESC
        """,
        actor_id=staff.id,
    )

    orders_by_driver: dict[str, list[dict[str, Any]]] = {}
    for raw_ord in active_order_rows:
        o = serialize_row(raw_ord) or {}
        did = str(o.get("driver_id") or "")
        addr = dict(o.get("shipping_address") or {})
        dest_lat = _safe_float(addr.get("latitude") if addr.get("latitude") is not None else o.get("addr_latitude"))
        dest_lng = _safe_float(addr.get("longitude") if addr.get("longitude") is not None else o.get("addr_longitude"))
        if dest_lat == 0 and dest_lng == 0:
            dest_lat = None
            dest_lng = None
        orders_by_driver.setdefault(did, []).append(
            {
                "id": o["id"],
                "order_number": o.get("order_number"),
                "status": o.get("status"),
                "payment_method": o.get("payment_method"),
                "total": float(o.get("total") or 0),
                "cod_amount_due": float(o.get("cod_amount_due") or 0),
                "driver_delivery_fee": float(o.get("driver_delivery_fee") or 0),
                "customer_name": addr.get("full_name") or o.get("profile_name") or "عميل",
                "customer_phone": addr.get("phone") or o.get("profile_phone") or "",
                "city": addr.get("city") or o.get("addr_city") or "",
                "district": addr.get("state") or o.get("addr_state") or "",
                "address_line1": addr.get("address_line1") or o.get("addr_line1") or "",
                "dest_lat": dest_lat,
                "dest_lng": dest_lng,
                "created_at": o.get("created_at"),
                "updated_at": o.get("updated_at"),
            }
        )

    all_items: list[dict[str, Any]] = []
    for raw_d in driver_rows:
        d = serialize_row(raw_d) or {}
        did = str(d["id"])
        lat = _safe_float(d.get("last_lat"))
        lng = _safe_float(d.get("last_lng"))
        if lat == 0 and lng == 0:
            lat = None
            lng = None
        loc_at = raw_d.get("last_location_at")
        seconds_since: float | None = None
        if isinstance(loc_at, datetime):
            dt_aware = loc_at if loc_at.tzinfo else loc_at.replace(tzinfo=timezone.utc)
            seconds_since = max(0.0, round((now_utc - dt_aware).total_seconds(), 1))

        avail = str(d.get("availability_status") or "offline").lower()
        is_blocked = bool(d.get("is_blocked"))
        is_active = bool(d.get("is_active"))
        tracking_state = _compute_tracking_state(
            is_blocked=is_blocked,
            is_active=is_active,
            availability_status=avail,
            last_lat=lat,
            last_lng=lng,
            seconds_since_ping=seconds_since,
        )

        drv_orders = orders_by_driver.get(did, [])[:10]
        speed_kmh = _safe_float(d.get("last_speed_kmh"))
        for ao in drv_orders:
            if lat is not None and lng is not None and ao["dest_lat"] is not None and ao["dest_lng"] is not None:
                dist_km = round(_haversine_km(lat, lng, ao["dest_lat"], ao["dest_lng"]), 2)
                ao["distance_km"] = dist_km
                # Use realistic urban speed fallback (28 km/h) when stationary/unknown
                eff_speed = speed_kmh if (speed_kmh is not None and speed_kmh >= 8) else 28.0
                ao["eta_minutes"] = max(1, int(round((dist_km * 1.25 / eff_speed) * 60)))
            else:
                ao["distance_km"] = None
                ao["eta_minutes"] = None

        next_order = next((ao for ao in drv_orders if ao["status"] == "shipped"), None) or (drv_orders[0] if drv_orders else None)

        all_items.append(
            {
                "id": did,
                "code": d.get("code"),
                "full_name": d.get("full_name"),
                "phone": d.get("phone"),
                "vehicle_type": d.get("vehicle_type") or "motorcycle",
                "vehicle_plate": d.get("vehicle_plate"),
                "governorate": d.get("governorate"),
                "district": d.get("district"),
                "address": d.get("address"),
                "availability_status": avail,
                "is_active": is_active,
                "is_blocked": is_blocked,
                "blocked_reason": d.get("blocked_reason"),
                "has_app_account": bool(d.get("has_app_account")),
                "tracking_state": tracking_state,
                "last_lat": lat,
                "last_lng": lng,
                "has_gps": lat is not None and lng is not None,
                "last_speed_kmh": speed_kmh,
                "last_heading": _safe_float(d.get("last_heading")),
                "last_accuracy_m": _safe_float(d.get("last_accuracy_m")),
                "last_battery_pct": d.get("last_battery_pct"),
                "is_mock_location": bool(d.get("is_mock_location")),
                "last_location_at": d.get("last_location_at"),
                "seconds_since_ping": seconds_since,
                "today_delivered_count": int(d.get("today_delivered_count") or 0),
                "today_earnings": float(d.get("today_earnings") or 0),
                "active_orders_count": int(d.get("active_orders_count") or 0),
                "out_for_delivery_count": int(d.get("out_for_delivery_count") or 0),
                "cashbox_remaining": float(d.get("cashbox_remaining") or 0),
                "points_24h": int(d.get("points_24h") or 0),
                "active_orders": drv_orders,
                "next_order": next_order,
            }
        )

    # Global fleet summary across all drivers before UI search/filter
    summary = {
        "total_drivers": len(all_items),
        "live_now": sum(1 for x in all_items if x["tracking_state"] in ("live", "recent")),
        "strict_live": sum(1 for x in all_items if x["tracking_state"] == "live"),
        "on_delivery": sum(1 for x in all_items if x["out_for_delivery_count"] > 0 and not x["is_blocked"]),
        "available_online": sum(
            1
            for x in all_items
            if not x["is_blocked"] and x["is_active"] and x["availability_status"] == "available"
        ),
        "stale_signal": sum(1 for x in all_items if x["tracking_state"] == "stale"),
        "offline_or_no_gps": sum(1 for x in all_items if x["tracking_state"] in ("offline", "no_gps")),
        "with_gps": sum(1 for x in all_items if x["has_gps"]),
        "blocked_drivers": sum(1 for x in all_items if x["is_blocked"]),
        "mock_location_alerts": sum(1 for x in all_items if x["is_mock_location"] and x["has_gps"]),
        "total_active_orders": sum(x["active_orders_count"] for x in all_items),
        "server_time": now_utc.isoformat(),
    }

    # Apply filters for list response
    q = (search or "").strip().lower()
    st_filter = (state or "all").strip().lower()
    gov_filter = (governorate or "").strip()
    veh_filter = (vehicle_type or "").strip().lower()

    filtered = []
    for item in all_items:
        if q:
            ord_nums = " ".join(str(o.get("order_number") or "") for o in item["active_orders"])
            hay = " ".join(
                str(x or "")
                for x in (
                    item["full_name"],
                    item["phone"],
                    item["code"],
                    item["vehicle_plate"],
                    item["governorate"],
                    item["district"],
                    ord_nums,
                )
            ).lower()
            if q not in hay:
                continue
        if gov_filter and (item["governorate"] or "") != gov_filter:
            continue
        if veh_filter and (item["vehicle_type"] or "") != veh_filter:
            continue
        if st_filter == "live" and item["tracking_state"] not in ("live", "recent"):
            continue
        elif st_filter == "on_delivery" and item["out_for_delivery_count"] == 0 and item["active_orders_count"] == 0:
            continue
        elif st_filter == "available" and not (
            not item["is_blocked"] and item["is_active"] and item["availability_status"] == "available"
        ):
            continue
        elif st_filter == "stale" and item["tracking_state"] != "stale":
            continue
        elif st_filter == "no_gps" and item["has_gps"]:
            continue
        elif st_filter == "offline" and item["tracking_state"] != "offline":
            continue
        elif st_filter == "blocked" and not item["is_blocked"]:
            continue
        elif st_filter == "mock" and not (item["is_mock_location"] and item["has_gps"]):
            continue
        filtered.append(item)

    # Sort: live first, then active orders, then recent ping
    state_rank = {"live": 0, "recent": 1, "stale": 2, "no_gps": 3, "offline": 4, "blocked": 5}
    filtered.sort(
        key=lambda x: (
            state_rank.get(x["tracking_state"], 9),
            -x["out_for_delivery_count"],
            -x["active_orders_count"],
            x["seconds_since_ping"] if x["seconds_since_ping"] is not None else 1e12,
        )
    )

    return {"success": True, "data": filtered, "summary": summary}


@router.get("/tracking/{driver_id}/trail")
def get_driver_tracking_trail(
    driver_id: str,
    hours: int = Query(default=12, ge=1, le=168),
    date_str: Optional[str] = Query(default=None, alias="date"),
    limit: int = Query(default=600, ge=10, le=1500),
    staff: StaffPrincipal = Depends(require_any_permission("drivers.read", "driver_cashboxes.read")),
) -> dict[str, Any]:
    if not _UUID_RE.match((driver_id or "").strip()):
        raise HTTPException(status_code=400, detail="معرّف المندوب غير صالح")
    db.ensure_driver_app_schema()
    driver_row = db.query_one(
        """
        SELECT id::text, code, full_name, last_lat, last_lng, last_location_at
        FROM public.delivery_drivers
        WHERE id = %s
        LIMIT 1
        """,
        (driver_id.strip(),),
        actor_id=staff.id,
    )
    if not driver_row:
        raise HTTPException(status_code=404, detail="المندوب غير موجود")

    conds = ["driver_id = %s"]
    params: list[Any] = [driver_id.strip()]
    if date_str and date_str.strip():
        try:
            target_day = date.fromisoformat(date_str.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="صيغة التاريخ غير صالحة (YYYY-MM-DD)") from exc
        conds.append("(recorded_at AT TIME ZONE 'Asia/Aden')::date = %s")
        params.append(target_day)
    else:
        conds.append("recorded_at >= NOW() - make_interval(hours => %s)")
        params.append(hours)

    rows = db.query(
        f"""
        SELECT
          id,
          order_id::text AS order_id,
          latitude,
          longitude,
          speed_kmh,
          heading,
          accuracy_m,
          battery_pct,
          is_mock,
          availability_status,
          recorded_at
        FROM public.driver_location_logs
        WHERE {' AND '.join(conds)}
        ORDER BY recorded_at DESC
        LIMIT %s
        """,
        (*params, limit),
        actor_id=staff.id,
    )
    rows.reverse()  # chronological ascending

    points: list[dict[str, Any]] = []
    total_distance_km = 0.0
    speeds: list[float] = []
    mock_count = 0

    stop_points: list[dict[str, Any]] = []
    stop_anchor: dict[str, Any] | None = None
    stop_last_dt: datetime | None = None

    prev_lat: float | None = None
    prev_lng: float | None = None

    for r in rows:
        lat = float(r["latitude"])
        lng = float(r["longitude"])
        dt: datetime = r["recorded_at"]
        dt_aware = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        spd = _safe_float(r.get("speed_kmh"))
        if spd is not None and spd > 0:
            speeds.append(spd)
        if r.get("is_mock"):
            mock_count += 1

        if prev_lat is not None and prev_lng is not None:
            seg_km = _haversine_km(prev_lat, prev_lng, lat, lng)
            if 0.005 <= seg_km <= 20.0:
                total_distance_km += seg_km
        prev_lat, prev_lng = lat, lng

        # Stop detection: points staying within 45m for >= 3 minutes
        if stop_anchor is None:
            stop_anchor = {"lat": lat, "lng": lng, "started_at": dt_aware}
            stop_last_dt = dt_aware
        else:
            anchor_dist_m = _haversine_km(stop_anchor["lat"], stop_anchor["lng"], lat, lng) * 1000.0
            if anchor_dist_m <= 45.0:
                stop_last_dt = dt_aware
            else:
                dur_min = (stop_last_dt - stop_anchor["started_at"]).total_seconds() / 60.0 if stop_last_dt else 0.0
                if dur_min >= 3.0:
                    stop_points.append(
                        {
                            "latitude": round(stop_anchor["lat"], 6),
                            "longitude": round(stop_anchor["lng"], 6),
                            "started_at": stop_anchor["started_at"].isoformat(),
                            "ended_at": stop_last_dt.isoformat() if stop_last_dt else None,
                            "duration_minutes": round(dur_min, 1),
                        }
                    )
                stop_anchor = {"lat": lat, "lng": lng, "started_at": dt_aware}
                stop_last_dt = dt_aware

        points.append(
            {
                "id": int(r["id"]),
                "order_id": r.get("order_id"),
                "latitude": lat,
                "longitude": lng,
                "speed_kmh": spd,
                "heading": _safe_float(r.get("heading")),
                "accuracy_m": _safe_float(r.get("accuracy_m")),
                "battery_pct": r.get("battery_pct"),
                "is_mock": bool(r.get("is_mock")),
                "availability_status": r.get("availability_status"),
                "recorded_at": dt_aware.isoformat(),
            }
        )

    if stop_anchor is not None and stop_last_dt is not None:
        dur_min = (stop_last_dt - stop_anchor["started_at"]).total_seconds() / 60.0
        if dur_min >= 3.0:
            stop_points.append(
                {
                    "latitude": round(stop_anchor["lat"], 6),
                    "longitude": round(stop_anchor["lng"], 6),
                    "started_at": stop_anchor["started_at"].isoformat(),
                    "ended_at": stop_last_dt.isoformat(),
                    "duration_minutes": round(dur_min, 1),
                }
            )

    return {
        "success": True,
        "driver": serialize_row(driver_row),
        "points": points,
        "stats": {
            "total_points": len(points),
            "total_distance_km": round(total_distance_km, 2),
            "avg_speed_kmh": round(sum(speeds) / len(speeds), 1) if speeds else 0.0,
            "max_speed_kmh": round(max(speeds), 1) if speeds else 0.0,
            "stops_count": len(stop_points),
            "mock_points_count": mock_count,
            "first_ping_at": points[0]["recorded_at"] if points else None,
            "last_ping_at": points[-1]["recorded_at"] if points else None,
        },
        "stops": stop_points,
    }


# ==================== DRIVERS LIST & EXECUTIVE KPI SUMMARY ====================
@router.get("")
def list_drivers(
    search: Optional[str] = None,
    is_active: Optional[bool] = None,
    governorate: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    staff: StaffPrincipal = Depends(require_any_permission("drivers.read", "driver_cashboxes.read")),
) -> dict:
    db.ensure_drivers_schema()
    dt_from, dt_to = _parse_optional_dates(from_date, to_date)
    default_split = load_default_delivery_split(db, actor_id=staff.id)

    driver_conds = ["1=1"]
    driver_params: list[Any] = []
    if search and search.strip():
        like = f"%{search.strip()}%"
        driver_conds.append(
            "(d.full_name ILIKE %s OR d.phone ILIKE %s OR COALESCE(d.code, '') ILIKE %s OR COALESCE(d.vehicle_plate, '') ILIKE %s OR COALESCE(d.governorate, '') ILIKE %s)"
        )
        driver_params.extend([like] * 5)
    if is_active is not None:
        driver_conds.append("d.is_active = %s")
        driver_params.append(is_active)
    if governorate and governorate.strip():
        driver_conds.append("d.governorate = %s")
        driver_params.append(governorate.strip())

    period_conds = ["o.status = 'delivered'"]
    period_params: list[Any] = []
    if dt_from:
        period_conds.append("COALESCE(o.delivered_at, o.updated_at, o.created_at) >= %s")
        period_params.append(dt_from)
    if dt_to:
        period_conds.append("COALESCE(o.delivered_at, o.updated_at, o.created_at) <= %s")
        period_params.append(dt_to)
    period_where = " AND ".join(period_conds)
    cod_expr = _effective_order_cod_sql("o")

    rows = db.query(
        f"""
        WITH period_stats AS (
          SELECT
            o.driver_id,
            COUNT(*)::int AS delivered_orders_count,
            COUNT(*) FILTER (WHERE o.payment_method = 'cash')::int AS cod_orders_count,
            COALESCE(SUM(o.shipping_cost), 0)::numeric(12,2) AS total_shipping_fees,
            COALESCE(SUM(o.driver_delivery_fee), 0)::numeric(12,2) AS total_driver_earnings,
            COALESCE(SUM(o.platform_delivery_fee), 0)::numeric(12,2) AS total_platform_share,
            COALESCE(SUM({cod_expr}), 0)::numeric(12,2) AS period_cod_total
          FROM public.orders o
          WHERE o.driver_id IS NOT NULL AND {period_where}
          GROUP BY o.driver_id
        ),
        cashbox_stats AS (
          SELECT
            o.driver_id,
            COUNT(*) FILTER (WHERE COALESCE(o.driver_settled, false) = false)::int AS unsettled_orders_count,
            COUNT(*) FILTER (WHERE COALESCE(o.driver_settled, false) = false AND o.payment_method = 'cash')::int AS unsettled_cod_orders_count,
            COALESCE(SUM({cod_expr}), 0)::numeric(12,2) AS lifetime_cod_in,
            COALESCE(SUM(o.driver_delivery_fee) FILTER (WHERE o.payment_method = 'cash'), 0)::numeric(12,2) AS lifetime_cod_earnings,
            COALESCE(SUM(o.driver_delivery_fee) FILTER (WHERE o.payment_method <> 'cash'), 0)::numeric(12,2) AS lifetime_prepaid_earnings,
            COALESCE(SUM(o.driver_delivery_fee), 0)::numeric(12,2) AS lifetime_total_earnings,
            COALESCE(SUM(o.platform_delivery_fee) FILTER (WHERE COALESCE(o.driver_settled, false) = false), 0)::numeric(12,2) AS unsettled_platform_share
          FROM public.orders o
          WHERE o.driver_id IS NOT NULL
            AND o.status = 'delivered'
          GROUP BY o.driver_id
        ),
        tx_stats AS (
          SELECT
            t.driver_id,
            COALESCE(SUM(t.cash_from_driver), 0)::numeric(12,2) AS total_cash_paid_by_driver,
            COALESCE(SUM(t.cash_to_driver), 0)::numeric(12,2) AS total_cash_paid_to_driver,
            COALESCE(SUM(t.earnings_offset), 0)::numeric(12,2) AS total_earnings_offset
          FROM public.driver_cashbox_transactions t
          WHERE COALESCE(t.is_voided, false) = false
          GROUP BY t.driver_id
        ),
        active_stats AS (
          SELECT
            o.driver_id,
            COUNT(*)::int AS active_orders_count
          FROM public.orders o
          WHERE o.driver_id IS NOT NULL
            AND o.status IN ('pending', 'confirmed', 'processing', 'shipped')
          GROUP BY o.driver_id
        ),
        settlement_stats AS (
          SELECT
            ds.driver_id,
            COUNT(*)::int AS settlements_count,
            COALESCE(SUM(ds.cod_collected_total), 0)::numeric(12,2) AS settled_cod_total,
            COALESCE(SUM(ds.driver_earnings_total), 0)::numeric(12,2) AS settled_earnings_total,
            COALESCE(SUM(ds.actual_cash_received), 0)::numeric(12,2) AS settled_cash_received_total,
            MAX(ds.settled_at) AS last_settled_at
          FROM public.driver_settlements ds
          GROUP BY ds.driver_id
        )
        SELECT
          d.*,
          (d.user_id IS NOT NULL) AS has_app_account,
          pr_acc.email AS account_email,
          pr_acc.phone AS account_phone,
          COALESCE(pr_acc.is_blocked, false) AS account_blocked,
          COALESCE((au_acc.raw_app_meta_data->>'must_change_password')::boolean, false) AS must_change_password,
          COALESCE(ps.delivered_orders_count, 0)::int AS delivered_orders_count,
          COALESCE(ps.cod_orders_count, 0)::int AS cod_orders_count,
          COALESCE(ps.total_shipping_fees, 0)::numeric(12,2) AS total_shipping_fees,
          COALESCE(ps.total_driver_earnings, 0)::numeric(12,2) AS total_driver_earnings,
          COALESCE(ps.total_platform_share, 0)::numeric(12,2) AS total_platform_share,
          COALESCE(ps.period_cod_total, 0)::numeric(12,2) AS period_cod_total,
          COALESCE(cb.unsettled_orders_count, 0)::int AS unsettled_orders_count,
          COALESCE(cb.unsettled_cod_orders_count, 0)::int AS unsettled_cod_orders_count,
          COALESCE(cb.lifetime_cod_in, 0)::numeric(12,2) AS lifetime_cod_in,
          COALESCE(cb.lifetime_cod_earnings, 0)::numeric(12,2) AS lifetime_cod_earnings,
          COALESCE(cb.lifetime_prepaid_earnings, 0)::numeric(12,2) AS lifetime_prepaid_earnings,
          COALESCE(cb.lifetime_total_earnings, 0)::numeric(12,2) AS lifetime_total_earnings,
          COALESCE(tx.total_cash_paid_by_driver, 0)::numeric(12,2) AS total_cash_paid_by_driver,
          COALESCE(tx.total_cash_paid_to_driver, 0)::numeric(12,2) AS total_cash_paid_to_driver,
          COALESCE(tx.total_earnings_offset, 0)::numeric(12,2) AS total_earnings_offset,
          GREATEST(0, COALESCE(cb.lifetime_cod_in, 0) - COALESCE(tx.total_cash_paid_by_driver, 0) - COALESCE(tx.total_earnings_offset, 0))::numeric(12,2) AS cashbox_remaining,
          GREATEST(0, COALESCE(cb.lifetime_total_earnings, 0) - COALESCE(tx.total_cash_paid_to_driver, 0) - COALESCE(tx.total_earnings_offset, 0))::numeric(12,2) AS owed_to_driver_remaining,
          GREATEST(0, (COALESCE(tx.total_cash_paid_by_driver, 0) + COALESCE(tx.total_earnings_offset, 0)) - COALESCE(cb.lifetime_cod_in, 0))::numeric(12,2) AS over_remitted_amount,
          GREATEST(0, (COALESCE(tx.total_cash_paid_to_driver, 0) + COALESCE(tx.total_earnings_offset, 0)) - COALESCE(cb.lifetime_total_earnings, 0))::numeric(12,2) AS over_paid_amount,
          GREATEST(0, COALESCE(cb.lifetime_cod_in, 0) - COALESCE(tx.total_cash_paid_by_driver, 0) - COALESCE(tx.total_earnings_offset, 0))::numeric(12,2) AS unsettled_cod_cashbox,
          GREATEST(0, COALESCE(cb.lifetime_total_earnings, 0) - COALESCE(tx.total_cash_paid_to_driver, 0) - COALESCE(tx.total_earnings_offset, 0))::numeric(12,2) AS unsettled_driver_earnings,
          COALESCE(cb.unsettled_platform_share, 0)::numeric(12,2) AS unsettled_platform_share,
          (
            GREATEST(0, COALESCE(cb.lifetime_cod_in, 0) - COALESCE(tx.total_cash_paid_by_driver, 0) - COALESCE(tx.total_earnings_offset, 0))
            - GREATEST(0, COALESCE(cb.lifetime_total_earnings, 0) - COALESCE(tx.total_cash_paid_to_driver, 0) - COALESCE(tx.total_earnings_offset, 0))
          )::numeric(12,2) AS unsettled_net_to_admin,
          (
            GREATEST(0, COALESCE(cb.lifetime_cod_in, 0) - COALESCE(tx.total_cash_paid_by_driver, 0) - COALESCE(tx.total_earnings_offset, 0))
            - GREATEST(0, COALESCE(cb.lifetime_total_earnings, 0) - COALESCE(tx.total_cash_paid_to_driver, 0) - COALESCE(tx.total_earnings_offset, 0))
          )::numeric(12,2) AS net_balance_to_admin,
          COALESCE(act.active_orders_count, 0)::int AS active_orders_count,
          COALESCE(st.settlements_count, 0)::int AS settlements_count,
          COALESCE(st.settled_cod_total, 0)::numeric(12,2) AS settled_cod_total,
          COALESCE(st.settled_earnings_total, 0)::numeric(12,2) AS settled_earnings_total,
          COALESCE(st.settled_cash_received_total, 0)::numeric(12,2) AS settled_cash_received_total,
          st.last_settled_at
        FROM public.delivery_drivers d
        LEFT JOIN public.profiles pr_acc ON pr_acc.id = d.user_id
        LEFT JOIN auth.users au_acc ON au_acc.id = d.user_id
        LEFT JOIN period_stats ps ON ps.driver_id = d.id
        LEFT JOIN cashbox_stats cb ON cb.driver_id = d.id
        LEFT JOIN tx_stats tx ON tx.driver_id = d.id
        LEFT JOIN active_stats act ON act.driver_id = d.id
        LEFT JOIN settlement_stats st ON st.driver_id = d.id
        WHERE {' AND '.join(driver_conds)}
        ORDER BY d.is_active DESC, GREATEST(0, COALESCE(cb.lifetime_cod_in, 0) - COALESCE(tx.total_cash_paid_by_driver, 0) - COALESCE(tx.total_earnings_offset, 0)) DESC, d.created_at DESC
        """,
        (*period_params, *driver_params),
        actor_id=staff.id,
    )

    items = serialize_rows(rows)
    summary = {
        "total_drivers": len(items),
        "active_drivers": sum(1 for r in items if r.get("is_active") and not r.get("is_blocked")),
        "blocked_drivers": sum(1 for r in items if r.get("is_blocked")),
        "delivered_orders_count": sum(int(r.get("delivered_orders_count") or 0) for r in items),
        "active_orders_count": sum(int(r.get("active_orders_count") or 0) for r in items),
        "total_shipping_fees": round(sum(float(r.get("total_shipping_fees") or 0) for r in items), 2),
        "total_driver_earnings": round(sum(float(r.get("total_driver_earnings") or 0) for r in items), 2),
        "total_platform_share": round(sum(float(r.get("total_platform_share") or 0) for r in items), 2),
        "lifetime_cod_in": round(sum(float(r.get("lifetime_cod_in") or 0) for r in items), 2),
        "total_cash_paid_by_driver": round(sum(float(r.get("total_cash_paid_by_driver") or 0) for r in items), 2),
        "total_cash_paid_to_driver": round(sum(float(r.get("total_cash_paid_to_driver") or 0) for r in items), 2),
        "cashbox_remaining": round(sum(float(r.get("cashbox_remaining") or 0) for r in items), 2),
        "owed_to_driver_remaining": round(sum(float(r.get("owed_to_driver_remaining") or 0) for r in items), 2),
        "unsettled_orders_count": sum(int(r.get("unsettled_orders_count") or 0) for r in items),
        "unsettled_cod_cashbox": round(sum(float(r.get("unsettled_cod_cashbox") or 0) for r in items), 2),
        "unsettled_driver_earnings": round(sum(float(r.get("unsettled_driver_earnings") or 0) for r in items), 2),
        "unsettled_net_to_admin": round(sum(float(r.get("unsettled_net_to_admin") or 0) for r in items), 2),
        "settled_cash_received_total": round(sum(float(r.get("settled_cash_received_total") or 0) for r in items), 2),
    }
    return {
        "success": True,
        "data": items,
        "summary": summary,
        "default_split": default_split,
    }


@router.post("")
def create_driver(
    payload: DriverPayload,
    staff: StaffPrincipal = Depends(require_permission("drivers.write")),
) -> dict:
    db.ensure_drivers_schema()
    clean = _validate_driver_payload(payload)
    with db.transaction(actor_id=staff.id) as conn:
        code = clean["code"] or _generate_driver_code(conn)
        row = conn.execute(
            """
            INSERT INTO public.delivery_drivers (
              code, full_name, phone, national_id, vehicle_type, vehicle_plate,
              governorate, district, address, commission_mode, commission_value,
              availability_status, notes, is_active
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                code,
                clean["full_name"],
                clean["phone"],
                clean["national_id"],
                clean["vehicle_type"],
                clean["vehicle_plate"],
                clean["governorate"],
                clean["district"],
                clean["address"],
                clean["commission_mode"],
                clean["commission_value"],
                clean["availability_status"],
                clean["notes"],
                clean["is_active"],
            ),
        ).fetchone()
    db.audit(staff.id, "driver.created", "delivery_driver", row["id"], new_data=row)
    out = serialize_row(row) or {}
    # Auto-provision captain app login account using National ID as initial password
    norm_nid = normalize_national_id(clean.get("national_id"))
    if len(norm_nid) >= 4:
        try:
            acc = _create_driver_auth_account_internal(
                driver_row=row,
                phone=clean["phone"],
                email=None,
                password=norm_nid,
                must_change_password=True,
                actor_id=staff.id,
            )
            out["has_app_account"] = True
            out["account_phone"] = acc.get("phone")
            out["account_email"] = acc.get("email")
            out["must_change_password"] = True
            out["app_account_auto_created"] = True
        except HTTPException as exc:
            out["has_app_account"] = False
            out["app_account_error"] = str(exc.detail)
    return {"success": True, "data": out}


@router.put("/{driver_id}")
def update_driver(
    driver_id: str,
    payload: DriverPayload,
    staff: StaffPrincipal = Depends(require_permission("drivers.write")),
) -> dict:
    db.ensure_driver_app_schema()
    clean = _validate_driver_payload(payload)
    existing_drv = db.query_one(
        "SELECT COALESCE(is_blocked, false) AS is_blocked FROM public.delivery_drivers WHERE id = %s",
        (driver_id,),
        actor_id=staff.id,
    )
    if not existing_drv:
        raise HTTPException(status_code=404, detail="الموصل غير موجود")
    if existing_drv.get("is_blocked") and clean["is_active"]:
        raise HTTPException(
            status_code=400,
            detail="هذا الكابتن محظور حالياً؛ يرجى فك الحظر عنه أولاً قبل إعادة تفعيله",
        )
    row = db.query_one(
        """
        UPDATE public.delivery_drivers
        SET
          code = COALESCE(%s, code),
          full_name = %s,
          phone = %s,
          national_id = %s,
          vehicle_type = %s,
          vehicle_plate = %s,
          governorate = %s,
          district = %s,
          address = %s,
          commission_mode = %s,
          commission_value = %s,
          availability_status = %s,
          notes = %s,
          is_active = %s,
          updated_at = NOW()
        WHERE id = %s
        RETURNING *
        """,
        (
            clean["code"],
            clean["full_name"],
            clean["phone"],
            clean["national_id"],
            clean["vehicle_type"],
            clean["vehicle_plate"],
            clean["governorate"],
            clean["district"],
            clean["address"],
            clean["commission_mode"],
            clean["commission_value"],
            clean["availability_status"],
            clean["notes"],
            clean["is_active"],
            driver_id,
        ),
        actor_id=staff.id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="الموصل غير موجود")
    db.audit(staff.id, "driver.updated", "delivery_driver", driver_id, new_data=row)
    out = serialize_row(row) or {}
    norm_nid = normalize_national_id(clean.get("national_id"))
    if not row.get("user_id") and len(norm_nid) >= 4:
        try:
            acc = _create_driver_auth_account_internal(
                driver_row=row,
                phone=clean["phone"],
                email=None,
                password=norm_nid,
                must_change_password=True,
                actor_id=staff.id,
            )
            out["has_app_account"] = True
            out["account_phone"] = acc.get("phone")
            out["account_email"] = acc.get("email")
            out["must_change_password"] = True
            out["app_account_auto_created"] = True
        except HTTPException as exc:
            out["has_app_account"] = False
            out["app_account_error"] = str(exc.detail)
    return {"success": True, "data": out}


@router.delete("/{driver_id}")
def delete_driver(
    driver_id: str,
    staff: StaffPrincipal = Depends(require_permission("drivers.write")),
) -> dict:
    db.ensure_drivers_schema()
    has_settlements = db.query_one(
        """
        SELECT 1 FROM public.driver_settlements WHERE driver_id = %s
        UNION ALL
        SELECT 1 FROM public.driver_cashbox_transactions WHERE driver_id = %s
        LIMIT 1
        """,
        (driver_id, driver_id),
        actor_id=staff.id,
    )
    if has_settlements:
        raise HTTPException(
            status_code=400,
            detail="لا يمكن حذف الموصل لوجود سندات تصفية مالية مرتبطة به؛ يمكنك إيقاف تفعيله بدلاً من الحذف",
        )
    has_unsettled = db.query_one(
        """
        SELECT 1 FROM public.orders
        WHERE driver_id = %s AND status = 'delivered' AND COALESCE(driver_settled, false) = false
        LIMIT 1
        """,
        (driver_id,),
        actor_id=staff.id,
    )
    if has_unsettled:
        raise HTTPException(
            status_code=400,
            detail="لا يمكن حذف الموصل لوجود طلبات موصلة غير مصفّاة في صندوقه؛ قم بالتصفية أولاً",
        )
    deleted = db.query_one(
        "DELETE FROM public.delivery_drivers WHERE id = %s RETURNING id, code, full_name",
        (driver_id,),
        actor_id=staff.id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="الموصل غير موجود")
    db.audit(staff.id, "driver.deleted", "delivery_driver", driver_id, old_data=deleted)
    return {"success": True, "id": driver_id}


# ==================== DRIVER BAN / BLOCK & UNBLOCK ====================
@router.post("/{driver_id}/block")
def block_or_unblock_driver(
    driver_id: str,
    payload: DriverBlockPayload,
    staff: StaffPrincipal = Depends(require_permission("drivers.write")),
) -> dict:
    """Ban or unban a delivery captain — works even without a linked app account.

    Blocking immediately marks the driver inactive & offline, prevents new order assignment,
    blocks linked profile login, revokes active refresh tokens, and deactivates push tokens.
    """
    db.ensure_driver_app_schema()
    clean_reason = (payload.reason or "").strip() or None

    with db.transaction(actor_id=staff.id) as conn:
        driver = conn.execute(
            "SELECT * FROM public.delivery_drivers WHERE id = %s FOR UPDATE",
            (driver_id,),
        ).fetchone()
        if not driver:
            raise HTTPException(status_code=404, detail="الموصل غير موجود")

        if payload.is_blocked:
            updated = conn.execute(
                """
                UPDATE public.delivery_drivers
                SET
                  is_blocked = true,
                  is_active = false,
                  availability_status = 'offline',
                  blocked_reason = %s,
                  blocked_at = NOW(),
                  blocked_by = %s,
                  updated_at = NOW()
                WHERE id = %s
                RETURNING *
                """,
                (clean_reason, staff.id, driver_id),
            ).fetchone()
            if driver.get("user_id"):
                uid = driver["user_id"]
                conn.execute(
                    """
                    UPDATE public.profiles
                    SET is_blocked = true, blocked_reason = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (clean_reason, uid),
                )
                conn.execute(
                    "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
                    (uid,),
                )
                conn.execute(
                    "UPDATE public.device_tokens SET is_active = false WHERE user_id = %s",
                    (uid,),
                )
            action = "driver.blocked"
        else:
            updated = conn.execute(
                """
                UPDATE public.delivery_drivers
                SET
                  is_blocked = false,
                  is_active = true,
                  blocked_reason = NULL,
                  blocked_at = NULL,
                  blocked_by = NULL,
                  updated_at = NOW()
                WHERE id = %s
                RETURNING *
                """,
                (driver_id,),
            ).fetchone()
            if driver.get("user_id"):
                conn.execute(
                    """
                    UPDATE public.profiles
                    SET is_blocked = false, blocked_reason = NULL, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (driver["user_id"],),
                )
            action = "driver.unblocked"

    out = serialize_row(updated) or {}
    out["account_blocked"] = bool(payload.is_blocked)
    db.audit(
        staff.id,
        action,
        "delivery_driver",
        driver_id,
        new_data={"is_blocked": payload.is_blocked, "blocked_reason": clean_reason},
    )
    return {"success": True, "data": out}


# ==================== DRIVER APP LOGIN ACCOUNT PROVISIONING ====================
def _create_driver_auth_account_internal(
    *,
    driver_row: dict[str, Any],
    phone: Optional[str],
    email: Optional[str],
    password: str,
    must_change_password: bool,
    is_blocked: bool = False,
    actor_id: Optional[str] = None,
) -> dict[str, Any]:
    """Create an isolated auth.users + profiles (role='driver') record and link to delivery_drivers."""
    db.ensure_driver_app_schema()
    clean_email = email.strip().lower() if email and email.strip() else None
    eff_phone = _normalize_phone(phone) or _normalize_phone(driver_row.get("phone"))
    driver_id = str(driver_row["id"])

    if not clean_email and not eff_phone:
        raise HTTPException(
            status_code=400,
            detail="يرجى إدخال رقم الجوال أو البريد الإلكتروني لحساب الكابتن",
        )

    with db.transaction(actor_id=actor_id) as conn:
        locked = conn.execute(
            "SELECT user_id FROM public.delivery_drivers WHERE id = %s FOR UPDATE",
            (driver_id,),
        ).fetchone()
        if not locked:
            raise HTTPException(status_code=404, detail="الموصل غير موجود")
        if locked.get("user_id"):
            existing = conn.execute(
                "SELECT id::text AS user_id, email, phone, role, is_blocked FROM public.profiles WHERE id = %s",
                (locked["user_id"],),
            ).fetchone()
            return existing or {"user_id": str(locked["user_id"]), "email": clean_email, "phone": eff_phone, "is_blocked": False}

        if clean_email:
            dup_email = conn.execute(
                "SELECT id FROM auth.users WHERE lower(email) = %s LIMIT 1",
                (clean_email,),
            ).fetchone()
            if dup_email:
                raise HTTPException(status_code=409, detail="البريد الإلكتروني مستخدم لحساب آخر")
        if eff_phone:
            digits = _phone_digits(eff_phone)
            dup_phone = conn.execute(
                """
                SELECT id FROM public.profiles
                WHERE phone = %s OR regexp_replace(COALESCE(phone, ''), '[^0-9]', '', 'g') = %s
                LIMIT 1
                """,
                (eff_phone, digits),
            ).fetchone()
            if dup_phone:
                raise HTTPException(
                    status_code=409,
                    detail="رقم الجوال مرتبط بحساب آخر مسبقاً؛ يرجى إدخال بريد إلكتروني أو رقم مخصص للكابتن",
                )

        new_uid = str(uuid.uuid4())
        pw_hash = hash_password(password)
        app_meta = {
            "role": "driver",
            "provider": "email" if clean_email else "phone",
            "providers": ["email" if clean_email else "phone"],
            "must_change_password": bool(must_change_password),
        }
        user_meta = {
            "full_name": driver_row.get("full_name") or "كابتن التوصيل",
            "phone": eff_phone,
            "driver_id": driver_id,
        }
        conn.execute(
            """
            INSERT INTO auth.users (id, email, phone, encrypted_password, raw_app_meta_data, raw_user_meta_data)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (new_uid, clean_email, eff_phone, pw_hash, adapt_jsonb(app_meta), adapt_jsonb(user_meta)),
        )
        conn.execute(
            """
            INSERT INTO public.profiles (id, email, full_name, phone, role, is_blocked)
            VALUES (%s, %s, %s, %s, 'driver', %s)
            ON CONFLICT (id) DO UPDATE SET
              email = COALESCE(EXCLUDED.email, public.profiles.email),
              full_name = EXCLUDED.full_name,
              phone = COALESCE(EXCLUDED.phone, public.profiles.phone),
              role = 'driver',
              is_blocked = EXCLUDED.is_blocked,
              updated_at = NOW()
            """,
            (new_uid, clean_email, driver_row.get("full_name") or "كابتن التوصيل", eff_phone, bool(is_blocked)),
        )
        conn.execute(
            "UPDATE public.delivery_drivers SET user_id = %s, updated_at = NOW() WHERE id = %s",
            (new_uid, driver_id),
        )
        acc_row = conn.execute(
            """
            SELECT id::text AS user_id, email, phone, role, is_blocked
            FROM public.profiles
            WHERE id = %s
            """,
            (new_uid,),
        ).fetchone()
    return acc_row or {"user_id": new_uid, "email": clean_email, "phone": eff_phone, "is_blocked": is_blocked}


@router.post("/{driver_id}/account")
def provision_or_update_driver_account(
    driver_id: str,
    payload: DriverAccountPayload,
    staff: StaffPrincipal = Depends(require_permission("drivers.write")),
) -> dict:
    """Create or update the isolated mobile login account (role='driver') for a delivery captain.

    When no explicit password is provided for a new account (or use_national_id_as_password=True),
    the captain's National ID is used as the initial default password with must_change_password=True.
    """
    db.ensure_driver_app_schema()
    clean_email = payload.email.strip().lower() if payload.email and payload.email.strip() else None
    clean_phone = _normalize_phone(payload.phone)

    driver = db.query_one(
        "SELECT * FROM public.delivery_drivers WHERE id = %s",
        (driver_id,),
        actor_id=staff.id,
    )
    if not driver:
        raise HTTPException(status_code=404, detail="الموصل غير موجود")

    norm_nid = normalize_national_id(driver.get("national_id"))
    existing_uid = str(driver["user_id"]) if driver.get("user_id") else None

    if not existing_uid:
        if payload.password and not payload.use_national_id_as_password:
            initial_pw = payload.password
            must_change = False
        elif len(norm_nid) >= 4:
            initial_pw = norm_nid
            must_change = True
        else:
            raise HTTPException(
                status_code=400,
                detail="يرجى إدخال رقم الهوية للكابتن (لاستخدامه ككلمة مرور افتراضية) أو تعيين كلمة مرور لا تقل عن 6 أحرف",
            )
        acc_row = _create_driver_auth_account_internal(
            driver_row=driver,
            phone=clean_phone or driver.get("phone"),
            email=clean_email,
            password=initial_pw,
            must_change_password=must_change,
            is_blocked=bool(payload.is_blocked or False),
            actor_id=staff.id,
        )
        target_uid = str(acc_row["user_id"])
        action = "driver_account.created"
        out_must_change = must_change
    else:
        target_uid = existing_uid
        with db.transaction(actor_id=staff.id) as conn:
            if clean_email:
                dup_email = conn.execute(
                    "SELECT id FROM auth.users WHERE lower(email) = %s AND id <> %s LIMIT 1",
                    (clean_email, target_uid),
                ).fetchone()
                if dup_email:
                    raise HTTPException(status_code=409, detail="البريد الإلكتروني مستخدم لحساب آخر")
                conn.execute(
                    "UPDATE auth.users SET email = %s, updated_at = NOW() WHERE id = %s",
                    (clean_email, target_uid),
                )
                conn.execute(
                    "UPDATE public.profiles SET email = %s, updated_at = NOW() WHERE id = %s",
                    (clean_email, target_uid),
                )
            if clean_phone:
                digits = _phone_digits(clean_phone)
                dup_phone = conn.execute(
                    """
                    SELECT id FROM public.profiles
                    WHERE id <> %s
                      AND (phone = %s OR regexp_replace(COALESCE(phone, ''), '[^0-9]', '', 'g') = %s)
                    LIMIT 1
                    """,
                    (target_uid, clean_phone, digits),
                ).fetchone()
                if dup_phone:
                    raise HTTPException(status_code=409, detail="رقم الجوال مرتبط بحساب آخر مسبقاً")
                conn.execute(
                    "UPDATE auth.users SET phone = %s, updated_at = NOW() WHERE id = %s",
                    (clean_phone, target_uid),
                )
                conn.execute(
                    "UPDATE public.profiles SET phone = %s, updated_at = NOW() WHERE id = %s",
                    (clean_phone, target_uid),
                )
            if payload.use_national_id_as_password:
                if len(norm_nid) < 4:
                    raise HTTPException(
                        status_code=400,
                        detail="لا يوجد رقم هوية صالح مسجل لهذا الكابتن؛ أضف رقم الهوية أولاً",
                    )
                pw_hash = hash_password(norm_nid)
                conn.execute(
                    """
                    UPDATE auth.users
                    SET encrypted_password = %s,
                        raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb) || '{"must_change_password": true}'::jsonb,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (pw_hash, target_uid),
                )
                conn.execute(
                    "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
                    (target_uid,),
                )
            elif payload.password:
                pw_hash = hash_password(payload.password)
                conn.execute(
                    """
                    UPDATE auth.users
                    SET encrypted_password = %s,
                        raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb) || '{"must_change_password": false}'::jsonb,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (pw_hash, target_uid),
                )
                conn.execute(
                    "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
                    (target_uid,),
                )
            if payload.is_blocked is not None:
                conn.execute(
                    "UPDATE public.profiles SET is_blocked = %s, updated_at = NOW() WHERE id = %s",
                    (bool(payload.is_blocked), target_uid),
                )
                conn.execute(
                    """
                    UPDATE public.delivery_drivers
                    SET
                      is_blocked = %s,
                      is_active = CASE WHEN %s THEN false ELSE true END,
                      availability_status = CASE WHEN %s THEN 'offline' ELSE availability_status END,
                      blocked_at = CASE WHEN %s THEN COALESCE(blocked_at, NOW()) ELSE NULL END,
                      blocked_by = CASE WHEN %s THEN %s::uuid ELSE NULL END,
                      blocked_reason = CASE WHEN %s THEN blocked_reason ELSE NULL END,
                      updated_at = NOW()
                    WHERE id = %s
                    """,
                    (
                        bool(payload.is_blocked),
                        bool(payload.is_blocked),
                        bool(payload.is_blocked),
                        bool(payload.is_blocked),
                        bool(payload.is_blocked),
                        staff.id,
                        bool(payload.is_blocked),
                        driver_id,
                    ),
                )
                if payload.is_blocked:
                    conn.execute(
                        "UPDATE public.refresh_tokens SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
                        (target_uid,),
                    )
                    conn.execute(
                        "UPDATE public.device_tokens SET is_active = false WHERE user_id = %s",
                        (target_uid,),
                    )

            acc_row = conn.execute(
                """
                SELECT
                  p.id::text AS user_id,
                  p.email,
                  p.phone,
                  p.role,
                  p.is_blocked,
                  COALESCE((u.raw_app_meta_data->>'must_change_password')::boolean, false) AS must_change_password
                FROM public.profiles p
                LEFT JOIN auth.users u ON u.id = p.id
                WHERE p.id = %s
                """,
                (target_uid,),
            ).fetchone()
        action = "driver_account.updated"
        out_must_change = bool((acc_row or {}).get("must_change_password", False))

    db.audit(
        staff.id,
        action,
        "delivery_driver",
        driver_id,
        new_data={
            "user_id": target_uid,
            "email": acc_row.get("email"),
            "phone": acc_row.get("phone"),
            "is_blocked": acc_row.get("is_blocked"),
            "must_change_password": out_must_change,
        },
    )
    return {
        "success": True,
        "data": {
            "driver_id": driver_id,
            "has_app_account": True,
            "account_email": acc_row.get("email"),
            "account_phone": acc_row.get("phone"),
            "account_blocked": bool(acc_row.get("is_blocked", False)),
            "must_change_password": out_must_change,
            "user_id": target_uid,
        },
    }


# ==================== DRIVER DETAILED STATEMENT & CASH BOX REPORT ====================
@router.get("/{driver_id}/report")
def get_driver_report(
    driver_id: str,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    settlement_status: str = Query(default="all"),
    staff: StaffPrincipal = Depends(require_any_permission("drivers.read", "driver_cashboxes.read")),
) -> dict:
    db.ensure_drivers_schema()
    driver = db.query_one(
        """
        SELECT
          d.*,
          (d.user_id IS NOT NULL) AS has_app_account,
          pr_acc.email AS account_email,
          pr_acc.phone AS account_phone,
          COALESCE(pr_acc.is_blocked, false) AS account_blocked
        FROM public.delivery_drivers d
        LEFT JOIN public.profiles pr_acc ON pr_acc.id = d.user_id
        WHERE d.id = %s
        """,
        (driver_id,),
        actor_id=staff.id,
    )
    if not driver:
        raise HTTPException(status_code=404, detail="الموصل غير موجود")

    dt_from, dt_to = _parse_optional_dates(from_date, to_date)
    clean_status = (settlement_status or "all").strip().lower()
    if clean_status not in ("all", "unsettled", "settled"):
        raise HTTPException(status_code=400, detail="حالة التصفية غير صالحة")

    default_split = load_default_delivery_split(db, actor_id=staff.id)
    cod_expr = _effective_order_cod_sql("o")

    # 1. Live Running Cash Box & Owed-to-Driver Ledger (never misses prior day cash or partial remittances)
    cashbox = _compute_live_driver_cashbox(driver_id, actor_id=staff.id)

    # 2. Filtered Delivered Orders Ledger
    order_conds = ["o.driver_id = %s", "o.status = 'delivered'"]
    order_params: list[Any] = [driver_id]
    if dt_from:
        order_conds.append("COALESCE(o.delivered_at, o.updated_at, o.created_at) >= %s")
        order_params.append(dt_from)
    if dt_to:
        order_conds.append("COALESCE(o.delivered_at, o.updated_at, o.created_at) <= %s")
        order_params.append(dt_to)
    if clean_status == "unsettled":
        order_conds.append("COALESCE(o.driver_settled, false) = false")
    elif clean_status == "settled":
        order_conds.append("COALESCE(o.driver_settled, false) = true")

    orders = db.query(
        f"""
        SELECT
          o.id,
          o.order_number,
          o.status,
          o.payment_method,
          o.payment_status,
          o.subtotal,
          o.shipping_cost,
          o.discount,
          o.total,
          o.driver_delivery_fee,
          o.platform_delivery_fee,
          o.driver_fee_percent,
          {cod_expr}::numeric(12,2) AS cod_box_amount,
          o.cod_collected,
          o.cod_collected_at,
          COALESCE(o.driver_settled, false) AS driver_settled,
          o.driver_settlement_id,
          ds.reference_no AS settlement_reference_no,
          COALESCE(o.delivered_at, o.updated_at, o.created_at) AS delivered_at,
          o.created_at,
          COALESCE(o.shipping_address->>'full_name', p.full_name, 'عميل') AS customer_name,
          COALESCE(o.shipping_address->>'phone', p.phone, '') AS customer_phone,
          COALESCE(o.shipping_address->>'city', '') AS governorate,
          COALESCE(o.shipping_address->>'state', '') AS district
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        LEFT JOIN public.driver_settlements ds ON ds.id = o.driver_settlement_id
        WHERE {' AND '.join(order_conds)}
        ORDER BY COALESCE(o.delivered_at, o.updated_at, o.created_at) DESC
        """,
        tuple(order_params),
        actor_id=staff.id,
    )
    orders_out = serialize_rows(orders)

    period_cod = round(sum(float(o.get("cod_box_amount") or 0) for o in orders_out), 2)
    period_drv = round(sum(float(o.get("driver_delivery_fee") or 0) for o in orders_out), 2)
    period_plat = round(sum(float(o.get("platform_delivery_fee") or 0) for o in orders_out), 2)
    period_summary = {
        "delivered_orders_count": len(orders_out),
        "cod_orders_count": sum(1 for o in orders_out if o.get("payment_method") == "cash"),
        "prepaid_orders_count": sum(1 for o in orders_out if o.get("payment_method") != "cash"),
        "total_orders_amount": round(sum(float(o.get("total") or 0) for o in orders_out), 2),
        "total_shipping_fees": round(sum(float(o.get("shipping_cost") or 0) for o in orders_out), 2),
        "driver_earnings_total": period_drv,
        "platform_share_total": period_plat,
        "cod_collected_total": period_cod,
        "net_to_admin": round(period_cod - period_drv, 2),
    }

    # 3. Active In-Flight Orders assigned to this driver
    active_orders = db.query(
        """
        SELECT
          o.id, o.order_number, o.status, o.payment_method, o.total, o.shipping_cost,
          o.driver_delivery_fee, o.platform_delivery_fee, o.created_at,
          COALESCE(o.shipping_address->>'full_name', p.full_name, 'عميل') AS customer_name,
          COALESCE(o.shipping_address->>'city', '') AS governorate,
          COALESCE(o.shipping_address->>'state', '') AS district
        FROM public.orders o
        LEFT JOIN public.profiles p ON p.id = o.user_id
        WHERE o.driver_id = %s
          AND o.status IN ('pending', 'confirmed', 'processing', 'shipped')
        ORDER BY o.created_at DESC
        """,
        (driver_id,),
        actor_id=staff.id,
    )

    # 4. Historical Settlements & Cashbox Ledger Transactions for this driver
    settlements = db.query(
        """
        SELECT ds.*, pr.full_name AS settled_by_name
        FROM public.driver_settlements ds
        LEFT JOIN public.profiles pr ON pr.id = ds.settled_by
        WHERE ds.driver_id = %s
        ORDER BY ds.settled_at DESC
        LIMIT 50
        """,
        (driver_id,),
        actor_id=staff.id,
    )
    transactions = db.query(
        """
        SELECT
          t.*,
          pr.full_name AS created_by_name,
          ds.reference_no AS settlement_reference_no
        FROM public.driver_cashbox_transactions t
        LEFT JOIN public.profiles pr ON pr.id = t.created_by
        LEFT JOIN public.driver_settlements ds ON ds.id = t.settlement_id
        WHERE t.driver_id = %s
        ORDER BY t.created_at DESC
        LIMIT 100
        """,
        (driver_id,),
        actor_id=staff.id,
    )

    return {
        "success": True,
        "driver": serialize_row(driver),
        "default_split": default_split,
        "cashbox": cashbox,
        "period_summary": period_summary,
        "orders": orders_out,
        "active_orders": serialize_rows(active_orders),
        "settlements": serialize_rows(settlements),
        "transactions": serialize_rows(transactions),
    }


# ==================== DIRECT CASH BOX REMITTANCES & ADMIN PAYOUTS ====================
@router.get("/{driver_id}/cashbox/transactions")
def list_driver_cashbox_transactions(
    driver_id: str,
    limit: int = Query(default=100, ge=1, le=200),
    staff: StaffPrincipal = Depends(require_any_permission("drivers.read", "driver_cashboxes.read")),
) -> dict:
    db.ensure_drivers_schema()
    rows = db.query(
        """
        SELECT
          t.*,
          pr.full_name AS created_by_name,
          ds.reference_no AS settlement_reference_no
        FROM public.driver_cashbox_transactions t
        LEFT JOIN public.profiles pr ON pr.id = t.created_by
        LEFT JOIN public.driver_settlements ds ON ds.id = t.settlement_id
        WHERE t.driver_id = %s
        ORDER BY t.created_at DESC
        LIMIT %s
        """,
        (driver_id, limit),
        actor_id=staff.id,
    )
    cashbox = _compute_live_driver_cashbox(driver_id, actor_id=staff.id)
    return {"success": True, "data": serialize_rows(rows), "cashbox": cashbox}


@router.post("/{driver_id}/cashbox/transactions")
def create_driver_cashbox_transaction(
    driver_id: str,
    payload: DriverCashboxTxPayload,
    staff: StaffPrincipal = Depends(require_permission("drivers.settle")),
) -> dict:
    """Record a direct cash remittance from captain to admin OR a delivery-fee payout from admin to captain."""
    db.ensure_drivers_schema()
    tx_dt = date.today()
    if payload.tx_date and payload.tx_date.strip():
        try:
            tx_dt = date.fromisoformat(payload.tx_date.strip()[:10])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="صيغة تاريخ الحركة غير صالحة (YYYY-MM-DD)") from exc

    amt_dec = _d(payload.amount)
    if amt_dec <= _ZERO:
        raise HTTPException(status_code=400, detail="المبلغ يجب أن يكون أكبر من صفر")
    amt = float(amt_dec)

    method = (payload.payment_method or "cash").strip().lower() or "cash"
    with db.transaction(actor_id=staff.id) as conn:
        driver = conn.execute(
            "SELECT id, code, full_name FROM public.delivery_drivers WHERE id = %s FOR UPDATE",
            (driver_id,),
        ).fetchone()
        if not driver:
            raise HTTPException(status_code=404, detail="الموصل غير موجود")

        # Strict Zero-Error Accounting Guardrails: never allow remitting or paying more than actual open balance
        live_before = _compute_live_driver_cashbox(driver_id, conn=conn, actor_id=staff.id)
        if payload.tx_type == "driver_remittance":
            allowed_remit = _d(live_before["cashbox_remaining"])
            if allowed_remit <= _ZERO:
                raise HTTPException(
                    status_code=400,
                    detail="صندوق هذا الكابتن مُصفّى بالكامل حالياً (0 ر.ي) — لا يمكن تسجيل تسديد كاش بدون رصيد متبقٍ في الصندوق.",
                )
            if amt_dec > allowed_remit:
                raise HTTPException(
                    status_code=400,
                    detail=f"مبلغ التسديد ({amt_dec:,.2f} ر.ي) يتجاوز المبلغ المتبقي فعلياً في صندوق الكابتن ({allowed_remit:,.2f} ر.ي).",
                )
        elif payload.tx_type == "admin_payout":
            allowed_payout = _d(live_before["owed_to_driver_remaining"])
            if allowed_payout <= _ZERO:
                raise HTTPException(
                    status_code=400,
                    detail="لا توجد مستحقات معلّقة لهذا الكابتن حالياً (0 ر.ي) — لا يمكن صرف مبلغ بدون رصيد مستحق.",
                )
            if amt_dec > allowed_payout:
                raise HTTPException(
                    status_code=400,
                    detail=f"مبلغ الصرف ({amt_dec:,.2f} ر.ي) يتجاوز مستحقات الكابتن المعلّقة ({allowed_payout:,.2f} ر.ي).",
                )

        cash_from = amt if payload.tx_type == "driver_remittance" else 0.0
        cash_to = amt if payload.tx_type == "admin_payout" else 0.0
        ref_no = _generate_cashbox_tx_ref(conn, payload.tx_type, tx_dt)
        tx = conn.execute(
            """
            INSERT INTO public.driver_cashbox_transactions (
              reference_no, driver_id, settlement_id, tx_type,
              cash_from_driver, cash_to_driver, earnings_offset,
              payment_method, payment_reference, tx_date, notes, created_by
            )
            VALUES (%s, %s, NULL, %s, %s, %s, 0, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                ref_no,
                driver_id,
                payload.tx_type,
                cash_from,
                cash_to,
                method,
                _clean_text(payload.payment_reference),
                tx_dt,
                _clean_text(payload.notes),
                staff.id,
            ),
        ).fetchone()
        updated_cashbox = _compute_live_driver_cashbox(driver_id, conn=conn, actor_id=staff.id)

    out = serialize_row(tx) or {}
    out["driver_name"] = driver["full_name"]
    out["created_by_name"] = staff.full_name
    db.audit(
        staff.id,
        f"driver_cashbox.{payload.tx_type}",
        "driver_cashbox_transaction",
        tx["id"],
        new_data=out,
    )
    return {"success": True, "data": out, "cashbox": updated_cashbox}


@router.post("/{driver_id}/cashbox/transactions/{tx_id}/reverse")
def reverse_driver_cashbox_transaction(
    driver_id: str,
    tx_id: str,
    payload: DriverCashboxReversePayload,
    staff: StaffPrincipal = Depends(require_permission("drivers.settle")),
) -> dict:
    """Safely void/reverse an erroneous direct cashbox remittance or payout with full audit trail."""
    db.ensure_drivers_schema()
    reason = payload.reason.strip()
    if len(reason) < 3:
        raise HTTPException(status_code=400, detail="يرجى إدخال سبب عكس القيد المحاسبي (3 أحرف على الأقل)")

    with db.transaction(actor_id=staff.id) as conn:
        driver = conn.execute(
            "SELECT id, full_name FROM public.delivery_drivers WHERE id = %s FOR UPDATE",
            (driver_id,),
        ).fetchone()
        if not driver:
            raise HTTPException(status_code=404, detail="الموصل غير موجود")

        tx = conn.execute(
            """
            SELECT * FROM public.driver_cashbox_transactions
            WHERE id = %s AND driver_id = %s
            FOR UPDATE
            """,
            (tx_id, driver_id),
        ).fetchone()
        if not tx:
            raise HTTPException(status_code=404, detail="حركة الصندوق غير موجودة")
        if tx.get("is_voided"):
            raise HTTPException(status_code=400, detail="تم عكس وإلغاء هذه الحركة مسبقاً")
        if tx.get("settlement_id") is not None:
            raise HTTPException(
                status_code=400,
                detail="لا يمكن عكس قيد مرتبط بتصفية صندوق معتمدة مباشرة؛ يُعكس فقط الدفعات المباشرة (تسديد أو صرف).",
            )

        updated = conn.execute(
            """
            UPDATE public.driver_cashbox_transactions
            SET is_voided = true,
                voided_at = NOW(),
                voided_by = %s,
                void_reason = %s
            WHERE id = %s
            RETURNING *
            """,
            (staff.id, reason, tx_id),
        ).fetchone()
        updated_cashbox = _compute_live_driver_cashbox(driver_id, conn=conn, actor_id=staff.id)

    out = serialize_row(updated) or {}
    db.audit(
        staff.id,
        "driver_cashbox.reversed",
        "driver_cashbox_transaction",
        tx_id,
        old_data=serialize_row(tx),
        new_data=out,
    )
    return {"success": True, "data": out, "cashbox": updated_cashbox}


# ==================== END-OF-DAY CASH BOX SETTLEMENT ====================
@router.post("/{driver_id}/settlements")
def create_driver_settlement(
    driver_id: str,
    payload: DriverSettlementCreatePayload,
    staff: StaffPrincipal = Depends(require_permission("drivers.settle")),
) -> dict:
    """Settle unsettled delivered orders in a driver's Cash Box (End-of-Day Handover to Management)."""
    db.ensure_drivers_schema()
    mode = (payload.settlement_mode or "net_deduct").strip().lower()
    if mode not in _SETTLEMENT_MODES:
        raise HTTPException(status_code=400, detail="طريقة التصفية غير صالحة (net_deduct أو gross_handover)")

    settle_date = date.today()
    if payload.settlement_date and payload.settlement_date.strip():
        try:
            settle_date = date.fromisoformat(payload.settlement_date.strip()[:10])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="صيغة تاريخ التصفية غير صالحة (YYYY-MM-DD)") from exc

    clean_order_ids: list[str] | None = None
    if payload.order_ids is not None:
        clean_order_ids = []
        for raw_oid in payload.order_ids:
            val = str(raw_oid or "").strip()
            if not val:
                continue
            if not _UUID_RE.match(val):
                raise HTTPException(status_code=400, detail="معرّف أحد الطلبات غير صالح")
            if val not in clean_order_ids:
                clean_order_ids.append(val)

    cod_expr = _effective_order_cod_sql("o")
    with db.transaction(actor_id=staff.id) as conn:
        driver = conn.execute(
            "SELECT id, code, full_name, phone FROM public.delivery_drivers WHERE id = %s",
            (driver_id,),
        ).fetchone()
        if not driver:
            raise HTTPException(status_code=404, detail="الموصل غير موجود")

        if clean_order_ids:
            orders = conn.execute(
                f"""
                SELECT
                  o.id, o.order_number, o.payment_method, o.payment_status,
                  o.shipping_cost, o.driver_delivery_fee, o.platform_delivery_fee,
                  {cod_expr}::numeric(12,2) AS cod_box_amount
                FROM public.orders o
                WHERE o.driver_id = %s
                  AND o.status = 'delivered'
                  AND COALESCE(o.driver_settled, false) = false
                  AND o.id = ANY(%s::uuid[])
                FOR UPDATE
                """,
                (driver_id, clean_order_ids),
            ).fetchall()
        else:
            orders = conn.execute(
                f"""
                SELECT
                  o.id, o.order_number, o.payment_method, o.payment_status,
                  o.shipping_cost, o.driver_delivery_fee, o.platform_delivery_fee,
                  {cod_expr}::numeric(12,2) AS cod_box_amount
                FROM public.orders o
                WHERE o.driver_id = %s
                  AND o.status = 'delivered'
                  AND COALESCE(o.driver_settled, false) = false
                FOR UPDATE
                """,
                (driver_id,),
            ).fetchall()

        live_before = _compute_live_driver_cashbox(driver_id, conn=conn, actor_id=staff.id)

        if not orders and live_before["cashbox_remaining"] <= 0 and live_before["owed_to_driver_remaining"] <= 0:
            raise HTTPException(
                status_code=400,
                detail="لا توجد طلبات موصلة غير مصفّاة أو أرصدة مفتوحة في صندوق هذا الموصل",
            )

        orders_count = len(orders)
        cod_orders_count = sum(1 for o in orders if (o.get("payment_method") or "").lower() == "cash")
        total_shipping_fees = round(sum(float(o.get("shipping_cost") or 0) for o in orders), 2)
        driver_earnings_total = round(sum(float(o.get("driver_delivery_fee") or 0) for o in orders), 2)
        platform_share_total = round(sum(float(o.get("platform_delivery_fee") or 0) for o in orders), 2)
        cod_collected_total = round(sum(float(o.get("cod_box_amount") or 0) for o in orders), 2)

        # Respect any partial cash remittances or payouts already recorded in the ledger
        live_cod_rem = live_before["cashbox_remaining"]
        live_owed_rem = live_before["owed_to_driver_remaining"]
        if clean_order_ids:
            # Specific subset of orders selected
            expected_handover = (
                round(cod_collected_total - driver_earnings_total, 2)
                if mode == "net_deduct"
                else round(cod_collected_total, 2)
            )
            effective_cod_scope = cod_collected_total
            effective_earn_scope = driver_earnings_total
        else:
            expected_handover = (
                round(live_cod_rem - live_owed_rem, 2)
                if mode == "net_deduct"
                else round(live_cod_rem, 2)
            )
            effective_cod_scope = live_cod_rem
            effective_earn_scope = live_owed_rem

        actual_received = (
            round(float(payload.actual_cash_received), 2)
            if payload.actual_cash_received is not None
            else expected_handover
        )
        variance_amount = round(actual_received - expected_handover, 2)
        ref_no = _generate_settlement_ref(conn, settle_date)

        settlement = conn.execute(
            """
            INSERT INTO public.driver_settlements (
              reference_no, driver_id, settlement_date, settlement_mode,
              orders_count, cod_orders_count, total_shipping_fees,
              driver_earnings_total, platform_share_total, cod_collected_total,
              net_handover_to_admin, actual_cash_received, variance_amount,
              notes, settled_by, settled_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            RETURNING *
            """,
            (
                ref_no,
                driver_id,
                settle_date,
                mode,
                orders_count,
                cod_orders_count,
                total_shipping_fees,
                driver_earnings_total,
                platform_share_total,
                cod_collected_total,
                expected_handover,
                actual_received,
                variance_amount,
                _clean_text(payload.notes),
                staff.id,
            ),
        ).fetchone()

        # Record corresponding double-entry transaction in driver_cashbox_transactions
        if mode == "net_deduct":
            tx_type = "settlement_net_deduct"
            offset_amt = round(min(effective_cod_scope, effective_earn_scope), 2)
            cash_from = round(actual_received, 2) if actual_received > 0 else 0.0
            cash_to = round(abs(actual_received), 2) if actual_received < 0 else 0.0
        else:
            tx_type = "settlement_gross_handover"
            offset_amt = 0.0
            cash_from = round(max(0.0, actual_received), 2)
            cash_to = round(effective_earn_scope, 2) if payload.pay_driver_earnings_now else 0.0

        conn.execute(
            """
            INSERT INTO public.driver_cashbox_transactions (
              reference_no, driver_id, settlement_id, tx_type,
              cash_from_driver, cash_to_driver, earnings_offset,
              payment_method, tx_date, notes, created_by
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'cash', %s, %s, %s)
            """,
            (
                f"CBX-{ref_no}",
                driver_id,
                settlement["id"],
                tx_type,
                cash_from,
                cash_to,
                offset_amt,
                settle_date,
                _clean_text(payload.notes),
                staff.id,
            ),
        )

        settled_ids = [o["id"] for o in orders]
        if settled_ids:
            conn.execute(
                """
                UPDATE public.orders
                SET
                  driver_settled = true,
                  driver_settlement_id = %s,
                  payment_status = CASE
                    WHEN payment_method = 'cash' AND payment_status = 'pending' THEN 'paid'
                    ELSE payment_status
                  END,
                  payment_verified_at = CASE
                    WHEN payment_method = 'cash' AND payment_verified_at IS NULL THEN NOW()
                    ELSE payment_verified_at
                  END,
                  payment_verified_by = CASE
                    WHEN payment_method = 'cash' AND payment_verified_by IS NULL THEN %s
                    ELSE payment_verified_by
                  END,
                  updated_at = NOW()
                WHERE id = ANY(%s::uuid[])
                """,
                (settlement["id"], staff.id, settled_ids),
            )
        live_after = _compute_live_driver_cashbox(driver_id, conn=conn, actor_id=staff.id)

    out = serialize_row(settlement) or {}
    out["driver_name"] = driver["full_name"]
    out["driver_code"] = driver.get("code")
    out["settled_by_name"] = staff.full_name
    out["order_numbers"] = [o.get("order_number") for o in orders]
    out["cashbox_after"] = live_after
    db.audit(
        staff.id,
        "driver.settlement_created",
        "driver_settlement",
        settlement["id"],
        new_data=out,
    )
    return {"success": True, "data": out}
