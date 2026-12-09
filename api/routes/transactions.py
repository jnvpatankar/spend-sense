"""Transaction ingestion, listing, correction, deletion, and CSV export routes."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse, StreamingResponse
from sqlalchemy.orm import Session

from anomaly.detector import evaluate_user_anomalies
from api.events import broker
from api.schemas import CategoryCorrectionRequest, IngestResponse, SMSIngestRequest, TransactionOut
from api.services import get_or_create_user, ingest_parsed_transactions
from categorizer.service import CategorizerService
from config import BASE_DIR, CATEGORIES, KEEP_RAW_TEXT
from db.database import get_db
from db.models import Budget, Transaction
from parsers.ocr import parse_upi_screenshot
from parsers.sms import parse_sms, split_sms_batch

router = APIRouter(tags=["transactions"])
_CATEGORIZER = CategorizerService()


@router.post("/transactions/sms", response_model=IngestResponse)
def ingest_sms(payload: SMSIngestRequest, db: Session = Depends(get_db)) -> IngestResponse:
    """Parse one or many pasted bank/UPI SMS messages and persist non-duplicate transactions."""
    keep_raw = payload.keep_raw_text or KEEP_RAW_TEXT
    raw_messages = split_sms_batch(payload.sms_text)
    parsed_items = []
    ignored = 0

    for msg in raw_messages:
        parsed = parse_sms(msg, keep_raw_text=keep_raw)
        if parsed is None:
            ignored += 1
        else:
            parsed_items.append(parsed)

    inserted, duplicates, new_anomalies, budget_alerts = ingest_parsed_transactions(
        db=db,
        user_id=payload.user_id,
        parsed_items=parsed_items,
        categorizer=_CATEGORIZER,
        keep_raw_text=keep_raw,
    )
    if inserted:
        broker.publish("dashboard_update", {"reason": "sms_ingest", "user_id": payload.user_id})

    return IngestResponse(
        inserted_count=len(inserted),
        duplicate_count=duplicates,
        ignored_count=ignored,
        transactions=[TransactionOut.model_validate(tx) for tx in inserted],
        anomalies_flagged=[TransactionOut.model_validate(tx) for tx in new_anomalies],
        budget_alerts=budget_alerts,
    )


@router.post("/transactions/screenshot", response_model=IngestResponse)
async def ingest_screenshot(
    file: UploadFile = File(...),
    user_id: int = Form(1),
    keep_raw_text: bool = Form(False),
    db: Session = Depends(get_db),
) -> IngestResponse:
    """Run OCR on an uploaded UPI screenshot (GPay, PhonePe, Paytm) in memory and persist."""
    image_bytes = await file.read()
    if not image_bytes:
        raise HTTPException(status_code=400, detail="Uploaded screenshot is empty.")

    keep_raw = keep_raw_text or KEEP_RAW_TEXT
    parsed = parse_upi_screenshot(image_bytes, keep_raw_text=keep_raw)
    if parsed is None:
        raise HTTPException(
            status_code=422,
            detail="Could not extract transaction amount/details from the screenshot.",
        )

    inserted, duplicates, new_anomalies, budget_alerts = ingest_parsed_transactions(
        db=db,
        user_id=user_id,
        parsed_items=[parsed],
        categorizer=_CATEGORIZER,
        keep_raw_text=keep_raw,
    )
    if inserted:
        broker.publish("dashboard_update", {"reason": "screenshot_ingest", "user_id": user_id})

    return IngestResponse(
        inserted_count=len(inserted),
        duplicate_count=duplicates,
        ignored_count=0,
        transactions=[TransactionOut.model_validate(tx) for tx in inserted],
        anomalies_flagged=[TransactionOut.model_validate(tx) for tx in new_anomalies],
        budget_alerts=budget_alerts,
    )


@router.get("/transactions", response_model=list[TransactionOut])
def list_transactions(
    user_id: int = 1,
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    category: Optional[str] = None,
    tx_type: Optional[str] = Query(default=None, alias="type"),
    source: Optional[str] = None,
    anomalies_only: bool = False,
    db: Session = Depends(get_db),
) -> list[TransactionOut]:
    """List persisted transactions with optional filters."""
    get_or_create_user(db, user_id)
    query = db.query(Transaction).filter(Transaction.user_id == user_id)

    if category:
        query = query.filter(Transaction.category == category)
    if tx_type:
        query = query.filter(Transaction.type == tx_type)
    if source:
        query = query.filter(Transaction.source == source)
    if anomalies_only:
        query = query.filter(Transaction.is_anomaly.is_(True))

    rows = query.order_by(Transaction.date.desc(), Transaction.id.desc()).all()
    if month:
        rows = [r for r in rows if r.date.strftime("%Y-%m") == month]
    return [TransactionOut.model_validate(r) for r in rows]


@router.patch("/transactions/{transaction_id}/category", response_model=TransactionOut)
def update_transaction_category(
    transaction_id: int,
    payload: CategoryCorrectionRequest,
    db: Session = Depends(get_db),
) -> TransactionOut:
    """Correct a transaction's category and optionally save a persistent user override rule."""
    if payload.category not in CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid category {payload.category!r}. Allowed: {CATEGORIES}",
        )

    tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
    if tx is None:
        raise HTTPException(status_code=404, detail="Transaction not found.")

    tx.category = payload.category
    db.commit()

    if payload.create_rule:
        _CATEGORIZER.save_user_rule(
            db=db,
            merchant=tx.merchant,
            category=payload.category,
            update_existing_transactions=payload.apply_to_merchant_history,
        )

    evaluate_user_anomalies(db, tx.user_id)
    db.refresh(tx)
    broker.publish("dashboard_update", {"reason": "category_updated", "user_id": tx.user_id})
    return TransactionOut.model_validate(tx)


