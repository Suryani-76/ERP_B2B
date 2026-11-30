# ERP_B2B — B2B Buyer Portal (`b2b/`)

Repository: `https://github.com/Suryani-76/ERP_B2B`

This module implements the **B2B Business Buyer** persona (hotels, restaurants, cafés, bakeries, caterers, and retailers) for KYC onboarding, contract pricing, bulk Purchase Orders (PO), credit control, and invoices/ledger tracking.

## Folder Contents

| File | Purpose |
| :--- | :--- |
| `schemas.py` | Pydantic models for B2B OTP login, business KYC onboarding, branch creation, and bulk PO orders. |
| `service.py` | Core B2B business logic: KYC verification gate (`get_verified_business`), case-multiple validation, contract price resolution, credit limit/overdue blocking, and automatic invoice/ledger posting. |
| `router.py` | FastAPI router mounted at `/api/b2b/*` enforcing `b2b` RBAC role checks. |
| `ui/index.html` | Tailwind CSS web portal for B2B buyers. |
| `ui/app.js` | Frontend controller displaying KYC status, credit limits, contract catalog, bulk PO form, and invoices/ledger. |

## Key Capabilities & Code Flow

1. **Business Onboarding & KYC (`/onboarding`)**
   - Captures `Business` legal name, tax/GST ID, `BusinessDocument`, initial `Branch` (with separate `bill_to_address` and `ship_to_address`), and initializes a `CreditProfile`.
   - **Control Rule:** `get_verified_business()` blocks all bulk ordering until `kyc_status == "verified"` (approved by Admin).
2. **Contract Price List (`/catalog`)**
   - Calls `resolve_variant_price()` to look up active `PriceList` and `PriceRule` entries specific to the business and order quantity.
3. **Bulk PO Ordering & Credit Control (`/orders`)**
   - `place_b2b_bulk_order()` enforces:
     - Mandatory `po_number` when `business.requires_po` is enabled.
     - Case-multiple quantities (`quantity % variant.case_multiple == 0`).
     - FEFO batch reservation (`allocate_fefo_batch()`).
     - Automatic credit blocking if `credit_profile.is_blocked`, `overdue_amount > 0`, or `order_total > available_credit`.
   - Automatically creates an `Invoice` with `due_date` based on `credit_days` and posts a `debit` entry to `LedgerEntry`.
4. **Invoices & Ledger (`/invoices-ledger`)**
   - Returns business invoices, due dates, payment status, and chronological ledger entries.

## Demo Credentials
- **Mobile:** `9000000002` | **OTP:** `1234` (Pre-seeded as **Hotel Sunrise Hospitality Pvt Ltd**)
- **UI URL:** `/b2b/ui/index.html`
