"""FastAPI Router for B2B Buyer Portal Persona (/api/b2b)."""

import json
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from b2b.schemas import (
    ApprovalDecisionRequest,
    B2BBulkOrderRequest,
    B2BOTPRequest,
    B2BOTPVerify,
    BranchCreate,
    BulkOrderItem,
    BusinessOnboardRequest,
    RecurringTemplateCreate,
    TemplateOrderTriggerRequest,
)
from b2b.service import decide_b2b_approval, get_verified_business, place_b2b_bulk_order
from db.database import get_db
from db.models import (
    B2BApprovalRequest,
    B2BRecurringTemplate,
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
from shared.services import (
    get_idempotent_response,
    resolve_variant_price,
    save_idempotent_response,
    validate_serviceability,
)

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
    payload: B2BBulkOrderRequest,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    user: User = Depends(require_role("b2b")),
    db: Session = Depends(get_db),
):
    scope = f"b2b_order:{user.id}"
    cached = get_idempotent_response(db, idempotency_key, scope)
    if cached:
        return cached

    order = place_b2b_bulk_order(db, user, payload)
    resp = {
        "order_id": order.id,
        "order_number": order.order_number,
        "po_number": order.po_number,
        "total_amount": order.total_amount,
        "payment_status": order.payment_status,
        "approval_status": order.approval_status,
        "status": order.status,
        "delivery_otp": order.delivery_otp,
    }
    if idempotency_key:
        save_idempotent_response(db, idempotency_key, scope, resp)
        db.commit()
    return resp


@router.get("/approvals")
def list_b2b_approvals(user: User = Depends(require_role("b2b")), db: Session = Depends(get_db)):
    biz = db.query(Business).filter(Business.owner_user_id == user.id).first()
    if not biz:
        return []
    reqs = (
        db.query(B2BApprovalRequest)
        .filter(B2BApprovalRequest.business_id == biz.id)
        .order_by(B2BApprovalRequest.id.desc())
        .all()
    )
    out = []
    for r in reqs:
        order = db.query(Order).filter(Order.id == r.order_id).first()
        out.append(
            {
                "approval_id": r.id,
                "order_id": r.order_id,
                "order_number": order.order_number if order else None,
                "po_number": order.po_number if order else None,
                "total_amount": order.total_amount if order else 0.0,
                "status": r.status,
                "threshold_reason": r.threshold_reason,
                "decision_notes": r.decision_notes,
                "created_at": r.created_at.isoformat(),
            }
        )
    return out


@router.post("/approvals/{approval_id}/decision")
def review_b2b_approval(
    approval_id: int,
    payload: ApprovalDecisionRequest,
    user: User = Depends(require_role("b2b")),
    db: Session = Depends(get_db),
):
    req, order = decide_b2b_approval(db, user, approval_id, payload.decision, payload.notes)
    return {
        "approval_id": req.id,
        "approval_status": req.status,
        "order_id": order.id,
        "order_number": order.order_number,
        "order_status": order.status,
        "payment_status": order.payment_status,
    }


@router.get("/templates")
def list_recurring_templates(user: User = Depends(require_role("b2b")), db: Session = Depends(get_db)):
    biz = db.query(Business).filter(Business.owner_user_id == user.id).first()
    if not biz:
        return []
    tmpls = (
        db.query(B2BRecurringTemplate)
        .filter(B2BRecurringTemplate.business_id == biz.id, B2BRecurringTemplate.is_active.is_(True))
        .order_by(B2BRecurringTemplate.id.desc())
        .all()
    )
    return [
        {
            "id": t.id,
            "name": t.name,
            "branch_id": t.branch_id,
            "weekdays": t.weekdays,
            "delivery_slot": t.delivery_slot,
            "payment_method": t.payment_method,
            "items": json.loads(t.items_json),
        }
        for t in tmpls
    ]


@router.post("/templates")
def create_recurring_template(
    payload: RecurringTemplateCreate,
    user: User = Depends(require_role("b2b")),
    db: Session = Depends(get_db),
):
    biz = get_verified_business(db, user.id)
    branch = db.query(Branch).filter(Branch.id == payload.branch_id, Branch.business_id == biz.id).first()
    if not branch:
        raise HTTPException(status_code=404, detail="Business branch not found")
    tmpl = B2BRecurringTemplate(
        business_id=biz.id,
        branch_id=branch.id,
        name=payload.name,
        weekdays=payload.weekdays,
        delivery_slot=payload.delivery_slot,
        payment_method=payload.payment_method,
        items_json=json.dumps([i.model_dump() for i in payload.items]),
    )
    db.add(tmpl)
    record_audit(db, user.id, "B2B_TEMPLATE_CREATED", "B2BRecurringTemplate", payload.name)
    db.commit()
    db.refresh(tmpl)
    return {"template_id": tmpl.id, "name": tmpl.name, "weekdays": tmpl.weekdays}


@router.post("/templates/{template_id}/order")
def order_from_template(
    template_id: int,
    payload: TemplateOrderTriggerRequest,
    user: User = Depends(require_role("b2b")),
    db: Session = Depends(get_db),
):
    biz = get_verified_business(db, user.id)
    tmpl = (
        db.query(B2BRecurringTemplate)
        .filter(B2BRecurringTemplate.id == template_id, B2BRecurringTemplate.business_id == biz.id)
        .first()
    )
    if not tmpl:
        raise HTTPException(status_code=404, detail="Recurring template not found")
    items = [BulkOrderItem(**i) for i in json.loads(tmpl.items_json)]
    po_num = payload.po_number or f"PO-TMPL-{tmpl.id}-{datetime.now(timezone.utc).strftime('%y%m%d%H%M')}"
    order_req = B2BBulkOrderRequest(
        branch_id=tmpl.branch_id,
        delivery_slot=tmpl.delivery_slot,
        requested_delivery_date=payload.requested_delivery_date,
        po_number=po_num,
        payment_method=tmpl.payment_method,
        items=items,
    )
    order = place_b2b_bulk_order(db, user, order_req)
    return {
        "order_id": order.id,
        "order_number": order.order_number,
        "po_number": order.po_number,
        "total_amount": order.total_amount,
        "approval_status": order.approval_status,
        "status": order.status,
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
            "approval_status": o.approval_status,
            "status": o.status,
            "delivery_otp": o.delivery_otp,
            "requested_delivery_date": o.requested_delivery_date.isoformat(),
        }
        for o in orders
    ]


@router.get("/invoices-ledger")
def get_invoices_and_ledger(
    status: Optional[str] = None,
    user: User = Depends(require_role("b2b")),
    db: Session = Depends(get_db),
):
    biz = db.query(Business).filter(Business.owner_user_id == user.id).first()
    if not biz:
        return {"invoices": [], "ledger": []}
    inv_q = db.query(Invoice).filter(Invoice.business_id == biz.id)
    if status:
        inv_q = inv_q.filter(Invoice.status == status)
    invoices = inv_q.order_by(Invoice.id.desc()).all()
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
