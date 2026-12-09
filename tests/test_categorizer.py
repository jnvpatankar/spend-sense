"""Tests for the 3-layer categorizer (User Rules > Dictionary > TF-IDF ML)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from categorizer import CategorizerService, MerchantClassifier, lookup_merchant_dictionary
from config import CATEGORIES
from db.database import create_db_engine, init_db
from db.models import MerchantRule, Transaction, User
from parsers.sms import parse_sms

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "sample_sms.json"


@pytest.fixture()
def db_session(tmp_path: Path):
    db_file = tmp_path / "test_cat.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    init_db(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_layer1_merchant_dictionary() -> None:
    assert lookup_merchant_dictionary("Swiggy") == "Food"
    assert lookup_merchant_dictionary("Uber") == "Transport"
    assert lookup_merchant_dictionary("AMAZON.IN") == "Shopping"
    assert lookup_merchant_dictionary("Bescom Electricity Bill") == "Bills"
    assert lookup_merchant_dictionary("NOBROKER RENT") == "Rent"
    assert lookup_merchant_dictionary("BookMyShow") == "Entertainment"
    assert lookup_merchant_dictionary("ATM Withdrawal") == "Transfers"


def test_layer2_ml_model_cv_and_generalization() -> None:
    clf = MerchantClassifier().fit()
    cv_acc = clf.evaluate_cv(n_splits=5)
    print(f"\nTF-IDF + LogisticRegression 5-fold CV accuracy: {cv_acc:.1%}")
    assert cv_acc >= 0.80

    # Unseen merchant strings not explicitly in dictionary
    unseen_cases = [
        ("Saravana Bhavan Tiffin", "Food"),
        ("Kaveri Express Travels", "Transport"),
        ("Croma Digital Store", "Shopping"),
        ("Mahanagar Power Billpay", "Bills"),
        ("Sharma PG Monthly Rent", "Rent"),
        ("Cinepolis IMAX Movie", "Entertainment"),
        ("Priya Nair", "Transfers"),
    ]
    for merchant, expected in unseen_cases:
        pred, conf = clf.predict(merchant)
        assert pred == expected, f"Expected {merchant!r} -> {expected}, got {pred} (conf={conf:.2f})"


def test_layer3_user_rule_overrides_dictionary_and_ml(db_session) -> None:
    service = CategorizerService(classifier=MerchantClassifier().fit())

    # Before override: Swiggy comes from dictionary -> Food
    res_before = service.categorize("Swiggy", db=db_session)
    assert res_before.category == "Food"
    assert res_before.layer == "dictionary"

    user = User(name="Tester")
    db_session.add(user)
    db_session.flush()
    db_session.add(
        Transaction(
            user_id=user.id,
            amount=450.0,
            type="debit",
            merchant="Swiggy",
            category=res_before.category,
            date=dt.date(2024, 11, 14),
            source="sms",
        )
    )
    db_session.commit()

    # User corrects Swiggy -> Shopping; must override dictionary and backfill transaction
    rule = service.save_user_rule(db_session, "Swiggy", "Shopping", update_existing_transactions=True)
    assert rule.set_by == "user"

    res_after = service.categorize("Swiggy", db=db_session)
    assert res_after.category == "Shopping"
    assert res_after.layer == "user_rule"
    assert res_after.confidence == 1.0

    updated_tx = db_session.query(Transaction).one()
    assert updated_tx.category == "Shopping"

    # System rule must NOT override if user rule exists, and user rule overrides system rule
    db_session.query(MerchantRule).filter(MerchantRule.merchant == "swiggy").delete()
    db_session.add(MerchantRule(merchant="swiggy", category="Bills", set_by="system"))
    db_session.commit()
    assert service.categorize("Swiggy", db=db_session).layer == "system_rule"

    service.save_user_rule(db_session, "Swiggy", "Entertainment")
    res_user = service.categorize("Swiggy", db=db_session)
    assert res_user.category == "Entertainment"
    assert res_user.layer == "user_rule"


def test_end_to_end_sms_and_categorizer_pipeline() -> None:
    samples = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    service = CategorizerService(classifier=MerchantClassifier().fit())

    layer_counts: dict[str, int] = {}
    category_counts: dict[str, int] = {}
    for item in samples:
        parsed = parse_sms(item["sms"])
        assert parsed is not None
        res = service.categorize(parsed.merchant)
        assert res.category in CATEGORIES
        layer_counts[res.layer] = layer_counts.get(res.layer, 0) + 1
        category_counts[res.category] = category_counts.get(res.category, 0) + 1

    print(f"\nCategorized {len(samples)} SMS messages -> layers={layer_counts}, categories={category_counts}")
    assert sum(category_counts.values()) == len(samples)
    assert category_counts.get("Other", 0) <= 5

