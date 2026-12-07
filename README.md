# ERP_B2B — B2B Buyer Portal (`b2b/`)

Repository: `https://github.com/Suryani-76/ERP_B2B`

The **B2B Business Buyer** module of the **PureDairy Platform (v2.0)** for hotels, restaurants, cafés, bakeries, caterers, and retail chains. Designed with strict B2B/B2C module isolation (`b2b/` imports only from `domain/`, `shared/`, and `db/` — never `b2c/`).

---

## Architecture & Module Layout

```text
b2b/
├── schemas.py       # Pydantic v2 models (Auth, KYC, Branches, Bulk PO, Approvals, Recurring Templates)
├── service.py       # Transactional business logic (KYC gate, approval chain, FEFO stock, credit, ledger, outbox)
├── router.py        # FastAPI router mounted at /api/b2b/* with RBAC (require_role("b2b")) & Idempotency-Key
└── ui/
    ├── index.html   # Tailwind CSS B2B Buyer Portal
    └── app.js       # Multi-SKU bulk cart, Edge validation, approval queue, templates & filtered ledger
```

---

## Key Capabilities (v2.0)

1. **Business Onboarding & KYC Gate (`/api/b2b/onboarding`, `/api/b2b/dashboard`)**
   - Captures `Business` legal name, GST/Tax ID, `BusinessDocument`, `Branch` (separate bill-to / ship-to addresses), and initializes a `CreditProfile`.
   - `get_verified_business()` blocks all bulk ordering until `kyc_status == "verified"`.
2. **Contract Price List & Multi-SKU Bulk Cart (`/api/b2b/catalog`)**
   - Resolves active business-specific `PriceList` / `PriceRule` contract pricing via `resolve_variant_price()`.
   - Enforces SKU **case multiples** (`quantity % variant.case_multiple == 0`).
3. **Hot-Path Edge Validation (`/edge/checkout/validate`)**
   - Validates `serviceability → price → FEFO stock → tax → credit limit & approval threshold` without mutating inventory before PO submission.
4. **Idempotent Bulk PO & Multi-Level Approval Chain (`/api/b2b/orders`, `/api/b2b/approvals`)**
   - Supports `Idempotency-Key` header to prevent duplicate PO creation on retries.
   - Enforces mandatory `po_number`, credit limits, and overdue/block checks.
   - Orders `>= ₹10,000` (or flagged `require_approval=true`) enter `on_hold` / `pending_approval` in `b2b_approval_requests` **before** FEFO stock reservation.
   - `POST /api/b2b/approvals/{approval_id}/decision` (`approve` / `reject`) reserves FEFO batches, updates credit, posts `Invoice` + `LedgerEntry`, and writes a transactional `OutboxEvent`.
5. **Recurring Order Templates (`/api/b2b/templates`, `/api/b2b/templates/{id}/order`)**
   - Save frequent multi-SKU orders (e.g., `Mon,Thu` kitchen restocks) and trigger one-click POs.
6. **Invoices & Receivables Ledger (`/api/b2b/invoices-ledger?status=issued|paid`)**
   - Displays filterable invoices, due dates based on `credit_days`, and chronological debit/credit ledger entries.

---

## API Endpoints Summary

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/api/b2b/auth/request-otp` / `verify-otp` | OTP authentication issuing HMAC bearer token |
| `POST` | `/api/b2b/onboarding` | Submit business KYC, branch & credit profile |
| `GET` | `/api/b2b/dashboard` | Business profile, KYC status, branches & credit meter |
| `POST` | `/api/b2b/branches` | Add additional delivery branch (PIN-validated) |
| `GET` | `/api/b2b/catalog` | Contract-priced catalog with case multiples |
| `POST` | `/api/b2b/orders` | Idempotent bulk PO (auto-confirmed or queued for approval) |
| `GET` | `/api/b2b/orders` | List organization orders & approval statuses |
| `GET` | `/api/b2b/approvals` | List B2B approval requests |
| `POST` | `/api/b2b/approvals/{id}/decision` | Approve (reserves FEFO stock) or reject pending PO |
| `GET` / `POST` | `/api/b2b/templates` | List or create recurring bulk order templates |
| `POST` | `/api/b2b/templates/{id}/order` | Trigger a PO from a saved recurring template |
| `GET` | `/api/b2b/invoices-ledger` | Filterable invoices (`status`) & receivables ledger |

---

## Running Locally (via Core Repo)

```powershell
docker compose up --build -d
```

- **B2B Buyer Portal UI:** `http://localhost:8001/b2b/ui/index.html`
- **Swagger / OpenAPI Docs:** `http://localhost:8001/docs`
- **Demo Credentials:** Mobile `9000000002` | OTP `1234` (**Hotel Sunrise Hospitality Pvt Ltd**)
