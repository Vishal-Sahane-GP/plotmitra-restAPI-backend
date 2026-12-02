"""Payment bodies and replies, unchanged from FastAPI's schemas/schemas.py"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class CreateOrderRequest(BaseModel):
    plan_id: int
    purpose: str | None = None
    remark: str | None = None


class VerifyPaymentRequest(BaseModel):
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str


class PaymentTransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    razorpay_order_id: str
    razorpay_payment_id: str | None = None
    amount: float
    currency: str
    plan_id: int | None = None
    purpose: str | None = None
    status: str
    remark: str | None = None
    created_at: datetime
