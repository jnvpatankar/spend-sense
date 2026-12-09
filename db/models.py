"""ORM models and privacy helpers for SpendSense."""

from __future__ import annotations

import datetime as dt
import re
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from db.database import Base

_LONG_DIGITS_RE = re.compile(r"\b(\d{5,})(\d{4})\b")
_ACCT_NUMBER_RE = re.compile(
    r"(?i)(\b(?:a/c|ac|acct|account|card)\s*(?:no\.?|number|ending)?\s*[:#-]?\s*[xX*]*)\d*(\d{4})\b"
)


def sanitize_last4(value: Optional[str]) -> Optional[str]:
    """Keep at most the trailing 4 digits of an account/card identifier."""
    if not value:
        return None
    digits = re.sub(r"\D", "", str(value))
    if not digits:
        return None
    return digits[-4:]


def redact_sensitive_text(raw_text: Optional[str]) -> Optional[str]:
    """Mask long account/card numbers in raw SMS text while preserving last 4 digits."""
    if not raw_text:
        return None
    masked = _ACCT_NUMBER_RE.sub(lambda m: f"{m.group(1)}XXXX{m.group(2)}", raw_text)
    # Also mask standalone 9+ digit sequences that aren't 12-digit UPI refs if preceded by acct cues,
    # and any remaining 10+ digit account numbers with prefix digits hidden.
    masked = _LONG_DIGITS_RE.sub(
        lambda m: f"{'X' * len(m.group(1))}{m.group(2)}" if len(m.group(1)) >= 5 else m.group(0),
        masked,
    )
    return masked


class User(Base):
    """Registered SpendSense user."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="Default User")
    email: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)

    transactions: Mapped[list[Transaction]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    budgets: Mapped[list[Budget]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Transaction(Base):
    """Parsed financial transaction from SMS or UPI screenshot."""

    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("type IN ('debit', 'credit')", name="ck_transaction_type"),
        CheckConstraint("source IN ('sms', 'screenshot')", name="ck_transaction_source"),
        CheckConstraint("amount >= 0", name="ck_transaction_amount_nonneg"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    merchant: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="Other", index=True)
    date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    txn_ref: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    account_last4: Mapped[Optional[str]] = mapped_column(String(4), nullable=True)
    raw_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_anomaly: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    anomaly_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)

    user: Mapped[User] = relationship(back_populates="transactions")

    @validates("account_last4")
    def _validate_account_last4(self, _key: str, value: Optional[str]) -> Optional[str]:
        return sanitize_last4(value)

    @validates("raw_text")
    def _validate_raw_text(self, _key: str, value: Optional[str]) -> Optional[str]:
        # Even if raw_text retention is enabled, never store unmasked account numbers.
        return redact_sensitive_text(value)


class MerchantRule(Base):
    """Merchant-to-category mapping rule (user rules override system defaults)."""

    __tablename__ = "merchant_rules"
    __table_args__ = (
        CheckConstraint("set_by IN ('system', 'user')", name="ck_merchant_rule_set_by"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    merchant: Mapped[str] = mapped_column(String(200), unique=True, nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    set_by: Mapped[str] = mapped_column(String(16), nullable=False, default="user")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    @validates("merchant")
    def _normalize_merchant(self, _key: str, value: str) -> str:
        return " ".join(value.strip().lower().split())


class Budget(Base):
    """Monthly spending limit per category for a user."""

    __tablename__ = "budgets"
    __table_args__ = (
        UniqueConstraint("user_id", "category", name="uq_budget_user_category"),
        CheckConstraint("monthly_limit > 0", name="ck_budget_positive_limit"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    monthly_limit: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="budgets")

