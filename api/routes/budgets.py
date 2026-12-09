"""Monthly category budget routes."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from api.events import broker
from api.schemas import BudgetStatusOut, BudgetUpsertRequest
from api.services import compute_budget_statuses, get_or_create_user, resolve_target_month
from config import CATEGORIES
from db.database import get_db
from db.models import Budget

router = APIRouter(tags=["budgets"])


@router.get("/budgets", response_model=list[BudgetStatusOut])
def list_budgets(
    user_id: int = 1,
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    db: Session = Depends(get_db),
) -> list[BudgetStatusOut]:
    """List monthly category budgets along with current spend and >=80% warning flags."""
    get_or_create_user(db, user_id)
    active_month, _ = resolve_target_month(db, user_id, month)
    return compute_budget_statuses(db=db, user_id=user_id, month=active_month)


@router.put("/budgets", response_model=BudgetStatusOut)
def upsert_budget(
    payload: BudgetUpsertRequest,
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    db: Session = Depends(get_db),
) -> BudgetStatusOut:
    """Create or update a monthly budget limit for a category."""
    if payload.category not in CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid category {payload.category!r}. Allowed: {CATEGORIES}",
        )

    get_or_create_user(db, payload.user_id)
    budget = (
        db.query(Budget)
        .filter(Budget.user_id == payload.user_id, Budget.category == payload.category)
        .first()
    )
    if budget is None:
        budget = Budget(
            user_id=payload.user_id,
            category=payload.category,
            monthly_limit=payload.monthly_limit,
        )
        db.add(budget)
    else:
        budget.monthly_limit = payload.monthly_limit

    db.commit()
    broker.publish("dashboard_update", {"reason": "budget_updated", "user_id": payload.user_id})
    active_month, _ = resolve_target_month(db, payload.user_id, month)
    statuses = compute_budget_statuses(db=db, user_id=payload.user_id, month=active_month)
    for status in statuses:
        if status.category == payload.category:
            return status
    raise HTTPException(status_code=500, detail="Failed to compute updated budget status.")

