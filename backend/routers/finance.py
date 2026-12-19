"""Zero-Error Double-Entry Finance, Accounting, Treasury, Expenses & Supplier Payables router."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from backend.db import db
from backend.helpers import serialize_row, serialize_rows
from backend.security import StaffPrincipal, require_permission

router = APIRouter(prefix="/api/finance", tags=["Finance & Accounting"])

_ZERO = Decimal("0.00")
_CENT = Decimal("0.01")

_EXPENSE_CATEGORY_ACCOUNTS: dict[str, str] = {
    "operations": "5100",
    "salaries": "5100",
    "rent": "5100",
    "utilities": "5100",
    "marketing": "5200",
    "packaging": "5300",
    "logistics": "5300",
    "other": "5100",
}

_PAYMENT_TREASURY_ACCOUNTS: dict[str, str] = {
    "cash": "1010",
    "kuraimi": "1020",
    "bank": "1020",
    "bank_transfer": "1020",
    "wallet": "1020",
    "jawali": "1020",
    "one_cash": "1020",
    "floosak": "1020",
    "mobile_money": "1020",
}


def _d(val: Any) -> Decimal:
    if val is None or val == "":
        return _ZERO
    return Decimal(str(val)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _clean_text(val: Optional[str]) -> Optional[str]:
    if val is None:
        return None
    s = val.strip()
    return s if s else None


def _parse_window(days: int, from_date: Optional[str], to_date: Optional[str]) -> tuple[datetime, datetime, date, date]:
    now = datetime.now(timezone.utc)
    try:
        dt_to = (
            datetime.fromisoformat(to_date.strip().replace("Z", "+00:00"))
            if to_date and to_date.strip()
            else now
        )
        if dt_to.tzinfo is None:
            dt_to = dt_to.replace(tzinfo=timezone.utc)
        if to_date and len(to_date.strip()) == 10:
            dt_to = dt_to.replace(hour=23, minute=59, second=59, microsecond=999999)

        dt_from = (
            datetime.fromisoformat(from_date.strip().replace("Z", "+00:00"))
            if from_date and from_date.strip()
            else (dt_to - timedelta(days=days))
        )
        if dt_from.tzinfo is None:
            dt_from = dt_from.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="صيغة التاريخ غير صالحة (المطلوب YYYY-MM-DD)") from exc

    if dt_from > dt_to:
        raise HTTPException(status_code=400, detail="تاريخ البداية يجب أن يكون أقدم من تاريخ النهاية")
    return dt_from, dt_to, dt_from.date(), dt_to.date()


class ExpenseCreatePayload(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    category: str = Field(default="operations")
    amount: float = Field(..., gt=0)
    payment_method: str = Field(default="cash")
    expense_date: Optional[str] = None
    reference_no: Optional[str] = None
    notes: Optional[str] = None


class VoidReasonPayload(BaseModel):
    reason: str = Field(..., min_length=3, max_length=300)


class SupplierPayoutPayload(BaseModel):
    supplier_id: str = Field(..., min_length=10)
    amount: float = Field(..., gt=0)
    payment_method: str = Field(default="cash")
    payment_reference: Optional[str] = None
    payout_date: Optional[str] = None
    notes: Optional[str] = None


class JournalLineInput(BaseModel):
    account_code: str = Field(..., min_length=2, max_length=20)
    debit: float = Field(default=0, ge=0)
    credit: float = Field(default=0, ge=0)
    memo: Optional[str] = None


class JournalEntryCreatePayload(BaseModel):
    description: str = Field(..., min_length=3, max_length=300)
    entry_date: Optional[str] = None
    entry_type: str = Field(default="manual")
    lines: list[JournalLineInput] = Field(..., min_length=2)


def _generate_seq_ref(conn: Any, table: str, col: str, prefix_tag: str, dt: date) -> str:
    prefix = f"{prefix_tag}-{dt.strftime('%Y%m%d')}-"
    row = conn.execute(
        f"SELECT COUNT(*)::int AS cnt FROM public.{table} WHERE {col} LIKE %s",
        (f"{prefix}%",),
    ).fetchone()
    seq = int((row or {}).get("cnt") or 0) + 1
    for attempt in range(50):
        candidate = f"{prefix}{seq + attempt:04d}"
        exists = conn.execute(f"SELECT 1 FROM public.{table} WHERE {col} = %s", (candidate,)).fetchone()
        if not exists:
            return candidate
    return f"{prefix}{uuid.uuid4().hex[:4].upper()}"


def _post_balanced_journal_entry(
    conn: Any,
    *,
    entry_date: date,
    entry_type: str,
    description: str,
    lines: list[tuple[str, Decimal, Decimal, str | None]],
    actor_id: str,
    reference_type: str | None = None,
    reference_id: str | None = None,
    reverses_entry_id: str | None = None,
) -> dict[str, Any]:
    """Post an immutable, strictly balanced double-entry journal entry (SUM(debit) == SUM(credit) > 0)."""
    if len(lines) < 2:
        raise HTTPException(status_code=400, detail="القيد المحاسبي المزدوج يجب أن يحتوي على طرفين على الأقل (مدين ودائن)")

    total_debit = _ZERO
    total_credit = _ZERO
    normalized_lines: list[tuple[str, Decimal, Decimal, str | None]] = []

    for code, dr_raw, cr_raw, memo in lines:
        dr = _d(dr_raw)
        cr = _d(cr_raw)
        if (dr > _ZERO and cr > _ZERO) or (dr == _ZERO and cr == _ZERO):
            raise HTTPException(
                status_code=400,
                detail="كل سطر في القيد يجب أن يحتوي على مبلغ إما في خانة المدين فقط أو في خانة الدائن فقط",
            )
        total_debit = (total_debit + dr).quantize(_CENT, rounding=ROUND_HALF_UP)
        total_credit = (total_credit + cr).quantize(_CENT, rounding=ROUND_HALF_UP)
        normalized_lines.append((code.strip(), dr, cr, _clean_text(memo)))

    if total_debit <= _ZERO or total_debit != total_credit:
        diff = (total_debit - total_credit).quantize(_CENT, rounding=ROUND_HALF_UP)
        raise HTTPException(
            status_code=400,
            detail=f"القيد غير متوازن محاسبياً! إجمالي المدين ({total_debit:,.2f}) لا يساوي إجمالي الدائن ({total_credit:,.2f}) — الفرق: {diff:,.2f}",
        )

    codes = list({c for c, _, _, _ in normalized_lines})
    acct_rows = conn.execute(
        "SELECT id::text AS id, code, name_ar FROM public.finance_accounts WHERE code = ANY(%s) AND is_active = true",
        (codes,),
    ).fetchall()
    acct_map = {str(r["code"]): str(r["id"]) for r in acct_rows}
    missing = [c for c in codes if c not in acct_map]
    if missing:
        raise HTTPException(status_code=400, detail=f"رموز حسابات غير موجودة في دليل الحسابات: {', '.join(missing)}")

    entry_no = _generate_seq_ref(conn, "finance_journal_entries", "entry_no", "JE", entry_date)
    entry = conn.execute(
        """
        INSERT INTO public.finance_journal_entries (
          entry_no, entry_date, entry_type, reference_type, reference_id,
          description, total_debit, total_credit, reverses_entry_id, created_by
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            entry_no,
            entry_date,
            entry_type,
            reference_type,
            reference_id,
            description.strip(),
            total_debit,
            total_credit,
            reverses_entry_id,
            actor_id,
        ),
    ).fetchone()

    for code, dr, cr, memo in normalized_lines:
        conn.execute(
            """
            INSERT INTO public.finance_journal_lines (entry_id, account_id, debit, credit, memo)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (entry["id"], acct_map[code], dr, cr, memo),
        )

    return serialize_row(entry) or {}


def _compute_supplier_payables(actor_id: str, supplier_id: str | None = None, conn: Any | None = None) -> list[dict[str, Any]]:
    """Compute exact per-supplier COGS payable, payouts made, and remaining balance using Decimal precision."""
    sup_where = "WHERE s.id = %s" if supplier_id else ""
    params = (supplier_id,) if supplier_id else None
    sql = f"""
        WITH sold_cogs AS (
          SELECT
            p.supplier_id,
            COUNT(DISTINCT o.id)::int AS orders_count,
            COALESCE(SUM(oi.quantity), 0)::int AS units_sold,
            COALESCE(SUM(oi.price * oi.quantity), 0)::numeric(14,2) AS retail_sales_total,
            COALESCE(SUM(COALESCE(p.cost_price, 0) * oi.quantity), 0)::numeric(14,2) AS cogs_payable_total
          FROM public.order_items oi
          JOIN public.orders o ON o.id = oi.order_id
          JOIN public.products p ON p.id = oi.product_id
          WHERE p.supplier_id IS NOT NULL
            AND o.status NOT IN ('cancelled', 'refunded')
          GROUP BY p.supplier_id
        ),
        paid_totals AS (
          SELECT
            sp.supplier_id,
            COUNT(*)::int AS payouts_count,
            COALESCE(SUM(sp.amount), 0)::numeric(14,2) AS paid_total,
            MAX(sp.payout_date) AS last_payout_date
          FROM public.supplier_payouts sp
          WHERE COALESCE(sp.is_voided, false) = false
          GROUP BY sp.supplier_id
        )
        SELECT
          s.id::text AS id,
          s.name,
          s.store_name,
          s.phone,
          s.store_address,
          s.is_active,
          COALESCE(sc.orders_count, 0)::int AS orders_count,
          COALESCE(sc.units_sold, 0)::int AS units_sold,
          COALESCE(sc.retail_sales_total, 0)::numeric(14,2) AS retail_sales_total,
          COALESCE(sc.cogs_payable_total, 0)::numeric(14,2) AS cogs_payable_total,
          COALESCE(pt.payouts_count, 0)::int AS payouts_count,
          COALESCE(pt.paid_total, 0)::numeric(14,2) AS paid_total,
          pt.last_payout_date
        FROM public.suppliers s
        LEFT JOIN sold_cogs sc ON sc.supplier_id = s.id
        LEFT JOIN paid_totals pt ON pt.supplier_id = s.id
        {sup_where}
        ORDER BY (COALESCE(sc.cogs_payable_total, 0) - COALESCE(pt.paid_total, 0)) DESC, s.name ASC
    """
    rows = (
        conn.execute(sql, params).fetchall()
        if conn is not None
        else db.query(sql, params, actor_id=actor_id)
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        item = serialize_row(r) or {}
        earned = _d(item.get("cogs_payable_total"))
        paid = _d(item.get("paid_total"))
        retail = _d(item.get("retail_sales_total"))
        raw_rem = (earned - paid).quantize(_CENT, rounding=ROUND_HALF_UP)
        remaining = raw_rem if raw_rem > _ZERO else _ZERO
        overpaid = (-raw_rem) if raw_rem < _ZERO else _ZERO
        margin = (retail - earned).quantize(_CENT, rounding=ROUND_HALF_UP)
        item["retail_sales_total"] = float(retail)
        item["cogs_payable_total"] = float(earned)
        item["paid_total"] = float(paid)
        item["remaining_payable"] = float(remaining)
        item["overpaid_amount"] = float(overpaid)
        item["estimated_store_margin"] = float(margin)
        out.append(item)
    return out


# ==================== 1. EXECUTIVE FINANCIAL OVERVIEW & ZERO-ERROR RECONCILIATION ====================
@router.get("/overview")
def get_finance_overview(
    response: Response,
    days: int = Query(default=30, ge=1, le=730),
    from_date: Optional[str] = Query(default=None),
    to_date: Optional[str] = Query(default=None),
    staff: StaffPrincipal = Depends(require_permission("finance.read")),
) -> dict[str, Any]:
    """Comprehensive P&L, Treasury Liquidity, Payables, Trial Balance & Zero-Error Accounting Audit."""
    response.headers["Cache-Control"] = "private, no-store"
    db.ensure_finance_schema()
    dt_from, dt_to, d_from, d_to = _parse_window(days, from_date, to_date)

    # 1. Period Income Statement (Orders + Delivery Split + COGS)
    ord_period = db.query_one(
        """
        SELECT
          COUNT(*) FILTER (WHERE status NOT IN ('cancelled', 'refunded'))::int AS valid_orders_count,
          COUNT(*) FILTER (WHERE status = 'delivered')::int AS delivered_orders_count,
          COUNT(*) FILTER (WHERE status IN ('cancelled', 'refunded'))::int AS cancelled_or_refunded_count,
          COALESCE(SUM(subtotal) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0)::numeric(14,2) AS product_sales_gross,
          COALESCE(SUM(discount) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0)::numeric(14,2) AS discounts_total,
          COALESCE(SUM(shipping_cost) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0)::numeric(14,2) AS shipping_collected_total,
          COALESCE(SUM(driver_delivery_fee) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0)::numeric(14,2) AS driver_delivery_share_total,
          COALESCE(SUM(platform_delivery_fee) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0)::numeric(14,2) AS platform_delivery_revenue,
          COALESCE(SUM(shipping_cost - driver_delivery_fee - platform_delivery_fee) FILTER (WHERE status NOT IN ('cancelled', 'refunded') AND driver_id IS NULL), 0)::numeric(14,2) AS unassigned_shipping_revenue,
          COALESCE(SUM(total) FILTER (WHERE status NOT IN ('cancelled', 'refunded')), 0)::numeric(14,2) AS gross_billed_total,
          COALESCE(SUM(total) FILTER (WHERE status = 'refunded'), 0)::numeric(14,2) AS refunded_total
        FROM public.orders
        WHERE created_at >= %s AND created_at <= %s
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    ) or {}

    cogs_row = db.query_one(
        """
        SELECT
          COALESCE(SUM(COALESCE(p.cost_price, 0) * oi.quantity), 0)::numeric(14,2) AS cogs_total,
          COALESCE(SUM(oi.quantity), 0)::int AS units_sold
        FROM public.order_items oi
        JOIN public.orders o ON o.id = oi.order_id
        LEFT JOIN public.products p ON p.id = oi.product_id
        WHERE o.created_at >= %s AND o.created_at <= %s
          AND o.status NOT IN ('cancelled', 'refunded')
        """,
        (dt_from, dt_to),
        actor_id=staff.id,
    ) or {}

    exp_period_rows = db.query(
        """
        SELECT
          category,
          COUNT(*)::int AS count,
          COALESCE(SUM(amount), 0)::numeric(14,2) AS total
        FROM public.finance_expenses
        WHERE COALESCE(is_voided, false) = false
          AND expense_date >= %s AND expense_date <= %s
        GROUP BY category
        ORDER BY total DESC
        """,
        (d_from, d_to),
        actor_id=staff.id,
    )

    product_sales_gross = _d(ord_period.get("product_sales_gross"))
    discounts_total = _d(ord_period.get("discounts_total"))
    net_product_sales = (product_sales_gross - discounts_total).quantize(_CENT, rounding=ROUND_HALF_UP)
    shipping_collected = _d(ord_period.get("shipping_collected_total"))
    driver_delivery_share = _d(ord_period.get("driver_delivery_share_total"))
    platform_delivery_rev = (
        _d(ord_period.get("platform_delivery_revenue")) + _d(ord_period.get("unassigned_shipping_revenue"))
    ).quantize(_CENT, rounding=ROUND_HALF_UP)
    total_net_revenue = (net_product_sales + platform_delivery_rev).quantize(_CENT, rounding=ROUND_HALF_UP)
    cogs_total = _d(cogs_row.get("cogs_total"))
    gross_profit = (total_net_revenue - cogs_total).quantize(_CENT, rounding=ROUND_HALF_UP)
    operating_expenses_total = sum((_d(r.get("total")) for r in exp_period_rows), _ZERO).quantize(_CENT, rounding=ROUND_HALF_UP)
    net_profit = (gross_profit - operating_expenses_total).quantize(_CENT, rounding=ROUND_HALF_UP)

    gross_margin_pct = (
        round(float((gross_profit / total_net_revenue) * Decimal("100")), 2)
        if total_net_revenue > _ZERO
        else 0.0
    )
    net_margin_pct = (
        round(float((net_profit / total_net_revenue) * Decimal("100")), 2)
        if total_net_revenue > _ZERO
        else 0.0
    )

    # 2. All-Time Live Treasury & Cash Flow Position
    bank_in_row = db.query_one(
        """
        SELECT
          COALESCE(SUM(total) FILTER (WHERE payment_method <> 'cash' AND payment_status = 'paid' AND status NOT IN ('cancelled', 'refunded')), 0)::numeric(14,2) AS prepaid_paid_in,
          COALESCE(SUM(total) FILTER (WHERE payment_method = 'cash' AND driver_id IS NULL AND payment_status = 'paid' AND status NOT IN ('cancelled', 'refunded')), 0)::numeric(14,2) AS direct_cash_paid_in,
          COALESCE(SUM(total) FILTER (WHERE payment_status = 'awaiting_verification' AND status NOT IN ('cancelled', 'refunded')), 0)::numeric(14,2) AS awaiting_verification_total,
          COALESCE(SUM(total) FILTER (WHERE payment_status = 'pending' AND status NOT IN ('cancelled', 'refunded', 'delivered')), 0)::numeric(14,2) AS pending_inflight_receivables
        FROM public.orders
        """,
        actor_id=staff.id,
    ) or {}

    driver_flows = db.query_one(
        """
        SELECT
          COALESCE(SUM(cash_from_driver) FILTER (WHERE payment_method = 'cash'), 0)::numeric(14,2) AS from_drivers_cash,
          COALESCE(SUM(cash_from_driver) FILTER (WHERE payment_method <> 'cash'), 0)::numeric(14,2) AS from_drivers_bank,
          COALESCE(SUM(cash_to_driver) FILTER (WHERE payment_method = 'cash'), 0)::numeric(14,2) AS to_drivers_cash,
          COALESCE(SUM(cash_to_driver) FILTER (WHERE payment_method <> 'cash'), 0)::numeric(14,2) AS to_drivers_bank
        FROM public.driver_cashbox_transactions
        WHERE COALESCE(is_voided, false) = false
        """,
        actor_id=staff.id,
    ) or {}

    exp_all_row = db.query_one(
        """
        SELECT
          COALESCE(SUM(amount) FILTER (WHERE payment_method = 'cash'), 0)::numeric(14,2) AS expenses_cash,
          COALESCE(SUM(amount) FILTER (WHERE payment_method <> 'cash'), 0)::numeric(14,2) AS expenses_bank
        FROM public.finance_expenses
        WHERE COALESCE(is_voided, false) = false
        """,
        actor_id=staff.id,
    ) or {}

    sup_pay_all_row = db.query_one(
        """
        SELECT
          COALESCE(SUM(amount) FILTER (WHERE payment_method = 'cash'), 0)::numeric(14,2) AS sup_payouts_cash,
          COALESCE(SUM(amount) FILTER (WHERE payment_method <> 'cash'), 0)::numeric(14,2) AS sup_payouts_bank
        FROM public.supplier_payouts
        WHERE COALESCE(is_voided, false) = false
        """,
        actor_id=staff.id,
    ) or {}

    cash_treasury = (
        _d(bank_in_row.get("direct_cash_paid_in"))
        + _d(driver_flows.get("from_drivers_cash"))
        - _d(driver_flows.get("to_drivers_cash"))
        - _d(exp_all_row.get("expenses_cash"))
        - _d(sup_pay_all_row.get("sup_payouts_cash"))
    ).quantize(_CENT, rounding=ROUND_HALF_UP)

    bank_wallet_treasury = (
        _d(bank_in_row.get("prepaid_paid_in"))
        + _d(driver_flows.get("from_drivers_bank"))
        - _d(driver_flows.get("to_drivers_bank"))
        - _d(exp_all_row.get("expenses_bank"))
        - _d(sup_pay_all_row.get("sup_payouts_bank"))
    ).quantize(_CENT, rounding=ROUND_HALF_UP)

    total_liquid_treasury = (cash_treasury + bank_wallet_treasury).quantize(_CENT, rounding=ROUND_HALF_UP)

    # 3. Live Driver Cashboxes Reconciliation (per driver — catches any anomaly!)
    drv_rows = db.query(
        """
        WITH ord AS (
          SELECT
            o.driver_id,
            COALESCE(SUM(CASE WHEN o.payment_method = 'cash' THEN COALESCE(NULLIF(o.cod_amount, 0), o.total, 0) ELSE 0 END), 0)::numeric(14,2) AS cod_in,
            COALESCE(SUM(o.driver_delivery_fee), 0)::numeric(14,2) AS earnings_in
          FROM public.orders o
          WHERE o.driver_id IS NOT NULL AND o.status = 'delivered'
          GROUP BY o.driver_id
        ),
        tx AS (
          SELECT
            t.driver_id,
            COALESCE(SUM(t.cash_from_driver), 0)::numeric(14,2) AS paid_by_drv,
            COALESCE(SUM(t.cash_to_driver), 0)::numeric(14,2) AS paid_to_drv,
            COALESCE(SUM(t.earnings_offset), 0)::numeric(14,2) AS offset_amt
          FROM public.driver_cashbox_transactions t
          WHERE COALESCE(t.is_voided, false) = false
          GROUP BY t.driver_id
        )
        SELECT
          d.id::text AS driver_id,
          d.code AS driver_code,
          d.full_name AS driver_name,
          COALESCE(ord.cod_in, 0) AS cod_in,
          COALESCE(ord.earnings_in, 0) AS earnings_in,
          COALESCE(tx.paid_by_drv, 0) AS paid_by_drv,
          COALESCE(tx.paid_to_drv, 0) AS paid_to_drv,
          COALESCE(tx.offset_amt, 0) AS offset_amt
        FROM public.delivery_drivers d
        LEFT JOIN ord ON ord.driver_id = d.id
        LEFT JOIN tx ON tx.driver_id = d.id
        ORDER BY d.full_name ASC
        """,
        actor_id=staff.id,
    )
    in_driver_cashboxes = _ZERO
    drivers_payable_remaining = _ZERO
    driver_anomalies: list[dict[str, Any]] = []
    for dr in drv_rows:
        cod_in = _d(dr.get("cod_in"))
        earn_in = _d(dr.get("earnings_in"))
        paid_by = _d(dr.get("paid_by_drv"))
        paid_to = _d(dr.get("paid_to_drv"))
        off = _d(dr.get("offset_amt"))
        raw_cod = (cod_in - paid_by - off).quantize(_CENT, rounding=ROUND_HALF_UP)
        raw_earn = (earn_in - paid_to - off).quantize(_CENT, rounding=ROUND_HALF_UP)
        if raw_cod > _ZERO:
            in_driver_cashboxes = (in_driver_cashboxes + raw_cod).quantize(_CENT, rounding=ROUND_HALF_UP)
        elif raw_cod < _ZERO:
            driver_anomalies.append({
                "driver_id": dr["driver_id"],
                "driver_code": dr.get("driver_code"),
                "driver_name": dr.get("driver_name"),
                "type": "over_remitted_cod",
                "amount": float(-raw_cod),
                "message": f"تسديد كاش زائد بمقدار {(-raw_cod):,.2f} ر.ي في حساب الكابتن {dr.get('driver_name')}",
            })
        if raw_earn > _ZERO:
            drivers_payable_remaining = (drivers_payable_remaining + raw_earn).quantize(_CENT, rounding=ROUND_HALF_UP)
        elif raw_earn < _ZERO:
            driver_anomalies.append({
                "driver_id": dr["driver_id"],
                "driver_code": dr.get("driver_code"),
                "driver_name": dr.get("driver_name"),
                "type": "over_paid_earnings",
                "amount": float(-raw_earn),
                "message": f"صرف مستحقات زائد بمقدار {(-raw_earn):,.2f} ر.ي في حساب الكابتن {dr.get('driver_name')}",
            })

    # 4. Supplier Payables & Inventory Asset Valuation
    suppliers_ledger = _compute_supplier_payables(staff.id)
    supplier_cogs_total = sum((_d(s["cogs_payable_total"]) for s in suppliers_ledger), _ZERO).quantize(_CENT, rounding=ROUND_HALF_UP)
    supplier_paid_total = sum((_d(s["paid_total"]) for s in suppliers_ledger), _ZERO).quantize(_CENT, rounding=ROUND_HALF_UP)
    supplier_payable_remaining = sum((_d(s["remaining_payable"]) for s in suppliers_ledger), _ZERO).quantize(_CENT, rounding=ROUND_HALF_UP)
    supplier_overpaid_total = sum((_d(s["overpaid_amount"]) for s in suppliers_ledger), _ZERO).quantize(_CENT, rounding=ROUND_HALF_UP)

    inv_row = db.query_one(
        """
        SELECT
          COALESCE(SUM(COALESCE(stock, 0) * COALESCE(cost_price, 0)), 0)::numeric(14,2) AS inventory_cost_value,
          COALESCE(SUM(COALESCE(stock, 0) * COALESCE(sale_price, price, 0)), 0)::numeric(14,2) AS inventory_retail_value,
          COALESCE(SUM(COALESCE(stock, 0)), 0)::int AS total_units_in_stock
        FROM public.products
        WHERE is_active = true
        """,
        actor_id=staff.id,
    ) or {}

    # 5. Double-Entry Journal Trial Balance Check
    journal_check = db.query_one(
        """
        SELECT
          COUNT(DISTINCT e.id)::int AS entries_count,
          COALESCE(SUM(l.debit), 0)::numeric(14,2) AS total_debit,
          COALESCE(SUM(l.credit), 0)::numeric(14,2) AS total_credit
        FROM public.finance_journal_entries e
        JOIN public.finance_journal_lines l ON l.entry_id = e.id
        """,
        actor_id=staff.id,
    ) or {}
    j_dr = _d(journal_check.get("total_debit"))
    j_cr = _d(journal_check.get("total_credit"))
    j_diff = (j_dr - j_cr).quantize(_CENT, rounding=ROUND_HALF_UP)

    # 6. Zero-Error Automated Reconciliation Audit
    shipping_split_diff = (shipping_collected - (driver_delivery_share + platform_delivery_rev)).quantize(_CENT, rounding=ROUND_HALF_UP)
    pnl_identity_diff = ((total_net_revenue - cogs_total - operating_expenses_total) - net_profit).quantize(_CENT, rounding=ROUND_HALF_UP)

    checks = [
        {
            "key": "double_entry_trial_balance",
            "label": "توازن ميزان المراجعة والقيود المزدوجة (المدين = الدائن)",
            "ok": j_diff == _ZERO,
            "discrepancy": float(j_diff),
            "detail": f"المدين: {j_dr:,.2f} • الدائن: {j_cr:,.2f}",
        },
        {
            "key": "income_statement_identity",
            "label": "مطابقة معادلة قائمة الدخل وصافي الربح المحاسبي",
            "ok": pnl_identity_diff == _ZERO,
            "discrepancy": float(pnl_identity_diff),
            "detail": f"صافي الربح: {net_profit:,.2f} ر.ي",
        },
        {
            "key": "shipping_split_integrity",
            "label": "مطابقة تقسيم رسوم التوصيل (حصة الكابتن + حصة الإدارة = الإجمالي)",
            "ok": shipping_split_diff == _ZERO,
            "discrepancy": float(shipping_split_diff),
            "detail": f"رسوم التوصيل: {shipping_collected:,.2f} • كباتن: {driver_delivery_share:,.2f} • إدارة: {platform_delivery_rev:,.2f}",
        },
        {
            "key": "driver_cashbox_integrity",
            "label": "سلامة صناديق الكباتن (عدم وجود تسديد أو صرف زائد)",
            "ok": len(driver_anomalies) == 0,
            "discrepancy": float(sum((_d(a["amount"]) for a in driver_anomalies), _ZERO)),
            "detail": "جميع صناديق الكباتن سليمة ومتطابقة" if not driver_anomalies else f"يوجد {len(driver_anomalies)} حركة زائدة تحتاج عكس قيد",
        },
        {
            "key": "supplier_payables_integrity",
            "label": "سلامة ذمم وسدادات الموردين (عدم وجود سداد زائد)",
            "ok": supplier_overpaid_total == _ZERO,
            "discrepancy": float(supplier_overpaid_total),
            "detail": f"المستحق المتبقي للموردين: {supplier_payable_remaining:,.2f} ر.ي",
        },
    ]
    all_checks_ok = all(c["ok"] for c in checks)

    return {
        "success": True,
        "period": {
            "days": days,
            "from": d_from.isoformat(),
            "to": d_to.isoformat(),
        },
        "income_statement": {
            "valid_orders_count": int(ord_period.get("valid_orders_count") or 0),
            "delivered_orders_count": int(ord_period.get("delivered_orders_count") or 0),
            "cancelled_or_refunded_count": int(ord_period.get("cancelled_or_refunded_count") or 0),
            "units_sold": int(cogs_row.get("units_sold") or 0),
            "product_sales_gross": float(product_sales_gross),
            "discounts_total": float(discounts_total),
            "net_product_sales": float(net_product_sales),
            "shipping_collected_total": float(shipping_collected),
            "driver_delivery_share_total": float(driver_delivery_share),
            "platform_delivery_revenue": float(platform_delivery_rev),
            "total_net_revenue": float(total_net_revenue),
            "cogs_total": float(cogs_total),
            "gross_profit": float(gross_profit),
            "gross_margin_pct": gross_margin_pct,
            "operating_expenses_total": float(operating_expenses_total),
            "expenses_by_category": serialize_rows(exp_period_rows),
            "net_profit": float(net_profit),
            "net_margin_pct": net_margin_pct,
            "refunded_total": float(_d(ord_period.get("refunded_total"))),
        },
        "treasury": {
            "cash_treasury_balance": float(cash_treasury),
            "bank_wallet_balance": float(bank_wallet_treasury),
            "total_liquid_treasury": float(total_liquid_treasury),
            "in_driver_cashboxes": float(in_driver_cashboxes),
            "awaiting_verification_total": float(_d(bank_in_row.get("awaiting_verification_total"))),
            "pending_inflight_receivables": float(_d(bank_in_row.get("pending_inflight_receivables"))),
        },
        "liabilities_and_assets": {
            "supplier_cogs_total": float(supplier_cogs_total),
            "supplier_paid_total": float(supplier_paid_total),
            "supplier_payable_remaining": float(supplier_payable_remaining),
            "drivers_payable_remaining": float(drivers_payable_remaining),
            "total_liabilities": float((supplier_payable_remaining + drivers_payable_remaining).quantize(_CENT, rounding=ROUND_HALF_UP)),
            "inventory_cost_value": float(_d(inv_row.get("inventory_cost_value"))),
            "inventory_retail_value": float(_d(inv_row.get("inventory_retail_value"))),
            "total_units_in_stock": int(inv_row.get("total_units_in_stock") or 0),
        },
        "suppliers_ledger": suppliers_ledger,
        "driver_anomalies": driver_anomalies,
        "journal_summary": {
            "entries_count": int(journal_check.get("entries_count") or 0),
            "total_debit": float(j_dr),
            "total_credit": float(j_cr),
            "difference": float(j_diff),
        },
        "accounting_audit": {
            "zero_error_verified": all_checks_ok,
            "checks": checks,
        },
    }


