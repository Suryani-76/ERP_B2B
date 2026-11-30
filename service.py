"""Business logic for B2B Buyer Portal (KYC enforcement, contract pricing, PO, credit blocking)."""

from datetime import date, timedelta
from fastapi import HTTPException
from sqlalchemy.orm import Session

from b2b.schemas import B2BBulkOrderRequest
from db.models import (
    Branch,
    Business,
    CreditProfile,
    Invoice,
    LedgerEntry,
    Order,
    OrderLine,
    Payment,
    User,
)
from shared.security import record_audit
from shared.services import (
    allocate_fefo_batch,
    append_order_status,
    generate_delivery_otp,
    generate_order_number,
    get_variant_or_404,
    resolve_variant_price,
    validate_serviceability,
)


def get_verified_business(db: Session, user_id: int) -> Business:
    biz = db.query(Business).filter(Business.owner_user_id == user_id).first()
    if not biz:
        raise HTTPException(status_code=404, detail="No business profile found. Complete B2B onboarding first.")
    if biz.kyc_status != "verified":
        raise HTTPException(
            status_code=403,
            detail=f"Business KYC status is '{biz.kyc_status}'. Ordering is restricted until KYC is verified.",
        )
    return biz


def place_b2b_bulk_order(db: Session, user: User, payload: B2BBulkOrderRequest) -> Order:
    biz = get_verified_business(db, user.id)
    branch = db.query(Branch).filter(Branch.id == payload.branch_id, Branch.business_id == biz.id).first()
    if not branch:
        raise HTTPException(status_code=404, detail="Business branch not found")

    if biz.requires_po and not payload.po_number:
        raise HTTPException(status_code=400, detail="PO number is mandatory for this B2B account")

    validate_serviceability(db, branch.pin_code, payload.delivery_slot)
    if not payload.items:
        raise HTTPException(status_code=400, detail="Order must include at least one SKU")

    subtotal = 0.0
    tax_total = 0.0
    lines_data = []

    for item in payload.items:
        variant, product = get_variant_or_404(db, item.variant_id)
        if item.quantity % variant.case_multiple != 0:
            raise HTTPException(
                status_code=400,
                detail=f"SKU {variant.sku} must be ordered in case multiples of {variant.case_multiple}",
            )
        batch = allocate_fefo_batch(db, variant.id, item.quantity)
        unit_price = resolve_variant_price(db, variant, "b2b", item.quantity, business_id=biz.id)
        line_sub = round(unit_price * item.quantity, 2)
        line_tax = round(line_sub * product.tax_rate, 2)
        subtotal += line_sub
        tax_total += line_tax
        lines_data.append(
            {
                "variant_id": variant.id,
                "sku": variant.sku,
                "product_name": f"{product.name} ({variant.pack_size})",
                "quantity": item.quantity,
                "unit_price": unit_price,
                "tax_amount": line_tax,
                "line_total": round(line_sub + line_tax, 2),
                "allocated_batch_id": batch.id,
            }
        )

    total_amount = round(subtotal + tax_total, 2)
    credit_profile = db.query(CreditProfile).filter(CreditProfile.business_id == biz.id).first()

    if payload.payment_method == "credit":
        if not credit_profile:
            raise HTTPException(status_code=403, detail="Credit profile not configured for business")
        if credit_profile.is_blocked or credit_profile.overdue_amount > 0:
            raise HTTPException(
                status_code=403,
                detail=f"Credit blocked: {credit_profile.block_reason or 'Overdue balance exists'}",
            )
        available_credit = credit_profile.credit_limit - credit_profile.used_credit
        if total_amount > available_credit:
            raise HTTPException(
                status_code=403,
                detail=f"Order total ({total_amount}) exceeds available credit ({round(available_credit, 2)})",
            )
        credit_profile.used_credit = round(credit_profile.used_credit + total_amount, 2)
        payment_status = "credit_approved"
    else:
        payment_status = "paid"

    req_date = payload.requested_delivery_date or (date.today() + timedelta(days=1))
    order = Order(
        order_number=generate_order_number("b2b"),
        channel="b2b",
        user_id=user.id,
        business_id=biz.id,
        branch_id=branch.id,
        address_snapshot=f"{branch.branch_name}: {branch.ship_to_address}",
        pin_code=branch.pin_code,
        delivery_slot=payload.delivery_slot,
        requested_delivery_date=req_date,
        po_number=payload.po_number,
        subtotal=round(subtotal, 2),
        tax_amount=round(tax_total, 2),
        total_amount=total_amount,
        payment_method=payload.payment_method,
        payment_status=payment_status,
        approval_status="approved",
        status="confirmed",
        delivery_otp=generate_delivery_otp(),
    )
    db.add(order)
    db.flush()

    for ld in lines_data:
        db.add(OrderLine(order_id=order.id, **ld))

    append_order_status(db, order, "confirmed", f"B2B PO {payload.po_number or 'N/A'} confirmed", user.id)

    due_date = date.today() + timedelta(days=credit_profile.credit_days if credit_profile else 0)
    db.add(
        Invoice(
            invoice_number=f"INV-{order.order_number}",
            order_id=order.id,
            business_id=biz.id,
            subtotal=order.subtotal,
            tax_amount=order.tax_amount,
            total_amount=order.total_amount,
            status="issued" if payload.payment_method == "credit" else "paid",
            due_date=due_date,
        )
    )
    db.add(
        LedgerEntry(
            business_id=biz.id,
            order_id=order.id,
            entry_type="debit",
            amount=total_amount,
            reference=f"PO {payload.po_number or order.order_number}",
        )
    )
    if payload.payment_method == "online":
        db.add(
            Payment(
                order_id=order.id,
                amount=total_amount,
                method="online",
                gateway_ref=f"B2B-PAY-{order.order_number}",
                status="verified",
                verified_server_side=True,
            )
        )

    record_audit(db, user.id, "B2B_ORDER_CREATED", "Order", order.id, f"PO={payload.po_number}, Total={total_amount}")
    db.commit()
    db.refresh(order)
    return order
