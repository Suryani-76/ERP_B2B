"""Business logic for B2B Buyer Portal (KYC, contract pricing, PO, approvals, credit, templates)."""

from datetime import date, datetime, timedelta, timezone
from fastapi import HTTPException
from sqlalchemy.orm import Session

from b2b.schemas import B2BBulkOrderRequest
from db.models import (
    B2BApprovalRequest,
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
from domain.rules import calculate_line_totals, compute_earliest_delivery_date
from shared.config import settings
from shared.security import record_audit
from shared.services import (
    allocate_fefo_batch,
    append_order_status,
    generate_delivery_otp,
    generate_order_number,
    get_variant_or_404,
    record_outbox_event,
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
        unit_price = resolve_variant_price(db, variant, "b2b", item.quantity, business_id=biz.id)
        calc = calculate_line_totals(unit_price, item.quantity, product.tax_rate)
        subtotal += calc.subtotal
        tax_total += calc.tax_amount
        lines_data.append(
            {
                "variant_id": variant.id,
                "sku": variant.sku,
                "product_name": f"{product.name} ({variant.pack_size})",
                "quantity": item.quantity,
                "unit_price": unit_price,
                "tax_amount": calc.tax_amount,
                "line_total": calc.line_total,
                "allocated_batch_id": None,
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

    needs_approval = payload.require_approval or (total_amount >= settings.B2B_APPROVAL_THRESHOLD)
    earliest_date, _ = compute_earliest_delivery_date(cutoff_hour_ist=settings.SUBSCRIPTION_CUTOFF_HOUR)
    req_date = payload.requested_delivery_date or earliest_date

    if needs_approval:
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
            payment_status="pending",
            approval_status="pending_approval",
            status="on_hold",
            delivery_otp=generate_delivery_otp(),
        )
        db.add(order)
        db.flush()
        for ld in lines_data:
            db.add(OrderLine(order_id=order.id, **ld))

        reason = (
            f"Order total ₹{total_amount} >= approval threshold ₹{settings.B2B_APPROVAL_THRESHOLD}"
            if total_amount >= settings.B2B_APPROVAL_THRESHOLD
            else "Manual approval requested by buyer"
        )
        req = B2BApprovalRequest(
            order_id=order.id,
            business_id=biz.id,
            requested_by_user_id=user.id,
            status="pending",
            threshold_reason=reason,
        )
        db.add(req)
        append_order_status(db, order, "on_hold", f"Awaiting B2B approval: {reason}", user.id)
        record_outbox_event(
            db,
            "b2b.approval.requested",
            "Order",
            order.id,
            {"order_number": order.order_number, "business_id": biz.id, "total_amount": total_amount},
        )
        record_audit(db, user.id, "B2B_APPROVAL_REQUESTED", "Order", order.id, reason)
        db.commit()
        db.refresh(order)
        return order

    # Auto-approved path: reserve FEFO batches & finalize credit/invoice
    for ld in lines_data:
        batch = allocate_fefo_batch(db, ld["variant_id"], ld["quantity"])
        ld["allocated_batch_id"] = batch.id

    if payload.payment_method == "credit" and credit_profile:
        credit_profile.used_credit = round(credit_profile.used_credit + total_amount, 2)
        payment_status = "credit_approved"
    else:
        payment_status = "paid"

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
    _create_b2b_invoice_and_ledger(db, biz, order, credit_profile)
    record_outbox_event(
        db,
        "b2b.order.placed",
        "Order",
        order.id,
        {"order_number": order.order_number, "po_number": order.po_number, "total_amount": total_amount},
    )
    record_audit(db, user.id, "B2B_ORDER_CREATED", "Order", order.id, f"PO={payload.po_number}, Total={total_amount}")
    db.commit()
    db.refresh(order)
    return order


def _create_b2b_invoice_and_ledger(
    db: Session,
    biz: Business,
    order: Order,
    credit_profile: CreditProfile | None,
) -> None:
    due_date = date.today() + timedelta(days=credit_profile.credit_days if credit_profile else 0)
    db.add(
        Invoice(
            invoice_number=f"INV-{order.order_number}",
            order_id=order.id,
            business_id=biz.id,
            subtotal=order.subtotal,
            tax_amount=order.tax_amount,
            total_amount=order.total_amount,
            status="issued" if order.payment_method == "credit" else "paid",
            due_date=due_date,
        )
    )
    db.add(
        LedgerEntry(
            business_id=biz.id,
            order_id=order.id,
            entry_type="debit",
            amount=order.total_amount,
            reference=f"PO {order.po_number or order.order_number}",
        )
    )
    if order.payment_method == "online":
        db.add(
            Payment(
                order_id=order.id,
                amount=order.total_amount,
                method="online",
                gateway_ref=f"B2B-PAY-{order.order_number}",
                status="verified",
                verified_server_side=True,
            )
        )


def decide_b2b_approval(
    db: Session,
    user: User,
    approval_id: int,
    decision: str,
    notes: str | None = None,
) -> tuple[B2BApprovalRequest, Order]:
    biz = get_verified_business(db, user.id)
    req = (
        db.query(B2BApprovalRequest)
        .filter(B2BApprovalRequest.id == approval_id, B2BApprovalRequest.business_id == biz.id)
        .first()
    )
    if not req:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if req.status != "pending":
        raise HTTPException(status_code=400, detail=f"Approval already decided ({req.status})")

    order = db.query(Order).filter(Order.id == req.order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    req.approver_user_id = user.id
    req.decision_notes = notes
    req.decided_at = datetime.now(timezone.utc)

    if decision == "reject":
        req.status = "rejected"
        order.approval_status = "rejected"
        append_order_status(db, order, "cancelled", f"B2B approval rejected: {notes or 'No notes'}", user.id)
        record_outbox_event(
            db,
            "b2b.approval.rejected",
            "Order",
            order.id,
            {"order_number": order.order_number, "notes": notes},
        )
        record_audit(db, user.id, "B2B_APPROVAL_REJECTED", "Order", order.id, notes)
    else:
        credit_profile = db.query(CreditProfile).filter(CreditProfile.business_id == biz.id).first()
        if order.payment_method == "credit":
            if not credit_profile or credit_profile.is_blocked or credit_profile.overdue_amount > 0:
                raise HTTPException(status_code=403, detail="Credit blocked or overdue")
            avail = credit_profile.credit_limit - credit_profile.used_credit
            if order.total_amount > avail:
                raise HTTPException(status_code=403, detail="Insufficient credit at approval time")
            credit_profile.used_credit = round(credit_profile.used_credit + order.total_amount, 2)
            order.payment_status = "credit_approved"
        else:
            order.payment_status = "paid"

        for line in order.lines:
            batch = allocate_fefo_batch(db, line.variant_id, line.quantity)
            line.allocated_batch_id = batch.id

        req.status = "approved"
        order.approval_status = "approved"
        append_order_status(
            db, order, "confirmed", f"B2B approval granted & FEFO stock reserved ({notes or 'OK'})", user.id
        )
        _create_b2b_invoice_and_ledger(db, biz, order, credit_profile)
        record_outbox_event(
            db,
            "b2b.approval.approved",
            "Order",
            order.id,
            {"order_number": order.order_number, "total_amount": order.total_amount},
        )
        record_audit(db, user.id, "B2B_APPROVAL_APPROVED", "Order", order.id, notes)

    db.commit()
    db.refresh(req)
    db.refresh(order)
    return req, order
