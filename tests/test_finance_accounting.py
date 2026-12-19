"""Zero-Error Finance, Double-Entry Accounting, Driver Cashbox Guardrails, Reversals & Sidebar Tests."""

from __future__ import annotations

from pathlib import Path
import sys
import uuid

from fastapi.testclient import TestClient
import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from backend.db import db  # noqa: E402
from backend.security import StaffPrincipal, create_access_token  # noqa: E402
import server  # noqa: E402

client = TestClient(server.app)


def _headers_for_role(role: str = "super_admin") -> dict[str, str]:
    row = db.query_one(
        "SELECT id, email, full_name, role FROM public.profiles WHERE role = %s LIMIT 1",
        (role,),
    )
    if row:
        principal = StaffPrincipal(
            id=str(row["id"]),
            email=row["email"] or f"{role}@shanza.local",
            full_name=row["full_name"] or role,
            role=role,
            phone=None,
            avatar_url=None,
            is_blocked=False,
        )
    else:
        admin = db.query_one(
            "SELECT id, email, full_name FROM public.profiles WHERE role = 'super_admin' LIMIT 1"
        )
        assert admin is not None
        principal = StaffPrincipal(
            id=str(admin["id"]),
            email=admin["email"] or f"{role}@shanza.local",
            full_name=f"Synthetic {role}",
            role=role,
            phone=None,
            avatar_url=None,
            is_blocked=False,
        )
    return {"Authorization": f"Bearer {create_access_token(principal)}"}


def test_finance_ui_sidebar_and_a4_modal_print_contracts() -> None:
    root = client.get("/")
    assert root.status_code == 200
    html = root.text
    js = (BASE_DIR / "static" / "js" / "app.js").read_text(encoding="utf-8")
    css = (BASE_DIR / "static" / "css" / "tstore-theme.css").read_text(encoding="utf-8")
    i18n = (BASE_DIR / "static" / "js" / "i18n.js").read_text(encoding="utf-8")

    # Cache buster bumped to 20261218_14
    assert "/static/js/app.js?v=20261218_14" in html
    assert "/static/css/tstore-theme.css?v=20261218_14" in html
    assert 'data-lucide="chevron-down" class="ts-nav-chevron"' not in html
    assert '<svg class="ts-nav-chevron"' in html

    # Sidebar organized cleanly into collapsible world-class dropdown groups (no verbose "كل ما يخصها" labels)
    assert 'id="sidebarNav"' in html
    assert "كل ما يخصها" not in html
    assert "كل ما يخصهم" not in html
    for dept_label in (
        "الطلبات",
        "المنتجات",
        "المالية والمحاسبة",
        "الكباتن والتوصيل",
        "إدارة المناديب",
        "إدارة الصناديق والتصفيات",
        "التسويق والإشعارات",
        "العملاء والـ CRM",
    ):
        assert dept_label in html, f"Missing sidebar department: {dept_label}"
    for dd_marker in (
        "toggleSidebarGroup('orders')",
        "toggleSidebarGroup('products')",
        "toggleSidebarGroup('finance')",
        "toggleSidebarGroup('drivers')",
        "toggleSidebarGroup('marketing')",
        "toggleSidebarGroup('crm')",
        "ts-nav-group-btn",
        "ts-nav-submenu",
    ):
        assert dd_marker in html, f"Missing collapsible sidebar dropdown marker: {dd_marker}"

    # Finance tab & modals present in DOM
    assert "setActiveTab('finance')" in html
    assert 'id="financeSection"' in html
    assert "showExpenseModal" in html
    assert "showSupplierPayoutModal" in html
    assert "showJournalModal" in html
    assert "printFinanceStatement()" in html
    assert "exportFinanceCsv()" in html

    # Driver Statement Modal A4 print fix + reversal button + anomaly banner
    assert 'id="driverReportModalRoot"' in html
    assert 'id="driverReportModalCard"' in html
    assert "a4-print-modal-root" in html
    assert "a4-print-modal-card" in html
    assert "reverseDriverCashboxTx(" in html
    assert "has_overpayment_anomaly" in html

    # Print CSS handles both A4 executive sections and A4 modal statements (fixes blank print!)
    assert "body.printing-a4-modal" in css
    assert ".a4-print-modal-root" in css
    assert ".a4-print-modal-card" in css
    assert ".a4-print-section-active" in css

    # JS handlers and i18n keys
    for fn in (
        "async loadFinanceTab(",
        "async saveExpense(",
        "async voidFinanceExpense(",
        "async saveSupplierPayout(",
        "async voidSupplierPayout(",
        "async saveJournalEntry(",
        "async reverseJournalEntry(",
        "async reverseDriverCashboxTx(",
        "printDriverReport()",
        "printFinanceStatement()",
    ):
        assert fn in js, f"Missing JS method: {fn}"

    assert "finance: 'الإدارة المالية والمحاسبة'" in i18n
    assert "finance: 'Finance & Accounting'" in i18n


