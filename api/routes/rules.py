"""Merchant rule management routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from api.events import broker
from api.schemas import MerchantRuleCreate, MerchantRuleOut
from categorizer.service import CategorizerService
from config import CATEGORIES
from db.database import get_db
from db.models import MerchantRule

router = APIRouter(tags=["rules"])
_CATEGORIZER = CategorizerService()


@router.get("/rules", response_model=list[MerchantRuleOut])
def list_rules(db: Session = Depends(get_db)) -> list[MerchantRuleOut]:
    """List all persisted merchant categorization rules."""
    rows = db.query(MerchantRule).order_by(MerchantRule.updated_at.desc()).all()
    return [MerchantRuleOut.model_validate(r) for r in rows]


@router.post("/rules", response_model=MerchantRuleOut)
def create_or_update_rule(
    payload: MerchantRuleCreate,
    db: Session = Depends(get_db),
) -> MerchantRuleOut:
    """Create or update a user merchant override rule."""
    if payload.category not in CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid category {payload.category!r}. Allowed: {CATEGORIES}",
        )
    rule = _CATEGORIZER.save_user_rule(
        db=db,
        merchant=payload.merchant,
        category=payload.category,
        update_existing_transactions=True,
    )
    broker.publish("dashboard_update", {"reason": "rule_updated"})
    return MerchantRuleOut.model_validate(rule)


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: int, db: Session = Depends(get_db)) -> dict[str, str]:
    """Remove a merchant override rule."""
    rule = db.query(MerchantRule).filter(MerchantRule.id == rule_id).first()
    if rule is None:
        raise HTTPException(status_code=404, detail="Merchant rule not found.")
    db.delete(rule)
    db.commit()
    broker.publish("dashboard_update", {"reason": "rule_deleted"})
    return {"status": "deleted"}

