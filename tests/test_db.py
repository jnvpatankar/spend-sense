"""Database schema, CRUD, and privacy enforcement tests for SpendSense."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from db.database import create_db_engine, init_db
from db.models import Budget, MerchantRule, Transaction, User, redact_sensitive_text, sanitize_last4


@pytest.fixture()
def db_session(tmp_path: Path):
    """Create a fresh isolated SQLite database session per test."""
    db_file = tmp_path / "test_spendsense.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    init_db(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    try:
        yield session, engine
    finally:
        session.close()
        engine.dispose()


def test_tables_created(db_session) -> None:
    _session, engine = db_session
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert {"users", "transactions", "merchant_rules", "budgets"}.issubset(tables)


def test_crud_and_constraints(db_session) -> None:
    session, _engine = db_session

    user = User(name="Aarav", email="aarav@example.com")
    session.add(user)
    session.flush()

    tx = Transaction(
        user_id=user.id,
        amount=450.0,
        type="debit",
        merchant="Swiggy",
        category="Food",
        date=dt.date(2024, 11, 14),
        source="sms",
        txn_ref="431987654321",
        account_last4="1234",
        raw_text=None,
    )
    rule = MerchantRule(merchant="  Swiggy  ", category="Food", set_by="user")
    budget = Budget(user_id=user.id, category="Food", monthly_limit=8000.0)
    session.add_all([tx, rule, budget])
    session.commit()

    saved_tx = session.query(Transaction).one()
    assert saved_tx.merchant == "Swiggy"
    assert saved_tx.account_last4 == "1234"
    assert saved_tx.raw_text is None

    saved_rule = session.query(MerchantRule).one()
    assert saved_rule.merchant == "swiggy"
    assert saved_rule.set_by == "user"

    # Duplicate budget for same user + category should fail unique constraint
    session.add(Budget(user_id=user.id, category="Food", monthly_limit=9000.0))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_privacy_account_redaction(db_session) -> None:
    session, _engine = db_session

    assert sanitize_last4("123456789012") == "9012"
    assert sanitize_last4("XX4321") == "4321"
    assert sanitize_last4(None) is None

    masked = redact_sensitive_text(
        "Debited Rs.500 from A/c no. 123456789012 to Swiggy. Ref 431987654321."
    )
    assert masked is not None
    assert "123456789012" not in masked
    assert "9012" in masked

    user = User(name="Priya")
    session.add(user)
    session.flush()

    tx = Transaction(
        user_id=user.id,
        amount=500.0,
        type="debit",
        merchant="Swiggy",
        category="Food",
        date=dt.date(2024, 11, 14),
        source="sms",
        account_last4="9876543210",
        raw_text="Rs.500 debited from A/c 9876543210 at Swiggy",
    )
    session.add(tx)
    session.commit()

    assert tx.account_last4 == "3210"
    assert tx.raw_text is not None
    assert "9876543210" not in tx.raw_text
    assert "3210" in tx.raw_text