# ==================== 2. CHART OF ACCOUNTS & TRIAL BALANCE ====================
@router.get("/accounts")
def list_finance_accounts(
    staff: StaffPrincipal = Depends(require_permission("finance.read")),
) -> dict[str, Any]:
    db.ensure_finance_schema()
    rows = db.query(
        """
        SELECT
          a.id::text AS id,
          a.code,
          a.name_ar,
          a.name_en,
          a.account_type,
          a.normal_side,
          a.is_system,
          a.is_active,
          COALESCE(SUM(l.debit), 0)::numeric(14,2) AS total_debit,
          COALESCE(SUM(l.credit), 0)::numeric(14,2) AS total_credit
        FROM public.finance_accounts a
        LEFT JOIN public.finance_journal_lines l ON l.account_id = a.id
        GROUP BY a.id
        ORDER BY a.code ASC
        """,
        actor_id=staff.id,
    )
    out = []
    grand_dr = _ZERO
    grand_cr = _ZERO
    for r in rows:
        item = serialize_row(r) or {}
        dr = _d(item.get("total_debit"))
        cr = _d(item.get("total_credit"))
        grand_dr = (grand_dr + dr).quantize(_CENT, rounding=ROUND_HALF_UP)
        grand_cr = (grand_cr + cr).quantize(_CENT, rounding=ROUND_HALF_UP)
        bal = (dr - cr) if item.get("normal_side") == "debit" else (cr - dr)
        item["total_debit"] = float(dr)
        item["total_credit"] = float(cr)
        item["balance"] = float(bal.quantize(_CENT, rounding=ROUND_HALF_UP))
        out.append(item)
    return {
        "success": True,
        "data": out,
        "trial_balance": {
            "total_debit": float(grand_dr),
            "total_credit": float(grand_cr),
            "difference": float((grand_dr - grand_cr).quantize(_CENT, rounding=ROUND_HALF_UP)),
            "is_balanced": grand_dr == grand_cr,
        },
    }


