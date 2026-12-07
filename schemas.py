"""Pydantic schemas for B2B Buyer Portal."""

from datetime import date
from typing import Optional
from pydantic import BaseModel, Field


class B2BOTPRequest(BaseModel):
    mobile: str
    full_name: Optional[str] = "Business Buyer"


class B2BOTPVerify(BaseModel):
    mobile: str
    otp: str


class BusinessOnboardRequest(BaseModel):
    legal_name: str
    business_type: str = "hotel"
    tax_id: str
    doc_type: str = "GST"
    doc_number: str
    branch_name: str
    bill_to_address: str
    ship_to_address: str
    pin_code: str
    contact_name: str
    contact_phone: str
    requires_po: bool = True


class BranchCreate(BaseModel):
    branch_name: str
    bill_to_address: str
    ship_to_address: str
    pin_code: str
    contact_name: str
    contact_phone: str


class BulkOrderItem(BaseModel):
    variant_id: int
    quantity: int = Field(..., ge=1)


class B2BBulkOrderRequest(BaseModel):
    branch_id: int
    delivery_slot: str = "06:00-08:00"
    requested_delivery_date: Optional[date] = None
    po_number: Optional[str] = None
    payment_method: str = "credit"
    require_approval: bool = False
    items: list[BulkOrderItem]


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    notes: Optional[str] = None


class RecurringTemplateCreate(BaseModel):
    branch_id: int
    name: str = Field(..., min_length=2, max_length=120)
    weekdays: str = "Mon,Thu"
    delivery_slot: str = "06:00-08:00"
    payment_method: str = "credit"
    items: list[BulkOrderItem]


class TemplateOrderTriggerRequest(BaseModel):
    po_number: Optional[str] = None
    requested_delivery_date: Optional[date] = None
