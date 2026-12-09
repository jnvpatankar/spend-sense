"""Integration tests for FastAPI routes, duplicate detection, anomalies, budgets, and CSV export."""

from __future__ import annotations

import datetime as dt
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import sessionmaker

from api.main import app
from db.database import create_db_engine, get_db, init_db
from parsers.ocr import OCRToken


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_api.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    init_db(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def _override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()
    engine.dispose()


def _dummy_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def test_sms_ingest_dedup_screenshot_and_csv(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Ingest bulk SMS (2 valid + 1 OTP)
    res = client.post(
        "/transactions/sms",
        json={
            "sms_text": (
                "Sent Rs.450.00 From HDFC Bank A/C *1234 To Swiggy On 14-11-24 Ref 431987654321.\n"
                "Your OTP is 123456 for Rs 500 transaction.\n"
                "INR 1,200.00 spent on HDFC Bank Card x9012 at AMAZON.IN on 15-11-24."
            )
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["inserted_count"] == 2
    assert body["duplicate_count"] == 0
    assert body["ignored_count"] == 1

    # 2. Mock OCR output matching the Swiggy SMS by txn_ref -> must be flagged as duplicate
    import api.routes.transactions as tx_routes

    monkeypatch.setattr(
        tx_routes,
        "parse_upi_screenshot",
        lambda *_args, **_kwargs: tx_routes.parse_sms(
            "Sent Rs.450.00 From HDFC Bank A/C *1234 To Swiggy On 14-11-24 Ref 431987654321."
        ),
    )
    res_dup = client.post(
        "/transactions/screenshot",
        files={"file": ("gpay.png", _dummy_png_bytes(), "image/png")},
        data={"user_id": "1"},
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["inserted_count"] == 0
    assert res_dup.json()["duplicate_count"] == 1

    # 3. Also verify duplicate detection by amount + date + merchant (when txn_ref is None)
    from parsers.models import ParsedTransaction

    monkeypatch.setattr(
        tx_routes,
        "parse_upi_screenshot",
        lambda *_args, **_kwargs: ParsedTransaction(
            amount=1200.0,
            type="debit",
            merchant="AMAZON.IN",
            date=dt.date(2024, 11, 15),
            source="screenshot",
            txn_ref=None,
        ),
    )
    res_dup2 = client.post(
        "/transactions/screenshot",
        files={"file": ("amazon.png", _dummy_png_bytes(), "image/png")},
        data={"user_id": "1"},
    )
    assert res_dup2.status_code == 200
    assert res_dup2.json()["duplicate_count"] == 1

    # 4. CSV export
    csv_resp = client.get("/export/csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    lines = csv_resp.text.strip().splitlines()
    assert len(lines) == 3  # header + 2 txns


def test_anomaly_detection_budgets_and_category_override(client: TestClient) -> None:
    # Set Shopping budget to 5000 so 4500 triggers 90% warning (>= 80%)
    b_res = client.put("/budgets", json={"user_id": 1, "category": "Shopping", "monthly_limit": 5000.0})
    assert b_res.status_code == 200

    # Seed normal shopping transactions + 1 large 4x outlier
    sms_batch = "\n".join(
        [
            "INR 1,000.00 spent on HDFC Bank Card x9012 at AMAZON.IN on 01-11-24.",
            "INR 1,050.00 spent on HDFC Bank Card x9012 at FLIPKART on 03-11-24.",
            "INR 950.00 spent on HDFC Bank Card x9012 at MYNTRA on 06-11-24.",
            "INR 1,000.00 spent on HDFC Bank Card x9012 at AJIO on 09-11-24.",
            "INR 4,000.00 spent on HDFC Bank Card x9012 at CROMA ELECTRONICS on 12-11-24.",
        ]
    )
    ingest = client.post("/transactions/sms", json={"sms_text": sms_batch}).json()
    assert ingest["inserted_count"] == 5
    assert len(ingest["anomalies_flagged"]) == 1
    anomaly = ingest["anomalies_flagged"][0]
    assert anomaly["merchant"] == "CROMA ELECTRONICS"
    assert "4x your usual shopping transaction" in anomaly["anomaly_reason"]

    # Budget alert must be triggered (total shopping = 8000 >= 5000 -> exceeded)
    assert len(ingest["budget_alerts"]) == 1
    assert ingest["budget_alerts"][0]["status"] == "exceeded"

    # Dashboard check
    dash = client.get("/dashboard", params={"month": "2024-11"}).json()
    assert dash["total_debit"] == 8000.0
    assert len(dash["anomalies"]) == 1

    # Override CROMA ELECTRONICS -> Bills and confirm rule creation
    patch_res = client.patch(
        f"/transactions/{anomaly['id']}/category",
        json={"category": "Bills", "create_rule": True, "apply_to_merchant_history": True},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["category"] == "Bills"

    rules = client.get("/rules").json()
    assert any(r["merchant"] == "croma electronics" and r["category"] == "Bills" and r["set_by"] == "user" for r in rules)


def test_demo_seed_endpoint(client: TestClient) -> None:
    res = client.post("/demo/seed")
    assert res.status_code == 200
    assert res.json()["inserted_count"] == 60
    dash = client.get("/dashboard").json()
    assert dash["transaction_count"] == 60
    assert len(dash["budgets"]) == 6


def test_realtime_html_css_js_frontend_served(client: TestClient) -> None:
    index_res = client.get("/")
    assert index_res.status_code == 200
    assert "SpendSense" in index_res.text
    assert "/static/app.js" in index_res.text

    css_res = client.get("/static/styles.css")
    assert css_res.status_code == 200
    assert "--primary" in css_res.text

    js_res = client.get("/static/app.js")
    assert js_res.status_code == 200
    assert "EventSource" in js_res.text

    sample_res = client.get("/sample-sms")
    assert sample_res.status_code == 200
    assert "HDFC Bank" in sample_res.text


