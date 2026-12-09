"""Pydantic schemas for SpendSense FastAPI endpoints."""

from __future__ import annotations

import datetime as dt
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    amount: float
    type: str
    merchant: str
    category: str
    date: dt.date
    source: str
    txn_ref: Optional[str] = None
    account_last4: Optional[str] = None
    is_anomaly: bool = False
    anomaly_reason: Optional[str] = None


class SMSIngestRequest(BaseModel):
    sms_text: str = Field(..., min_length=1, description="Single or bulk pasted bank/UPI SMS text")
    user_id: int = 1
    keep_raw_text: bool = False


class IngestResponse(BaseModel):
    inserted_count: int
    duplicate_count: int
    ignored_count: int
    transactions: list[TransactionOut]
    anomalies_flagged: list[TransactionOut]
    budget_alerts: list["BudgetStatusOut"]


class CategoryCorrectionRequest(BaseModel):
    category: str
    create_rule: bool = True
    apply_to_merchant_history: bool = True


class MerchantRuleCreate(BaseModel):
    merchant: str = Field(..., min_length=1)
    category: str


class MerchantRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    merchant: str
    category: str
    set_by: str


class BudgetUpsertRequest(BaseModel):
    user_id: int = 1
    category: str
    monthly_limit: float = Field(..., gt=0)


class BudgetStatusOut(BaseModel):
    category: str
    monthly_limit: float
    spent: float
    remaining: float
    usage_pct: float
    status: str  # "ok", "warning", "exceeded"
    message: Optional[str] = None


class CategorySpendOut(BaseModel):
    category: str
    amount: float
    count: int


class MerchantSpendOut(BaseModel):
    merchant: str
    amount: float
    count: int


class DailyTrendOut(BaseModel):
    date: dt.date
    debit: float
    credit: float


class DashboardSummaryOut(BaseModel):
    month: str
    available_months: list[str]
    total_debit: float
    total_credit: float
    net_flow: float
    transaction_count: int
    spend_by_category: list[CategorySpendOut]
    top_merchants: list[MerchantSpendOut]
    daily_trend: list[DailyTrendOut]
    anomalies: list[TransactionOut]
    budgets: list[BudgetStatusOut]

