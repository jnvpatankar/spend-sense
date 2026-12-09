"""Dashboard analytics route."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from api.schemas import DashboardSummaryOut
from api.services import build_dashboard_summary
from db.database import get_db

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard", response_model=DashboardSummaryOut)
def get_dashboard(
    user_id: int = 1,
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    db: Session = Depends(get_db),
) -> DashboardSummaryOut:
    """Return aggregated monthly spend analytics, trends, anomalies, and budget status."""
    return build_dashboard_summary(db=db, user_id=user_id, requested_month=month)

