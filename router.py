"""FastAPI Router for B2B Buyer Portal Persona (/api/b2b)."""

from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from b2b.schemas import (
    B2BBulkOrderRequest,
    B2BOTPRequest,
    B2BOTPVerify,
    BranchCreate,
    BusinessOnboardRequest,
)
from b2b.service import get_verified_business, place_b2b_bulk_order
from db.database import get_db
from db.models import (
    Branch,
    Business,
    BusinessDocument,
    CreditProfile,
    Invoice,
    LedgerEntry,
    Order,
    Product,
    User,
)
from shared.config import settings
from shared.security import create_access_token, generate_otp, record_audit, require_role
from shared.services import resolve_variant_price, validate_serviceability

router = APIRouter(prefix="/api/b2b", tags=["B2B Buyer Portal"])


@router.post("/auth/request-otp")
def b2b_request_otp(payload: B2BOTPRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.mobile == payload.mobile).first()
    if not user:
        user = User(mobile=payload.mobile, full_name=payload.full_name or "B2B Buyer", role="b2b")
        db.add(user)
        db.flush()
    otp = "1234" if payload.mobile.startswith("900000") else generate_otp()
    user.otp_code = otp
    user.otp_expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.OTP_EXPIRY_MINUTES)
    db.commit()
    return {"message": "OTP sent", "mobile": user.mobile, "demo_otp": otp}


@router.post("/auth/verify-otp")
def b2b_verify_otp(payload: B2BOTPVerify, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.mobile == payload.mobile, User.role == "b2b").first()
    if not user or user.otp_code != payload.otp:
        raise HTTPException(status_code=401, detail="Invalid B2B mobile or OTP")
    user.is_verified = True
    user.otp_code = None
    token = create_access_token(user.id, user.role)
    record_audit(db, user.id, "B2B_LOGIN", "User", user.id)
    db.commit()
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "full_name": user.full_name, "role": user.role, "mobile": user.mobile},
    }


@router.post("/onboarding")
def submit_business_onboarding(
    payload: BusinessOnboardRequest,
    user: User = Depends(require_role("b2b")),
    db: Session = Depends(get_db),
):
    validate_serviceability(db, payload.pin_code)
    existing = db.query(Business).filter(Business.owner_user_id == user.id).first()
    if existing:
        raise HTTPException(status_code=400, detail="Business profile already exists for this user")

    biz = Business(
        owner_user_id=user.id,
        legal_name=payload.legal_name,
        business_type=payload.business_type,
        tax_id=payload.tax_id,
        kyc_status="pending",
        requires_po=payload.requires_po,
    )
    db.add(biz)
    db.flush()

    db.add(
        BusinessDocument(
            business_id=biz.id,
            doc_type=payload.doc_type,
            doc_number=payload.doc_number,
            status="pending",
        )
    )
    db.add(
        Branch(
            business_id=biz.id,
            branch_name=payload.branch_name,
            bill_to_address=payload.bill_to_address,
            ship_to_address=payload.ship_to_address,
            pin_code=payload.pin_code,
            contact_name=payload.contact_name,
            contact_phone=payload.contact_phone,
        )
    )
    db.add(CreditProfile(business_id=biz.id, credit_limit=0.0, used_credit=0.0, credit_days=15))
    record_audit(db, user.id, "B2B_KYC_SUBMITTED", "Business", biz.id)
    db.commit()
    return {"business_id": biz.id, "kyc_status": biz.kyc_status}


@router.get("/dashboard")
def b2b_dashboard(user: User = Depends(require_role("b2b")), db: Session = Depends(get_db)):
    biz = db.query(Business).filter(Business.owner_user_id == user.id).first()
    if not biz:
        return {"onboarded": False, "business": None}
    cp = biz.credit_profile
    return {
        "onboarded": True,
        "business": {
            "id": biz.id,
            "legal_name": biz.legal_name,
            "business_type": biz.business_type,
            "tax_id": biz.tax_id,
            "kyc_status": biz.kyc_status,
            "requires_po": biz.requires_po,
        },
        "branches": [
            {
                "id": b.id,
                "branch_name": b.branch_name,
                "bill_to_address": b.bill_to_address,
                "ship_to_address": b.ship_to_address,
                "pin_code": b.pin_code,
            }
            for b in biz.branches
        ],
        "credit": {
            "credit_limit": cp.credit_limit if cp else 0.0,
            "used_credit": cp.used_credit if cp else 0.0,
            "available_credit": round((cp.credit_limit - cp.used_credit), 2) if cp else 0.0,
            "credit_days": cp.credit_days if cp else 0,
            "overdue_amount": cp.overdue_amount if cp else 0.0,
            "is_blocked": cp.is_blocked if cp else False,
        },
    }