def test_finance_rbac_enforcement() -> None:
    # Unauthenticated -> 401
    assert client.get("/api/finance/overview").status_code == 401
    assert client.get("/api/finance/accounts").status_code == 401
    assert client.post("/api/finance/expenses", json={"title": "Test", "amount": 100}).status_code == 401

    # Non-finance staff roles -> 403
    for role in ("warehouse_staff", "order_operator", "support_agent"):
        hdrs = _headers_for_role(role)
        assert client.get("/api/finance/overview", headers=hdrs).status_code == 403
        assert client.post("/api/finance/expenses", headers=hdrs, json={"title": "Test", "amount": 100}).status_code == 403


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_finance_double_entry_expenses_suppliers_and_audit_e2e() -> None:
    db.ensure_finance_schema()
    admin_headers = _headers_for_role("super_admin")
    suffix = uuid.uuid4().hex[:6]

    created_supplier_id: str | None = None
    created_product_id: str | None = None
    created_order_id: str | None = None
    created_zone_id: str | None = None
    created_expense_ids: list[str] = []
    created_payout_ids: list[str] = []
    created_journal_ids: list[str] = []

    try:
        # 1. Chart of Accounts seeded (15 accounts) & Trial Balance balanced
        acct_resp = client.get("/api/finance/accounts", headers=admin_headers)
        assert acct_resp.status_code == 200, acct_resp.text
        acct_body = acct_resp.json()
        codes = {a["code"] for a in acct_body["data"]}
        assert {
            "1010", "1020", "1110", "1120", "1200",
            "2010", "2020", "3010",
            "4010", "4020", "4090",
            "5010", "5100", "5200", "5300",
        }.issubset(codes)
        assert acct_body["trial_balance"]["is_balanced"] is True
        assert acct_body["trial_balance"]["difference"] == 0.0

        # 2. Manual Journal Entry: reject unbalanced entry (400)
        unbal = client.post(
            "/api/finance/journal",
            headers=admin_headers,
            json={
                "description": f"قيد غير متوازن {suffix}",
                "lines": [
                    {"account_code": "1010", "debit": 1000, "credit": 0},
                    {"account_code": "3010", "debit": 0, "credit": 900},
                ],
            },
        )
        assert unbal.status_code == 400

        # Reject single-line having both debit and credit
        both_sides = client.post(
            "/api/finance/journal",
            headers=admin_headers,
            json={
                "description": f"قيد طرفين بنفس السطر {suffix}",
                "lines": [
                    {"account_code": "1010", "debit": 500, "credit": 500},
                    {"account_code": "3010", "debit": 0, "credit": 500},
                ],
            },
        )
        assert both_sides.status_code == 400

        # Accept balanced manual entry + verify Trial Balance remains 0.00 difference
        bal = client.post(
            "/api/finance/journal",
            headers=admin_headers,
            json={
                "description": f"قيد اختبار متوازن {suffix}",
                "lines": [
                    {"account_code": "1010", "debit": 2500, "credit": 0, "memo": "إيداع اختباري"},
                    {"account_code": "3010", "debit": 0, "credit": 2500, "memo": "زيادة رأس مال اختبارية"},
                ],
            },
        )
        assert bal.status_code == 200, bal.text
        je_data = bal.json()["data"]
        assert je_data["entry_no"].startswith("JE-")
        assert float(je_data["total_debit"]) == 2500.0
        assert float(je_data["total_credit"]) == 2500.0
        created_journal_ids.append(je_data["id"])

        # Reverse the manual entry -> creates balanced reversal entry
        rev_je = client.post(
            f"/api/finance/journal/{je_data['id']}/reverse",
            headers=admin_headers,
            json={"reason": "عكس قيد اختباري للتحقق"},
        )
        assert rev_je.status_code == 200, rev_je.text
        created_journal_ids.append(rev_je.json()["data"]["id"])

        # Double-reversal blocked
        rev_je_again = client.post(
            f"/api/finance/journal/{je_data['id']}/reverse",
            headers=admin_headers,
            json={"reason": "محاولة عكس مكررة"},
        )
        assert rev_je_again.status_code == 400

        # 3. Operating Expense: creates voucher + auto-posts balanced double-entry journal
        exp_resp = client.post(
            "/api/finance/expenses",
            headers=admin_headers,
            json={
                "title": f"حملة إعلانية اختبار {suffix}",
                "category": "marketing",
                "amount": 1200,
                "payment_method": "kuraimi",
                "reference_no": f"MKT-{suffix}",
                "notes": "مصروف تسويقي تجريبي",
            },
        )
        assert exp_resp.status_code == 200, exp_resp.text
        exp_data = exp_resp.json()["data"]
        assert exp_data["voucher_no"].startswith("EXP-")
        assert exp_data["journal_entry_no"].startswith("JE-")
        created_expense_ids.append(exp_data["id"])
        if exp_data.get("journal_entry_id"):
            created_journal_ids.append(exp_data["journal_entry_id"])

        # Void expense -> reverses journal & zeroes active effect
        void_exp = client.post(
            f"/api/finance/expenses/{exp_data['id']}/void",
            headers=admin_headers,
            json={"reason": "إلغاء مصروف اختباري"},
        )
        assert void_exp.status_code == 200, void_exp.text
        assert void_exp.json()["data"]["is_voided"] is True
        assert void_exp.json()["data"]["reversal_journal_no"].startswith("JE-")

        # 4. Supplier Payables & Zero-Overpayment Guardrail
        sup_resp = client.post(
            "/api/suppliers",
            headers=admin_headers,
            json={
                "name": f"مورد محاسبة {suffix}",
                "store_name": f"متجر جملة {suffix}",
                "phone": f"771{suffix[:6]}",
                "store_address": "صنعاء - التحرير",
                "is_active": True,
            },
        )
        assert sup_resp.status_code == 200, sup_resp.text
        created_supplier_id = sup_resp.json()["data"]["id"]

        prod_resp = client.post(
            "/api/products",
            headers=admin_headers,
            json={
                "name": f"منتج محاسبة {suffix}",
                "price": 5000,
                "cost_price": 3200,
                "stock": 20,
                "supplier_id": created_supplier_id,
                "is_active": True,
            },
        )
        assert prod_resp.status_code == 200, prod_resp.text
        created_product_id = prod_resp.json()["data"]["id"]

        test_gov = f"محافظة-مالية-{suffix}"
        z_resp = client.post(
            "/api/shipping/zones",
            headers=admin_headers,
            json={
                "governorate": test_gov,
                "district": "المركز",
                "shipping_fee": 500,
                "driver_share_type": "fixed",
                "driver_share_value": 400,
                "is_active": True,
            },
        )
        assert z_resp.status_code == 200, z_resp.text
        created_zone_id = z_resp.json()["data"]["id"]

        ord_resp = client.post(
            "/api/orders",
            headers=admin_headers,
            json={
                "customer_name": f"عميل مالية {suffix}",
                "customer_phone": "770998877",
                "governorate": test_gov,
                "district": "المركز",
                "address_line1": "شارع الزبيري",
                "payment_method": "kuraimi",
                "source": "whatsapp",
                "items": [{"product_id": created_product_id, "product_name": f"منتج محاسبة {suffix}", "price": 5000, "quantity": 2}],
            },
        )
        assert ord_resp.status_code == 200, ord_resp.text
        created_order_id = ord_resp.json()["data"]["order_id"]

        # Expected supplier COGS payable = 3,200 * 2 = 6,400
        sp_list = client.get("/api/finance/suppliers-payable", headers=admin_headers)
        assert sp_list.status_code == 200, sp_list.text
        sup_row = next(s for s in sp_list.json()["suppliers"] if s["id"] == created_supplier_id)
        assert sup_row["cogs_payable_total"] == 6400.0
        assert sup_row["remaining_payable"] == 6400.0
        assert sup_row["estimated_store_margin"] == 3600.0

        # Attempt overpayment (6,401 > 6,400) -> MUST FAIL (400)
        over_sup = client.post(
            "/api/finance/suppliers-payable/payout",
            headers=admin_headers,
            json={
                "supplier_id": created_supplier_id,
                "amount": 6401,
                "payment_method": "kuraimi",
            },
        )
        assert over_sup.status_code == 400

        # Exact payout (6,400) -> succeeds + posts balanced journal entry
        ok_sup = client.post(
            "/api/finance/suppliers-payable/payout",
            headers=admin_headers,
            json={
                "supplier_id": created_supplier_id,
                "amount": 6400,
                "payment_method": "kuraimi",
                "payment_reference": f"KRM-SUP-{suffix}",
            },
        )
        assert ok_sup.status_code == 200, ok_sup.text
        pay_data = ok_sup.json()["data"]
        assert pay_data["voucher_no"].startswith("SUP-PAY-")
        assert pay_data["journal_entry_no"].startswith("JE-")
        assert pay_data["supplier_balance_after"]["remaining_payable"] == 0.0
        created_payout_ids.append(pay_data["id"])
        if pay_data.get("journal_entry_id"):
            created_journal_ids.append(pay_data["journal_entry_id"])

        # Attempting another payout when remaining is 0 -> MUST FAIL (400)
        zero_sup = client.post(
            "/api/finance/suppliers-payable/payout",
            headers=admin_headers,
            json={
                "supplier_id": created_supplier_id,
                "amount": 100,
                "payment_method": "cash",
            },
        )
        assert zero_sup.status_code == 400

        # Void supplier payout -> restores remaining_payable to 6,400
        void_sp = client.post(
            f"/api/finance/suppliers-payable/payouts/{pay_data['id']}/void",
            headers=admin_headers,
            json={"reason": "إلغاء سداد مورد اختباري"},
        )
        assert void_sp.status_code == 200, void_sp.text
        assert void_sp.json()["data"]["is_voided"] is True

        # 5. Overview + Trial Balance check (always balanced 0.00 diff)
        ov = client.get("/api/finance/overview?days=30", headers=admin_headers)
        assert ov.status_code == 200, ov.text
        ov_data = ov.json()
        assert ov_data["journal_summary"]["difference"] == 0.0
        checks_by_key = {c["key"]: c for c in ov_data["accounting_audit"]["checks"]}
        assert checks_by_key["double_entry_trial_balance"]["ok"] is True
        assert checks_by_key["income_statement_identity"]["ok"] is True
        assert checks_by_key["shipping_split_integrity"]["ok"] is True
        assert checks_by_key["supplier_payables_integrity"]["ok"] is True

        tb_after = client.get("/api/finance/accounts", headers=admin_headers).json()["trial_balance"]
        assert tb_after["is_balanced"] is True
        assert tb_after["difference"] == 0.0
    finally:
        if created_order_id:
            db.execute("DELETE FROM public.orders WHERE id = %s", (created_order_id,))
        for pid in created_payout_ids:
            db.execute("DELETE FROM public.supplier_payouts WHERE id = %s", (pid,))
        for eid in created_expense_ids:
            db.execute("DELETE FROM public.finance_expenses WHERE id = %s", (eid,))
        # Clean up any reversal journal entries referencing our test records
        db.execute(
            "DELETE FROM public.finance_journal_entries WHERE description LIKE %s",
            (f"%{suffix}%",),
        )
        for jid in reversed(created_journal_ids):
            db.execute("DELETE FROM public.finance_journal_entries WHERE reverses_entry_id = %s", (jid,))
            db.execute("DELETE FROM public.finance_journal_entries WHERE id = %s", (jid,))
        if created_product_id:
            db.execute("DELETE FROM public.products WHERE id = %s", (created_product_id,))
        if created_supplier_id:
            db.execute("DELETE FROM public.suppliers WHERE id = %s", (created_supplier_id,))
        if created_zone_id:
            db.execute("DELETE FROM public.shipping_zones WHERE id = %s", (created_zone_id,))


