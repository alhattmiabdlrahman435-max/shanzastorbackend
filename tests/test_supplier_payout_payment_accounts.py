"""Tests verifying that supplier payout payment methods mirror configured payment_accounts."""

from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.routers import finance as finance_router
from backend.security import StaffPrincipal, get_current_staff
from server import app


def _mock_staff() -> StaffPrincipal:
    return StaffPrincipal(
        id="00000000-0000-0000-0000-000000000001",
        email="accountant@shanza.local",
        full_name="Test Accountant",
        role="accountant",
        phone=None,
        avatar_url=None,
        is_blocked=False,
        custom_permissions=("finance.read", "finance.write"),
    )


def test_suppliers_payable_returns_configured_payment_accounts():
    sample_accounts = [
        {
            "id": "acc-1",
            "method_code": "cash",
            "name_ar": "الدفع عند الاستلام",
            "name_en": "Cash on Delivery",
            "account_name": None,
            "account_number": None,
            "requires_receipt": False,
            "sort_order": 1,
            "is_active": True,
        },
        {
            "id": "acc-2",
            "method_code": "القاسمي",
            "name_ar": "القاسمي",
            "name_en": "القاسمي",
            "account_name": "SHANZA Store",
            "account_number": "2354732",
            "requires_receipt": True,
            "sort_order": 10,
            "is_active": True,
        },
    ]

    app.dependency_overrides[get_current_staff] = _mock_staff
    try:
        with (
            patch.object(finance_router.db, "ensure_finance_schema"),
            patch.object(finance_router, "_compute_supplier_payables", return_value=[]),
            patch.object(finance_router.db, "query", side_effect=[[], sample_accounts]),
        ):
            client = TestClient(app)
            resp = client.get("/api/finance/suppliers-payable")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["success"] is True
            assert len(body["payment_accounts"]) == 2
            assert body["payment_accounts"][0]["method_code"] == "cash"
            assert body["payment_accounts"][1]["method_code"] == "القاسمي"
            assert body["payment_accounts"][1]["account_number"] == "2354732"
    finally:
        app.dependency_overrides.clear()


def test_supplier_payout_accepts_custom_payment_account_and_uses_label_in_journal():
    captured_journal: dict = {}

    class _FakeCursor:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class _FakeConn:
        def __init__(self):
            self.calls = 0

        def execute(self, sql, params=None):
            self.calls += 1
            if "FROM public.suppliers" in sql:
                return _FakeCursor({"id": "sup-1", "name": "الصيدلية الاوربية", "store_name": "الصيدلية"})
            if "FROM public.payment_accounts" in sql:
                return _FakeCursor({"name_ar": "القاسمي", "name_en": "Al-Qasimi", "account_number": "2354732"})
            if "INSERT INTO public.supplier_payouts" in sql:
                return _FakeCursor(
                    {
                        "id": "pay-1",
                        "voucher_no": "SUP-PAY-20261219-001",
                        "supplier_id": "sup-1",
                        "amount": Decimal("40.00"),
                        "payment_method": params[3],
                        "journal_entry_id": "je-1",
                    }
                )
            return _FakeCursor(None)

    @contextmanager
    def _fake_tx(actor_id=None):
        yield _FakeConn()

    def _fake_post_je(conn, **kwargs):
        captured_journal.update(kwargs)
        return {"id": "je-1", "entry_no": "JE-20261219-001"}

    app.dependency_overrides[get_current_staff] = _mock_staff
    try:
        with (
            patch.object(finance_router.db, "ensure_finance_schema"),
            patch.object(finance_router.db, "transaction", _fake_tx),
            patch.object(finance_router.db, "audit"),
            patch.object(
                finance_router,
                "_compute_supplier_payables",
                side_effect=[
                    [{"id": "sup-1", "remaining_payable": 40.0}],
                    [{"id": "sup-1", "remaining_payable": 0.0}],
                ],
            ),
            patch.object(finance_router, "_generate_seq_ref", return_value="SUP-PAY-20261219-001"),
            patch.object(finance_router, "_post_balanced_journal_entry", side_effect=_fake_post_je),
        ):
            client = TestClient(app)
            resp = client.post(
                "/api/finance/suppliers-payable/payout",
                json={
                    "supplier_id": "00000000-0000-0000-0000-000000000099",
                    "amount": 40,
                    "payment_method": "القاسمي",
                    "payment_reference": "REF-123",
                },
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()["data"]
            assert data["payment_method"] == "القاسمي"
            # Credits 1020 (Bank & E-Wallets) with the configured account's Arabic label
            credit_line = captured_journal["lines"][1]
            assert credit_line[0] == "1020"
            assert "القاسمي" in credit_line[3]
    finally:
        app.dependency_overrides.clear()


def test_supplier_payout_modal_uses_dynamic_payment_accounts():
    root = Path(__file__).resolve().parents[1]
    html = (root / "templates" / "index.html").read_text(encoding="utf-8")
    js = (root / "static" / "js" / "app.js").read_text(encoding="utf-8")

    assert 'x-for="acc in supplierPaymentAccountOptions()"' in html
    assert 'paymentAccountOptionLabel(acc)' in html
    assert "supplierPaymentAccountOptions()" in js
    assert "if (Array.isArray(supPay?.payment_accounts))" in js
