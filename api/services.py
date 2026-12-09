"""Shared domain services backing FastAPI endpoints."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from anomaly.detector import evaluate_user_anomalies
from api.schemas import (
    BudgetStatusOut,
    CategorySpendOut,
    DailyTrendOut,
    DashboardSummaryOut,
    MerchantSpendOut,
    TransactionOut,
)
from categorizer.service import CategorizerService
from config import BUDGET_WARNING_RATIO
from db.dedup import find_duplicate_transaction
from db.models import Budget, Transaction, User
from parsers.models import ParsedTransaction


def get_or_create_user(db: Session, user_id: int = 1) -> User:
    """Ensure the target user exists, creating a default profile on first access."""
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        user = User(id=user_id, name=f"User {user_id}" if user_id != 1 else "Default User")
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


def resolve_target_month(db: Session, user_id: int, requested_month: Optional[str] = None) -> tuple[str, list[str]]:
    """Return (active_month_yyyy_mm, sorted_available_months_desc)."""
    dates = [
        row[0]
        for row in db.query(Transaction.date).filter(Transaction.user_id == user_id).all()
    ]
    months = sorted({d.strftime("%Y-%m") for d in dates}, reverse=True)
    if requested_month:
        return requested_month, months
    if months:
        return months[0], months
    return dt.date.today().strftime("%Y-%m"), []


def compute_budget_statuses(db: Session, user_id: int, month: str) -> list[BudgetStatusOut]:
    """Calculate monthly spend vs. limit per budgeted category, flagging >=80% usage."""
    budgets = db.query(Budget).filter(Budget.user_id == user_id).order_by(Budget.category.asc()).all()
    if not budgets:
        return []

    year, mon = map(int, month.split("-"))
    month_start = dt.date(year, mon, 1)
    if mon == 12:
        next_month = dt.date(year + 1, 1, 1)
    else:
        next_month = dt.date(year, mon + 1, 1)

    debits = (
        db.query(Transaction)
        .filter(
            Transaction.user_id == user_id,
            Transaction.type == "debit",
            Transaction.date >= month_start,
            Transaction.date < next_month,
        )
        .all()
    )
    spend_by_cat: dict[str, float] = defaultdict(float)
    for tx in debits:
        spend_by_cat[tx.category] += float(tx.amount)

    statuses: list[BudgetStatusOut] = []
    for b in budgets:
        spent = round(spend_by_cat.get(b.category, 0.0), 2)
        limit_val = float(b.monthly_limit)
        ratio = spent / limit_val if limit_val > 0 else 0.0
        pct = round(ratio * 100.0, 1)
        remaining = round(limit_val - spent, 2)

        if ratio >= 1.0:
            status = "exceeded"
            msg = f"{b.category} budget exceeded ({pct:.0f}% of ₹{limit_val:,.0f})"
        elif ratio >= BUDGET_WARNING_RATIO:
            status = "warning"
            msg = f"{b.category} budget at {pct:.0f}% (₹{spent:,.0f} / ₹{limit_val:,.0f})"
        else:
            status = "ok"
            msg = None

        statuses.append(
            BudgetStatusOut(
                category=b.category,
                monthly_limit=limit_val,
                spent=spent,
                remaining=remaining,
                usage_pct=pct,
                status=status,
                message=msg,
            )
        )
    return statuses


def ingest_parsed_transactions(
    db: Session,
    user_id: int,
    parsed_items: Iterable[ParsedTransaction],
    categorizer: CategorizerService,
    keep_raw_text: bool = False,
) -> tuple[list[Transaction], int, list[Transaction], list[BudgetStatusOut]]:
    """Deduplicate, categorize, persist parsed transactions, and run anomaly + budget checks."""
    get_or_create_user(db, user_id)
    inserted: list[Transaction] = []
    duplicates = 0

    for item in parsed_items:
        dup = find_duplicate_transaction(
            db=db,
            user_id=user_id,
            amount=item.amount,
            tx_date=item.date,
            merchant=item.merchant,
            txn_ref=item.txn_ref,
        )
        if dup is not None:
            duplicates += 1
            continue

        cat_res = categorizer.categorize(item.merchant, db=db)
        tx = Transaction(
            user_id=user_id,
            amount=item.amount,
            type=item.type,
            merchant=item.merchant,
            category=cat_res.category,
            date=item.date,
            source=item.source,
            txn_ref=item.txn_ref,
            account_last4=item.account_last4,
            raw_text=item.raw_text if keep_raw_text else None,
        )
        db.add(tx)
        db.flush()
        inserted.append(tx)

    db.commit()
    for tx in inserted:
        db.refresh(tx)

    flagged = evaluate_user_anomalies(db, user_id)
    inserted_ids = {tx.id for tx in inserted}
    new_anomalies = [tx for tx in flagged if tx.id in inserted_ids]

    target_month = (
        max(tx.date for tx in inserted).strftime("%Y-%m")
        if inserted
        else dt.date.today().strftime("%Y-%m")
    )
    budget_alerts = [
        b for b in compute_budget_statuses(db, user_id, target_month) if b.status in {"warning", "exceeded"}
    ]
    return inserted, duplicates, new_anomalies, budget_alerts


def build_dashboard_summary(
    db: Session,
    user_id: int,
    requested_month: Optional[str] = None,
) -> DashboardSummaryOut:
    """Aggregate monthly category spend, top merchants, daily trends, anomalies, and budgets."""
    get_or_create_user(db, user_id)
    month, available_months = resolve_target_month(db, user_id, requested_month)
    year, mon = map(int, month.split("-"))
    month_start = dt.date(year, mon, 1)
    next_month = dt.date(year + 1, 1, 1) if mon == 12 else dt.date(year, mon + 1, 1)

    txns = (
        db.query(Transaction)
        .filter(
            Transaction.user_id == user_id,
            Transaction.date >= month_start,
            Transaction.date < next_month,
        )
        .order_by(Transaction.date.asc(), Transaction.id.asc())
        .all()
    )

    total_debit = 0.0
    total_credit = 0.0
    cat_totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    merchant_totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    daily_map: dict[dt.date, list[float]] = defaultdict(lambda: [0.0, 0.0])
    anomalies: list[TransactionOut] = []

    for tx in txns:
        amt = float(tx.amount)
        if tx.type == "debit":
            total_debit += amt
            cat_totals[tx.category][0] += amt
            cat_totals[tx.category][1] += 1
            merchant_totals[tx.merchant][0] += amt
            merchant_totals[tx.merchant][1] += 1
            daily_map[tx.date][0] += amt
        else:
            total_credit += amt
            daily_map[tx.date][1] += amt

        if tx.is_anomaly:
            anomalies.append(TransactionOut.model_validate(tx))

    spend_by_category = sorted(
        [
            CategorySpendOut(category=cat, amount=round(vals[0], 2), count=int(vals[1]))
            for cat, vals in cat_totals.items()
        ],
        key=lambda x: x.amount,
        reverse=True,
    )
    top_merchants = sorted(
        [
            MerchantSpendOut(merchant=merch, amount=round(vals[0], 2), count=int(vals[1]))
            for merch, vals in merchant_totals.items()
        ],
        key=lambda x: x.amount,
        reverse=True,
    )[:10]
    daily_trend = [
        DailyTrendOut(date=day, debit=round(vals[0], 2), credit=round(vals[1], 2))
        for day, vals in sorted(daily_map.items())
    ]

    budgets = compute_budget_statuses(db, user_id, month)

    return DashboardSummaryOut(
        month=month,
        available_months=available_months,
        total_debit=round(total_debit, 2),
        total_credit=round(total_credit, 2),
        net_flow=round(total_credit - total_debit, 2),
        transaction_count=len(txns),
        spend_by_category=spend_by_category,
        top_merchants=top_merchants,
        daily_trend=daily_trend,
        anomalies=anomalies,
        budgets=budgets,
    )