# ==================== 3. DOUBLE-ENTRY GENERAL JOURNAL ====================
@router.get("/journal")
def list_journal_entries(
    limit: int = Query(default=60, ge=1, le=200),
    staff: StaffPrincipal = Depends(require_permission("finance.read")),
) -> dict[str, Any]:
    db.ensure_finance_schema()
    entries = serialize_rows(
        db.query(
            """
            SELECT e.*, pr.full_name AS created_by_name
            FROM public.finance_journal_entries e
            LEFT JOIN public.profiles pr ON pr.id = e.created_by
            ORDER BY e.entry_date DESC, e.created_at DESC
            LIMIT %s
            """,
            (limit,),
            actor_id=staff.id,
        )
    )
    ids = [e["id"] for e in entries if e.get("id")]
    lines_by_entry: dict[str, list[dict[str, Any]]] = {}
    if ids:
        line_rows = serialize_rows(
            db.query(
                """
                SELECT
                  l.id::text AS id,
                  l.entry_id::text AS entry_id,
                  a.code AS account_code,
                  a.name_ar AS account_name_ar,
                  a.account_type,
                  l.debit,
                  l.credit,
                  l.memo
                FROM public.finance_journal_lines l
                JOIN public.finance_accounts a ON a.id = l.account_id
                WHERE l.entry_id = ANY(%s::uuid[])
                ORDER BY l.debit DESC, a.code ASC
                """,
                (ids,),
                actor_id=staff.id,
            )
        )
        for ln in line_rows:
            lines_by_entry.setdefault(str(ln["entry_id"]), []).append(ln)
    for e in entries:
        e["lines"] = lines_by_entry.get(str(e["id"]), [])
    return {"success": True, "data": entries}