@pytest.mark.skipif(db.mode != "postgres", reason="Requires live PostgreSQL connection")
def test_driver_cashbox_overpayment_guardrails_and_tx_reversal_e2e() -> None:
    """Reproduces the exact screenshot bug (over-remitting/over-paying a settled 4,500 COD order) and verifies zero-error prevention & safe reversal."""
    db.ensure_drivers_schema()
    admin_headers = _headers_for_role("super_admin")
    suffix = uuid.uuid4().hex[:6]
    test_gov = f"محافظة-حماية-{suffix}"
    zone_id: str | None = None
    driver_id: str | None = None
    order_id: str | None = None

    try:
        z_resp = client.post(
            "/api/shipping/zones",
            headers=admin_headers,
            json={
                "governorate": test_gov,
                "district": "الحوك",
                "shipping_fee": 500,
                "driver_share_type": "fixed",
                "driver_share_value": 400,
                "is_active": True,
            },
        )
        assert z_resp.status_code == 200, z_resp.text
        zone_id = z_resp.json()["data"]["id"]

        d_resp = client.post(
            "/api/drivers",
            headers=admin_headers,
            json={
                "full_name": f"كابتن حماية {suffix}",
                "phone": f"775{suffix[:6]}",
                "vehicle_type": "motorcycle",
                "governorate": test_gov,
                "commission_mode": "inherit",
                "is_active": True,
            },
        )
        assert d_resp.status_code == 200, d_resp.text
        driver_id = d_resp.json()["data"]["id"]

        # Create & deliver 1 COD order = 4,000 + 500 shipping = 4,500 COD, 400 driver share, 100 admin share
        o_resp = client.post(
            "/api/orders",
            headers=admin_headers,
            json={
                "customer_name": f"عميل حماية {suffix}",
                "customer_phone": "770112233",
                "governorate": test_gov,
                "district": "الحوك",
                "address_line1": "الحوك",
                "payment_method": "cash",
                "source": "whatsapp",
                "items": [{"product_name": "ساعة ذكية", "price": 4000, "quantity": 1}],
            },
        )
        assert o_resp.status_code == 200, o_resp.text
        order_id = o_resp.json()["data"]["order_id"]

        assert client.put(f"/api/orders/{order_id}/delivery", headers=admin_headers, json={"driver_id": driver_id}).status_code == 200
        for st in ("confirmed", "processing", "shipped", "delivered"):
            assert client.put(f"/api/orders/{order_id}/status", headers=admin_headers, json={"status": st}).status_code == 200

        # 1. Guardrail: Cannot remit 4,501 when cashbox_remaining is 4,500
        over_remit = client.post(
            f"/api/drivers/{driver_id}/cashbox/transactions",
            headers=admin_headers,
            json={"tx_type": "driver_remittance", "amount": 4501, "payment_method": "cash"},
        )
        assert over_remit.status_code == 400

        # 2. Guardrail: Cannot pay driver 401 when owed_to_driver_remaining is 400
        over_pay = client.post(
            f"/api/drivers/{driver_id}/cashbox/transactions",
            headers=admin_headers,
            json={"tx_type": "admin_payout", "amount": 401, "payment_method": "cash"},
        )
        assert over_pay.status_code == 400

        # 3. Record valid partial remittance of 1,500 -> then reverse it cleanly
        rem = client.post(
            f"/api/drivers/{driver_id}/cashbox/transactions",
            headers=admin_headers,
            json={"tx_type": "driver_remittance", "amount": 1500, "payment_method": "cash", "notes": "تسديد جزئي اختباري"},
        )
        assert rem.status_code == 200, rem.text
        rem_tx_id = rem.json()["data"]["id"]
        assert rem.json()["cashbox"]["cashbox_remaining"] == 3000.0

        rev = client.post(
            f"/api/drivers/{driver_id}/cashbox/transactions/{rem_tx_id}/reverse",
            headers=admin_headers,
            json={"reason": "إدخال خاطئ بالصندوق"},
        )
        assert rev.status_code == 200, rev.text
        assert rev.json()["data"]["is_voided"] is True
        assert rev.json()["cashbox"]["cashbox_remaining"] == 4500.0
        assert rev.json()["cashbox"]["total_cash_paid_by_driver"] == 0.0
        assert rev.json()["cashbox"]["has_overpayment_anomaly"] is False

        # 4. Settle the 4,500 order with net_deduct (4,100 cash + 400 offset)
        stl = client.post(
            f"/api/drivers/{driver_id}/settlements",
            headers=admin_headers,
            json={"settlement_mode": "net_deduct", "actual_cash_received": 4100},
        )
        assert stl.status_code == 200, stl.text
        cb_settled = stl.json()["data"]["cashbox_after"]
        assert cb_settled["cashbox_remaining"] == 0.0
        assert cb_settled["owed_to_driver_remaining"] == 0.0
        assert cb_settled["accounting_status"] == "balanced"
        assert cb_settled["has_overpayment_anomaly"] is False

        # 5. Guardrail after settlement (exact screenshot bug!):
        # Attempting to record another 4,500 remittance or 4,500 payout MUST BE BLOCKED (400)!
        dup_remit = client.post(
            f"/api/drivers/{driver_id}/cashbox/transactions",
            headers=admin_headers,
            json={"tx_type": "driver_remittance", "amount": 4500, "payment_method": "cash"},
        )
        assert dup_remit.status_code == 400

        dup_payout = client.post(
            f"/api/drivers/{driver_id}/cashbox/transactions",
            headers=admin_headers,
            json={"tx_type": "admin_payout", "amount": 4500, "payment_method": "cash"},
        )
        assert dup_payout.status_code == 400

        # 6. Settlement-linked transaction cannot be reversed via direct cashbox reversal endpoint
        txs = client.get(f"/api/drivers/{driver_id}/cashbox/transactions", headers=admin_headers).json()["data"]
        stl_tx = next(t for t in txs if t.get("settlement_id") is not None)
        bad_rev = client.post(
            f"/api/drivers/{driver_id}/cashbox/transactions/{stl_tx['id']}/reverse",
            headers=admin_headers,
            json={"reason": "محاولة عكس قيد تصفية"},
        )
        assert bad_rev.status_code == 400

        # 7. Legacy anomaly detection test: simulate an old erroneous extra row directly in DB and verify detection + clean reversal
        bad_row = db.query_one(
            """
            INSERT INTO public.driver_cashbox_transactions (
              reference_no, driver_id, settlement_id, tx_type,
              cash_from_driver, cash_to_driver, earnings_offset,
              payment_method, tx_date, notes
            )
            VALUES (%s, %s, NULL, 'driver_remittance', 4500, 0, 0, 'cash', CURRENT_DATE, 'legacy erroneous row')
            RETURNING id::text AS id
            """,
            (f"REM-LEGACY-{suffix}", driver_id),
        )
        rep_anom = client.get(f"/api/drivers/{driver_id}/report", headers=admin_headers).json()["cashbox"]
        assert rep_anom["has_overpayment_anomaly"] is True
        assert rep_anom["over_remitted_amount"] == 4500.0
        assert rep_anom["accounting_status"] == "anomaly_overpaid"

        # Now reverse that legacy erroneous row -> anomaly completely disappears!
        fix_rev = client.post(
            f"/api/drivers/{driver_id}/cashbox/transactions/{bad_row['id']}/reverse",
            headers=admin_headers,
            json={"reason": "تنظيف قيد مكرر قديم"},
        )
        assert fix_rev.status_code == 200, fix_rev.text
        cb_fixed = fix_rev.json()["cashbox"]
        assert cb_fixed["has_overpayment_anomaly"] is False
        assert cb_fixed["over_remitted_amount"] == 0.0
        assert cb_fixed["accounting_status"] == "balanced"
    finally:
        if order_id:
            db.execute("UPDATE public.orders SET driver_settlement_id = NULL, driver_id = NULL WHERE id = %s", (order_id,))
            db.execute("DELETE FROM public.orders WHERE id = %s", (order_id,))
        if driver_id:
            db.execute("DELETE FROM public.driver_cashbox_transactions WHERE driver_id = %s", (driver_id,))
            db.execute("DELETE FROM public.driver_settlements WHERE driver_id = %s", (driver_id,))
            db.execute("DELETE FROM public.delivery_drivers WHERE id = %s", (driver_id,))
        if zone_id:
            db.execute("DELETE FROM public.shipping_zones WHERE id = %s", (zone_id,))
