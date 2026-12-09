"""Duplicate transaction detection across SMS and UPI screenshot sources."""

from __future__ import annotations

import datetime as dt
from typing import Optional

from sqlalchemy.orm import Session

from categorizer.dictionary import normalize_merchant_name
from db.models import Transaction


def _merchants_match(m1: str, m2: str) -> bool:
    n1 = normalize_merchant_name(m1)
    n2 = normalize_merchant_name(m2)
    if not n1 or not n2:
        return False
    if n1 == n2:
        return True
    # Handle minor truncation differences between SMS and screenshot (e.g. "Swiggy" vs "Swiggy Instamart")
    # Require shorter string >= 4 chars and token-prefix match to avoid false positives.
    shorter, longer = (n1, n2) if len(n1) <= len(n2) else (n2, n1)
    return len(shorter) >= 4 and (longer.startswith(shorter + " ") or longer.endswith(" " + shorter))


def find_duplicate_transaction(
    db: Session,
    user_id: int,
    amount: float,
    tx_date: dt.date,
    merchant: str,
    txn_ref: Optional[str] = None,
) -> Optional[Transaction]:
    """Return an existing Transaction if this payment appears to be a duplicate.

    Matches on:
    1. Exact `txn_ref` (UPI Ref / UTR / Transaction ID), OR
    2. Same `amount` (within Rs. 0.01) + same `date` + matching `merchant`.
    """
    if txn_ref:
        clean_ref = txn_ref.strip()
        if clean_ref:
            ref_match = (
                db.query(Transaction)
                .filter(Transaction.user_id == user_id, Transaction.txn_ref == clean_ref)
                .first()
            )
            if ref_match is not None:
                return ref_match

    same_day_candidates = (
        db.query(Transaction)
        .filter(
            Transaction.user_id == user_id,
            Transaction.date == tx_date,
            Transaction.amount >= amount - 0.01,
            Transaction.amount <= amount + 0.01,
        )
        .all()
    )
    for existing in same_day_candidates:
        if _merchants_match(existing.merchant, merchant):
            return existing

    return None