@router.post("/journal")
def create_manual_journal_entry(
    payload: JournalEntryCreatePayload,
    staff: StaffPrincipal = Depends(require_permission("finance.write")),
) -> dict[str, Any]:
    db.ensure_finance_schema()
    entry_dt = date.today()
    if payload.entry_date and payload.entry_date.strip():
        try:
            entry_dt = date.fromisoformat(payload.entry_date.strip()[:10])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="صيغة تاريخ القيد غير صالحة (YYYY-MM-DD)") from exc

    line_tuples = [(ln.account_code, _d(ln.debit), _d(ln.credit), ln.memo) for ln in payload.lines]
    with db.transaction(actor_id=staff.id) as conn:
        entry = _post_balanced_journal_entry(
            conn,
            entry_date=entry_dt,
            entry_type=payload.entry_type or "manual",
            description=payload.description,
            lines=line_tuples,
            actor_id=staff.id,
        )
    db.audit(staff.id, "finance.journal_created", "finance_journal_entry", entry["id"], new_data=entry)
    return {"success": True, "data": entry}


@router.post("/journal/{entry_id}/reverse")
def reverse_journal_entry(
    entry_id: str,
    payload: VoidReasonPayload,
    staff: StaffPrincipal = Depends(require_permission("finance.write")),
) -> dict[str, Any]:
    db.ensure_finance_schema()
    reason = payload.reason.strip()
    with db.transaction(actor_id=staff.id) as conn:
        orig = conn.execute(
            "SELECT * FROM public.finance_journal_entries WHERE id = %s FOR UPDATE",
            (entry_id,),
        ).fetchone()
        if not orig:
            raise HTTPException(status_code=404, detail="القيد المحاسبي غير موجود")
        if orig.get("is_reversed"):
            raise HTTPException(status_code=400, detail="تم عكس هذا القيد مسبقاً")

        orig_lines = conn.execute(
            """
            SELECT a.code, l.debit, l.credit, l.memo
            FROM public.finance_journal_lines l
            JOIN public.finance_accounts a ON a.id = l.account_id
            WHERE l.entry_id = %s
            """,
            (entry_id,),
        ).fetchall()
        reversed_lines = [
            (str(r["code"]), _d(r["credit"]), _d(r["debit"]), f"عكس القيد {orig['entry_no']}: {reason}")
            for r in orig_lines
        ]
        rev_entry = _post_balanced_journal_entry(
            conn,
            entry_date=date.today(),
            entry_type="reversal",
            description=f"قيد عكسي للقيد {orig['entry_no']} — {reason}",
            lines=reversed_lines,
            actor_id=staff.id,
            reference_type="journal_reversal",
            reference_id=str(entry_id),
            reverses_entry_id=str(entry_id),
        )
        conn.execute(
            """
            UPDATE public.finance_journal_entries
            SET is_reversed = true, reversed_at = NOW(), reversed_by = %s
            WHERE id = %s
            """,
            (staff.id, entry_id),
        )
    db.audit(staff.id, "finance.journal_reversed", "finance_journal_entry", entry_id, new_data=rev_entry)
    return {"success": True, "data": rev_entry}


