"""Three-layer categorization orchestrator (User Rules > Dictionary > TF-IDF ML)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from config import CATEGORIES, DEFAULT_CATEGORY
from categorizer.dictionary import lookup_merchant_dictionary, normalize_merchant_name
from categorizer.ml_model import DEFAULT_MODEL_PATH, MerchantClassifier
from db.models import MerchantRule, Transaction


@dataclass
class CategorizationResult:
    """Categorization output with provenance of which layer decided the category."""

    category: str
    layer: str  # "user_rule", "system_rule", "dictionary", "ml", "fallback"
    confidence: float


class CategorizerService:
    """Assigns transactions to one of the 8 SpendSense categories in 3 layers."""

    def __init__(self, classifier: Optional[MerchantClassifier] = None) -> None:
        self.classifier = classifier or MerchantClassifier.load_or_train(DEFAULT_MODEL_PATH)

    def categorize(
        self,
        merchant: str,
        db: Optional[Session] = None,
    ) -> CategorizationResult:
        """Categorize a merchant using:
        1. User corrections in `merchant_rules` (set_by='user') — overrides everything
        2. Curated merchant dictionary (and optional DB system rules)
        3. TF-IDF + Logistic Regression classifier
        """
        norm = normalize_merchant_name(merchant)
        if not norm:
            return CategorizationResult(category=DEFAULT_CATEGORY, layer="fallback", confidence=1.0)

        # Layer (c) Override check: user corrections in merchant_rules always win.
        if db is not None:
            user_rule = (
                db.query(MerchantRule)
                .filter(MerchantRule.merchant == norm, MerchantRule.set_by == "user")
                .first()
            )
            if user_rule is not None:
                return CategorizationResult(
                    category=user_rule.category,
                    layer="user_rule",
                    confidence=1.0,
                )

            system_rule = (
                db.query(MerchantRule)
                .filter(MerchantRule.merchant == norm, MerchantRule.set_by == "system")
                .first()
            )
            if system_rule is not None:
                return CategorizationResult(
                    category=system_rule.category,
                    layer="system_rule",
                    confidence=1.0,
                )

        # Layer (a): Curated merchant dictionary
        dict_category = lookup_merchant_dictionary(norm)
        if dict_category is not None:
            return CategorizationResult(
                category=dict_category,
                layer="dictionary",
                confidence=1.0,
            )

        # Layer (b): TF-IDF + Logistic Regression ML model
        ml_category, confidence = self.classifier.predict(norm)
        layer = "ml" if ml_category != DEFAULT_CATEGORY or confidence >= self.classifier.min_confidence else "fallback"
        return CategorizationResult(
            category=ml_category,
            layer=layer,
            confidence=round(confidence, 4),
        )

    def save_user_rule(
        self,
        db: Session,
        merchant: str,
        category: str,
        update_existing_transactions: bool = True,
    ) -> MerchantRule:
        """Persist a user category override in `merchant_rules` and optionally backfill transactions."""
        if category not in CATEGORIES:
            raise ValueError(f"Unsupported category {category!r}. Must be one of {CATEGORIES}.")

        norm = normalize_merchant_name(merchant)
        if not norm:
            raise ValueError("Merchant name cannot be empty.")

        rule = db.query(MerchantRule).filter(MerchantRule.merchant == norm).first()
        if rule is None:
            rule = MerchantRule(merchant=norm, category=category, set_by="user")
            db.add(rule)
        else:
            rule.category = category
            rule.set_by = "user"

        if update_existing_transactions:
            candidates = db.query(Transaction).all()
            for tx in candidates:
                if normalize_merchant_name(tx.merchant) == norm:
                    tx.category = category

        db.commit()
        db.refresh(rule)
        return rule

    def retrain_with_db_rules(self, db: Session, persist: bool = False) -> MerchantClassifier:
        """Retrain the ML classifier augmenting seed samples with persisted merchant_rules."""
        rules = db.query(MerchantRule).all()
        extra = [(r.merchant, r.category) for r in rules if r.category in CATEGORIES]
        self.classifier.fit(extra_samples=extra)
        if persist:
            self.classifier.save(DEFAULT_MODEL_PATH)
        return self.classifier