@router.post("/branches")
def add_branch(
    payload: BranchCreate, user: User = Depends(require_role("b2b")), db: Session = Depends(get_db)
):
    biz = get_verified_business(db, user.id)
    validate_serviceability(db, payload.pin_code)
    branch = Branch(business_id=biz.id, **payload.model_dump())
    db.add(branch)
    db.commit()
    db.refresh(branch)
    return branch


@router.get("/catalog")
def b2b_contract_catalog(user: User = Depends(require_role("b2b")), db: Session = Depends(get_db)):
    biz = db.query(Business).filter(Business.owner_user_id == user.id).first()
    biz_id = biz.id if biz else None
    products = db.query(Product).filter(Product.status == "active").all()
    return [
        {
            "id": p.id,
            "name": p.name,
            "category": p.category,
            "tax_rate": p.tax_rate,
            "variants": [
                {
                    "id": v.id,
                    "sku": v.sku,
                    "pack_size": v.pack_size,
                    "case_multiple": v.case_multiple,
                    "mrp": v.mrp,
                    "contract_price": resolve_variant_price(db, v, "b2b", v.case_multiple, business_id=biz_id),
                }
                for v in p.variants
                if v.status == "active"
            ],
        }
        for p in products
    ]


@router.post("/orders")
def create_b2b_order(
    payload: B2BBulkOrderRequest, user: User = Depends(require_role("b2b")), db: Session = Depends(get_db)
):
    order = place_b2b_bulk_order(db, user, payload)
    return {
        "order_id": order.id,
        "order_number": order.order_number,
        "po_number": order.po_number,
        "total_amount": order.total_amount,
        "payment_status": order.payment_status,
        "status": order.status,
        "delivery_otp": order.delivery_otp,
    }


@router.get("/orders")
def list_b2b_orders(user: User = Depends(require_role("b2b")), db: Session = Depends(get_db)):
    biz = db.query(Business).filter(Business.owner_user_id == user.id).first()
    if not biz:
        return []
    orders = db.query(Order).filter(Order.business_id == biz.id).order_by(Order.id.desc()).all()
    return [
        {
            "id": o.id,
            "order_number": o.order_number,
            "po_number": o.po_number,
            "total_amount": o.total_amount,
            "payment_status": o.payment_status,
            "status": o.status,
            "delivery_otp": o.delivery_otp,
            "requested_delivery_date": o.requested_delivery_date.isoformat(),
        }
        for o in orders
    ]


@router.get("/invoices-ledger")
def get_invoices_and_ledger(user: User = Depends(require_role("b2b")), db: Session = Depends(get_db)):
    biz = db.query(Business).filter(Business.owner_user_id == user.id).first()
    if not biz:
        return {"invoices": [], "ledger": []}
    invoices = db.query(Invoice).filter(Invoice.business_id == biz.id).order_by(Invoice.id.desc()).all()
    ledger = db.query(LedgerEntry).filter(LedgerEntry.business_id == biz.id).order_by(LedgerEntry.id.desc()).all()
    return {
        "invoices": [
            {
                "invoice_number": i.invoice_number,
                "total_amount": i.total_amount,
                "status": i.status,
                "due_date": i.due_date.isoformat() if i.due_date else None,
            }
            for i in invoices
        ],
        "ledger": [
            {
                "entry_type": l.entry_type,
                "amount": l.amount,
                "reference": l.reference,
                "created_at": l.created_at.isoformat(),
            }
            for l in ledger
        ],
    }