# ==================== 4. OPERATING EXPENSES (AUTO DOUBLE-ENTRY) ====================
@router.get("/expenses")
def list_finance_expenses(
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=300),
    staff: StaffPrincipal = Depends(require_permission("finance.read")),
) -> dict[str, Any]:
    db.ensure_finance_schema()
    conds = ["1=1"]
    params: list[Any] = []
    if from_date and from_date.strip():
        conds.append("e.expense_date >= %s")
        params.append(from_date.strip()[:10])
    if to_date and to_date.strip():
        conds.append("e.expense_date <= %s")
        params.append(to_date.strip()[:10])
    if category and category.strip():
        conds.append("e.category = %s")
        params.append(category.strip().lower())

    rows = db.query(
        f"""
        SELECT
          e.*,
          pr.full_name AS created_by_name,
          je.entry_no AS journal_entry_no
        FROM public.finance_expenses e
        LEFT JOIN public.profiles pr ON pr.id = e.created_by
        LEFT JOIN public.finance_journal_entries je ON je.id = e.journal_entry_id
        WHERE {' AND '.join(conds)}
        ORDER BY e.expense_date DESC, e.created_at DESC
        LIMIT %s
        """,
        (*params, limit),
        actor_id=staff.id,
    )
    items = serialize_rows(rows)
    active_total = sum((_d(r["amount"]) for r in items if not r.get("is_voided")), _ZERO)
    return {"success": True, "data": items, "active_total": float(active_total)}