@router.delete("/transactions/{transaction_id}")
def delete_transaction(transaction_id: int, db: Session = Depends(get_db)) -> dict[str, str]:
    """Delete a transaction by ID."""
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
    if tx is None:
        raise HTTPException(status_code=404, detail="Transaction not found.")
    user_id = tx.user_id
    db.delete(tx)
    db.commit()
    evaluate_user_anomalies(db, user_id)
    broker.publish("dashboard_update", {"reason": "transaction_deleted", "user_id": user_id})
    return {"status": "deleted"}


@router.get("/export/csv")
def export_transactions_csv(
    user_id: int = 1,
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Export transactions as a downloadable CSV file."""
    rows = (
        db.query(Transaction)
        .filter(Transaction.user_id == user_id)
        .order_by(Transaction.date.desc(), Transaction.id.desc())
        .all()
    )
    if month:
        rows = [r for r in rows if r.date.strftime("%Y-%m") == month]

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "id",
            "date",
            "type",
            "amount",
            "merchant",
            "category",
            "source",
            "account_last4",
            "txn_ref",
            "is_anomaly",
            "anomaly_reason",
        ]
    )
    for tx in rows:
        writer.writerow(
            [
                tx.id,
                tx.date.isoformat(),
                tx.type,
                f"{tx.amount:.2f}",
                tx.merchant,
                tx.category,
                tx.source,
                tx.account_last4 or "",
                tx.txn_ref or "",
                tx.is_anomaly,
                tx.anomaly_reason or "",
            ]
        )

    buffer.seek(0)
    filename = f"spendsense_{month}.csv" if month else "spendsense_transactions.csv"
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post("/demo/seed", response_model=IngestResponse)
def seed_demo_data(user_id: int = 1, db: Session = Depends(get_db)) -> IngestResponse:
    """Populate the database using the 60 sample SMS messages and starter budgets."""
    sample_path = Path(BASE_DIR) / "data" / "sample_sms.json"
    samples = json.loads(sample_path.read_text(encoding="utf-8"))
    parsed_items = []
    for entry in samples:
        parsed = parse_sms(entry["sms"], keep_raw_text=False)
        if parsed is not None:
            parsed_items.append(parsed)

    # Seed realistic starter budgets if the user has none configured yet
    get_or_create_user(db, user_id)
    existing_budgets = db.query(Budget).filter(Budget.user_id == user_id).count()
    if existing_budgets == 0:
        starter_limits = {
            "Food": 10000.0,
            "Transport": 4000.0,
            "Shopping": 12000.0,
            "Bills": 12000.0,
            "Rent": 35000.0,
            "Entertainment": 4000.0,
        }
        for cat, limit in starter_limits.items():
            db.add(Budget(user_id=user_id, category=cat, monthly_limit=limit))
        db.commit()

    inserted, duplicates, new_anomalies, budget_alerts = ingest_parsed_transactions(
        db=db,
        user_id=user_id,
        parsed_items=parsed_items,
        categorizer=_CATEGORIZER,
        keep_raw_text=False,
    )
    broker.publish("dashboard_update", {"reason": "demo_seed", "user_id": user_id})
    return IngestResponse(
        inserted_count=len(inserted),
        duplicate_count=duplicates,
        ignored_count=0,
        transactions=[TransactionOut.model_validate(tx) for tx in inserted],
        anomalies_flagged=[TransactionOut.model_validate(tx) for tx in new_anomalies],
        budget_alerts=budget_alerts,
    )


@router.get("/sample-sms", response_class=PlainTextResponse)
def get_sample_sms_batch() -> PlainTextResponse:
    """Return sample bank/UPI SMS batch text for one-click UI testing."""
    sample_path = Path(BASE_DIR) / "data" / "sample_sms.txt"
    return PlainTextResponse(sample_path.read_text(encoding="utf-8"))

