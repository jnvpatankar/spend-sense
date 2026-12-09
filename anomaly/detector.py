"""Spending anomaly detection using per-category z-score and Isolation Forest."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np
from sklearn.ensemble import IsolationForest
from sqlalchemy.orm import Session

from db.models import Transaction


@dataclass
class AnomalyEvaluation:
    """Result of anomaly evaluation for a single transaction."""

    is_anomaly: bool
    reason: Optional[str] = None


def _format_ratio(ratio: float) -> str:
    rounded = round(ratio, 1)
    if abs(rounded - round(rounded)) < 0.05:
        return f"{int(round(rounded))}x"
    return f"{rounded:.1f}x"


def _evaluate_category_zscore(
    amount: float,
    category: str,
    peer_amounts: Sequence[float],
    z_threshold: float = 2.0,
    min_ratio: float = 2.0,
) -> AnomalyEvaluation:
    """Flag spends that exceed both z-score and median-multiple thresholds in their category."""
    if len(peer_amounts) < 3:
        return AnomalyEvaluation(is_anomaly=False)

    arr = np.asarray(peer_amounts, dtype=float)
    mean = float(np.mean(arr))
    std = float(np.std(arr))
    median = float(np.median(arr))
    baseline = median if median > 0 else mean
    if baseline <= 0:
        return AnomalyEvaluation(is_anomaly=False)

    ratio = amount / baseline
    # Guard against zero variance (e.g. repeated Rs.100 transactions followed by Rs.500)
    z_score = (amount - mean) / std if std > 1e-6 else (float("inf") if amount > mean else 0.0)

    if z_score >= z_threshold and ratio >= min_ratio:
        return AnomalyEvaluation(
            is_anomaly=True,
            reason=f"This spend is {_format_ratio(ratio)} your usual {category.lower()} transaction",
        )
    return AnomalyEvaluation(is_anomaly=False)


def evaluate_user_anomalies(
    db: Session,
    user_id: int,
    contamination: float = 0.1,
) -> list[Transaction]:
    """Re-evaluate anomaly flags for all debit transactions belonging to a user.

    Combines:
    1. Per-category z-score + median multiple (readable messages like
       'This spend is 4x your usual shopping transaction')
    2. Isolation Forest over (log1p(amount), category_code) when >= 8 debits exist.
    """
    debits = (
        db.query(Transaction)
        .filter(Transaction.user_id == user_id, Transaction.type == "debit")
        .order_by(Transaction.date.asc(), Transaction.id.asc())
        .all()
    )
    # Credits are never flagged as overspend anomalies
    credits = (
        db.query(Transaction)
        .filter(Transaction.user_id == user_id, Transaction.type == "credit")
        .all()
    )
    for c in credits:
        c.is_anomaly = False
        c.anomaly_reason = None

    if not debits:
        db.commit()
        return []

    by_category: dict[str, list[float]] = defaultdict(list)
    for tx in debits:
        by_category[tx.category].append(float(tx.amount))

    # Optional Isolation Forest global outlier signal when enough debit history exists
    iforest_flags: dict[int, bool] = {}
    if len(debits) >= 8:
        cat_to_idx = {cat: idx for idx, cat in enumerate(sorted(by_category.keys()))}
        features = np.array(
            [[np.log1p(tx.amount), float(cat_to_idx[tx.category])] for tx in debits],
            dtype=float,
        )
        iso = IsolationForest(contamination=contamination, random_state=42)
        preds = iso.fit_predict(features)
        for tx, pred in zip(debits, preds):
            if pred == -1:
                iforest_flags[tx.id] = True

    overall_median = float(np.median([tx.amount for tx in debits]))
    flagged: list[Transaction] = []

    for tx in debits:
        peers = [amt for idx_tx, amt in enumerate(by_category[tx.category])]
        # Exclude one instance of current amount if >= 4 peers so single outlier doesn't mask itself
        if len(peers) >= 4:
            peers_excluding = list(peers)
            peers_excluding.remove(float(tx.amount))
        else:
            peers_excluding = peers

        z_eval = _evaluate_category_zscore(float(tx.amount), tx.category, peers_excluding)
        if z_eval.is_anomaly:
            tx.is_anomaly = True
            tx.anomaly_reason = z_eval.reason
            flagged.append(tx)
        elif iforest_flags.get(tx.id, False) and overall_median > 0 and tx.amount >= overall_median * 2.5:
            ratio = tx.amount / overall_median
            tx.is_anomaly = True
            tx.anomaly_reason = (
                f"Unusual spend detected ({_format_ratio(ratio)} your typical transaction)"
            )
            flagged.append(tx)
        else:
            tx.is_anomaly = False
            tx.anomaly_reason = None

    db.commit()
    return flagged