@router.post("/expenses")
def create_finance_expense(
    payload: ExpenseCreatePayload,
    staff: StaffPrincipal = Depends(require_permission("finance.write")),
) -> dict[str, Any]:
    db.ensure_finance_schema()
    amt = _d(payload.amount)
    if amt <= _ZERO:
        raise HTTPException(status_code=400, detail="مبلغ المصروف يجب أن يكون أكبر من صفر")

    cat = (payload.category or "operations").strip().lower()
    if cat not in _EXPENSE_CATEGORY_ACCOUNTS:
        cat = "other"
    method = (payload.payment_method or "cash").strip().lower()
    treasury_code = _PAYMENT_TREASURY_ACCOUNTS.get(method, "1020")
    exp_code = _EXPENSE_CATEGORY_ACCOUNTS[cat]

    exp_dt = date.today()
    if payload.expense_date and payload.expense_date.strip():
        try:
            exp_dt = date.fromisoformat(payload.expense_date.strip()[:10])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="صيغة تاريخ المصروف غير صالحة (YYYY-MM-DD)") from exc

    with db.transaction(actor_id=staff.id) as conn:
        voucher_no = _generate_seq_ref(conn, "finance_expenses", "voucher_no", "EXP", exp_dt)
        je = _post_balanced_journal_entry(
            conn,
            entry_date=exp_dt,
            entry_type="expense",
            description=f"مصروف ({voucher_no}): {payload.title.strip()}",
            lines=[
                (exp_code, amt, _ZERO, payload.title.strip()),
                (treasury_code, _ZERO, amt, f"سداد مصروف {voucher_no} ({method})"),
            ],
            actor_id=staff.id,
            reference_type="finance_expense",
            reference_id=voucher_no,
        )
        row = conn.execute(
            """
            INSERT INTO public.finance_expenses (
              voucher_no, category, title, amount, payment_method,
              expense_date, reference_no, notes, journal_entry_id, created_by
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                voucher_no,
                cat,
                payload.title.strip(),
                amt,
                method,
                exp_dt,
                _clean_text(payload.reference_no),
                _clean_text(payload.notes),
                je["id"],
                staff.id,
            ),
        ).fetchone()
    out = serialize_row(row) or {}
    out["journal_entry_no"] = je.get("entry_no")
    db.audit(staff.id, "finance.expense_created", "finance_expense", row["id"], new_data=out)
    return {"success": True, "data": out}


@router.post("/expenses/{expense_id}/void")
def void_finance_expense(
    expense_id: str,
    payload: VoidReasonPayload,
    staff: StaffPrincipal = Depends(require_permission("finance.write")),
) -> dict[str, Any]:
    db.ensure_finance_schema()
    reason = payload.reason.strip()
    with db.transaction(actor_id=staff.id) as conn:
        exp = conn.execute(
            "SELECT * FROM public.finance_expenses WHERE id = %s FOR UPDATE",
            (expense_id,),
        ).fetchone()
        if not exp:
            raise HTTPException(status_code=404, detail="سند المصروف غير موجود")
        if exp.get("is_voided"):
            raise HTTPException(status_code=400, detail="تم إلغاء وعكس هذا المصروف مسبقاً")

        amt = _d(exp["amount"])
        cat = str(exp.get("category") or "other").lower()
        method = str(exp.get("payment_method") or "cash").lower()
        exp_code = _EXPENSE_CATEGORY_ACCOUNTS.get(cat, "5100")
        treasury_code = _PAYMENT_TREASURY_ACCOUNTS.get(method, "1020")

        rev_je = _post_balanced_journal_entry(
            conn,
            entry_date=date.today(),
            entry_type="reversal",
            description=f"عكس مصروف ({exp['voucher_no']}): {reason}",
            lines=[
                (treasury_code, amt, _ZERO, f"استرداد مصروف ملغي {exp['voucher_no']}"),
                (exp_code, _ZERO, amt, reason),
            ],
            actor_id=staff.id,
            reference_type="finance_expense_void",
            reference_id=str(expense_id),
            reverses_entry_id=str(exp["journal_entry_id"]) if exp.get("journal_entry_id") else None,
        )
        if exp.get("journal_entry_id"):
            conn.execute(
                "UPDATE public.finance_journal_entries SET is_reversed = true, reversed_at = NOW(), reversed_by = %s WHERE id = %s",
                (staff.id, exp["journal_entry_id"]),
            )
        updated = conn.execute(
            """
            UPDATE public.finance_expenses
            SET is_voided = true, voided_at = NOW(), voided_by = %s, void_reason = %s
            WHERE id = %s
            RETURNING *
            """,
            (staff.id, reason, expense_id),
        ).fetchone()
    out = serialize_row(updated) or {}
    out["reversal_journal_no"] = rev_je.get("entry_no")
    db.audit(staff.id, "finance.expense_voided", "finance_expense", expense_id, new_data=out)
    return {"success": True, "data": out}


# ==================== 5. SUPPLIER PAYABLES & ZERO-OVERPAYMENT PAYOUTS ====================
@router.get("/suppliers-payable")
def list_suppliers_payable(
    staff: StaffPrincipal = Depends(require_permission("finance.read")),
) -> dict[str, Any]:
    db.ensure_finance_schema()
    ledger = _compute_supplier_payables(staff.id)
    payouts = serialize_rows(
        db.query(
            """
            SELECT
              sp.*,
              s.name AS supplier_name,
              s.store_name AS supplier_store_name,
              pr.full_name AS created_by_name,
              je.entry_no AS journal_entry_no
            FROM public.supplier_payouts sp
            JOIN public.suppliers s ON s.id = sp.supplier_id
            LEFT JOIN public.profiles pr ON pr.id = sp.created_by
            LEFT JOIN public.finance_journal_entries je ON je.id = sp.journal_entry_id
            ORDER BY sp.payout_date DESC, sp.created_at DESC
            LIMIT 100
            """,
            actor_id=staff.id,
        )
    )
    db.ensure_payment_accounts_schema()
    payment_accounts = serialize_rows(
        db.query(
            """
            SELECT id, method_code, name_ar, name_en, account_name, account_number,
                   icon_url, requires_receipt, sort_order, is_active
            FROM public.payment_accounts
            ORDER BY sort_order ASC, method_code ASC
            """,
            actor_id=staff.id,
        )
    )
    return {
        "success": True,
        "suppliers": ledger,
        "payouts": payouts,
        "payment_accounts": payment_accounts,
        "totals": {
            "cogs_payable_total": float(sum((_d(s["cogs_payable_total"]) for s in ledger), _ZERO)),
            "paid_total": float(sum((_d(s["paid_total"]) for s in ledger), _ZERO)),
            "remaining_payable": float(sum((_d(s["remaining_payable"]) for s in ledger), _ZERO)),
        },
    }


@router.post("/suppliers-payable/payout")
def create_supplier_payout(
    payload: SupplierPayoutPayload,
    staff: StaffPrincipal = Depends(require_permission("finance.write")),
) -> dict[str, Any]:
    """Record a supplier payable settlement with strict overpayment prevention + automatic double-entry journal."""
    db.ensure_finance_schema()
    amt = _d(payload.amount)
    if amt <= _ZERO:
        raise HTTPException(status_code=400, detail="مبلغ السداد يجب أن يكون أكبر من صفر")

    method = (payload.payment_method or "cash").strip().lower()
    treasury_code = _PAYMENT_TREASURY_ACCOUNTS.get(method, "1020")
    pay_dt = date.today()
    if payload.payout_date and payload.payout_date.strip():
        try:
            pay_dt = date.fromisoformat(payload.payout_date.strip()[:10])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="صيغة تاريخ السداد غير صالحة (YYYY-MM-DD)") from exc

    with db.transaction(actor_id=staff.id) as conn:
        sup = conn.execute(
            "SELECT id::text AS id, name, store_name FROM public.suppliers WHERE id = %s FOR UPDATE",
            (payload.supplier_id,),
        ).fetchone()
        if not sup:
            raise HTTPException(status_code=404, detail="المورد غير موجود")

        rows = _compute_supplier_payables(staff.id, supplier_id=payload.supplier_id, conn=conn)
        remaining = _d(rows[0]["remaining_payable"]) if rows else _ZERO
        if remaining <= _ZERO:
            raise HTTPException(
                status_code=400,
                detail=f"حساب المورد «{sup['name']}» مُصفّى بالكامل (0 ر.ي) — لا يمكن صرف دفعة إضافية بدون مستحقات مفتوحة.",
            )
        if amt > remaining:
            raise HTTPException(
                status_code=400,
                detail=f"مبلغ السداد ({amt:,.2f} ر.ي) يتجاوز المستحق المتبقي للمورد «{sup['name']}» ({remaining:,.2f} ر.ي).",
            )

        pay_acc = conn.execute(
            """
            SELECT name_ar, name_en, account_number
            FROM public.payment_accounts
            WHERE LOWER(method_code) = %s
            LIMIT 1
            """,
            (method,),
        ).fetchone()
        method_label = (pay_acc.get("name_ar") or pay_acc.get("name_en") or method) if pay_acc else method

        voucher_no = _generate_seq_ref(conn, "supplier_payouts", "voucher_no", "SUP-PAY", pay_dt)
        je = _post_balanced_journal_entry(
            conn,
            entry_date=pay_dt,
            entry_type="supplier_payout",
            description=f"سداد مستحقات مورد ({voucher_no}): {sup['name']}",
            lines=[
                ("2010", amt, _ZERO, f"سداد ذمة المورد {sup['name']}"),
                (treasury_code, _ZERO, amt, f"صرف سند {voucher_no} ({method_label})"),
            ],
            actor_id=staff.id,
            reference_type="supplier_payout",
            reference_id=voucher_no,
        )
        payout = conn.execute(
            """
            INSERT INTO public.supplier_payouts (
              voucher_no, supplier_id, amount, payment_method, payment_reference,
              payout_date, notes, journal_entry_id, created_by
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                voucher_no,
                payload.supplier_id,
                amt,
                method,
                _clean_text(payload.payment_reference),
                pay_dt,
                _clean_text(payload.notes),
                je["id"],
                staff.id,
            ),
        ).fetchone()
        after_rows = _compute_supplier_payables(staff.id, supplier_id=payload.supplier_id, conn=conn)

    out = serialize_row(payout) or {}
    out["supplier_name"] = sup["name"]
    out["journal_entry_no"] = je.get("entry_no")
    out["supplier_balance_after"] = after_rows[0] if after_rows else None
    db.audit(staff.id, "finance.supplier_payout_created", "supplier_payout", payout["id"], new_data=out)
    return {"success": True, "data": out}


