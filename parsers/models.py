"""Shared data models for SMS and OCR transaction parsers."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Optional


@dataclass
class ParsedTransaction:
    """Normalized transaction extracted from an SMS or UPI screenshot."""

    amount: float
    type: str  # "debit" or "credit"
    merchant: str
    date: dt.date
    source: str  # "sms" or "screenshot"
    account_last4: Optional[str] = None
    txn_ref: Optional[str] = None
    bank: Optional[str] = None
    raw_text: Optional[str] = None