@router.post("/suppliers-payable/payouts/{payout_id}/void")
def void_supplier_payout(
    payout_id: str,
    payload: VoidReasonPayload,
    staff: StaffPrincipal = Depends(require_permission("finance.write")),
) -> dict[str, Any]:
    db.ensure_finance_schema()
    reason = payload.reason.strip()
    with db.transaction(actor_id=staff.id) as conn:
        sp = conn.execute(
            """
            SELECT sp.*, s.name AS supplier_name
            FROM public.supplier_payouts sp
            JOIN public.suppliers s ON s.id = sp.supplier_id
            WHERE sp.id = %s
            FOR UPDATE
            """,
            (payout_id,),
        ).fetchone()
        if not sp:
            raise HTTPException(status_code=404, detail="سند سداد المورد غير موجود")
        if sp.get("is_voided"):
            raise HTTPException(status_code=400, detail="تم عكس وإلغاء هذا السند مسبقاً")

        amt = _d(sp["amount"])
        method = str(sp.get("payment_method") or "cash").lower()
        treasury_code = _PAYMENT_TREASURY_ACCOUNTS.get(method, "1020")

        rev_je = _post_balanced_journal_entry(
            conn,
            entry_date=date.today(),
            entry_type="reversal",
            description=f"عكس سند سداد مورد ({sp['voucher_no']}): {reason}",
            lines=[
                (treasury_code, amt, _ZERO, f"استرداد سداد مورد ملغي {sp['voucher_no']}"),
                ("2010", _ZERO, amt, f"إعادة قيد ذمة المورد {sp['supplier_name']}"),
            ],
            actor_id=staff.id,
            reference_type="supplier_payout_void",
            reference_id=str(payout_id),
            reverses_entry_id=str(sp["journal_entry_id"]) if sp.get("journal_entry_id") else None,
        )
        if sp.get("journal_entry_id"):
            conn.execute(
                "UPDATE public.finance_journal_entries SET is_reversed = true, reversed_at = NOW(), reversed_by = %s WHERE id = %s",
                (staff.id, sp["journal_entry_id"]),
            )
        updated = conn.execute(
            """
            UPDATE public.supplier_payouts
            SET is_voided = true, voided_at = NOW(), voided_by = %s, void_reason = %s
            WHERE id = %s
            RETURNING *
            """,
            (staff.id, reason, payout_id),
        ).fetchone()
    out = serialize_row(updated) or {}
    out["reversal_journal_no"] = rev_je.get("entry_no")
    db.audit(staff.id, "finance.supplier_payout_voided", "supplier_payout", payout_id, new_data=out)
    return {"success": True, "data": out}
