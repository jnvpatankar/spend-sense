"""Unit tests for UPI screenshot preprocessing and OCR spatial keyword extraction."""

from __future__ import annotations

import datetime as dt
import io

from PIL import Image, ImageDraw

from parsers.ocr import OCRToken, extract_upi_fields_from_tokens, parse_upi_screenshot, preprocess_image


def _tok(text: str, x: float, y: float, w: float = 120.0, h: float = 30.0) -> OCRToken:
    return OCRToken(
        text=text,
        cx=x + w / 2.0,
        cy=y + h / 2.0,
        x_min=x,
        x_max=x + w,
        y_min=y,
        y_max=y + h,
        confidence=0.98,
    )


def _make_sample_png() -> bytes:
    img = Image.new("RGB", (600, 900), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((120, 140), "Paid to Swiggy", fill=(0, 0, 0))
    draw.text((220, 220), "Rs. 450.00", fill=(0, 0, 0))
    draw.text((120, 420), "UPI transaction ID: 431987654321", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_preprocess_image_grayscale_and_resize() -> None:
    raw_bytes = _make_sample_png()
    arr = preprocess_image(raw_bytes, target_width=1200)
    assert arr.ndim == 2  # Grayscale 2D array
    assert arr.shape[1] == 1200
    assert arr.shape[0] == 1800


def test_gpay_style_split_currency_and_stacked_labels() -> None:
    tokens = [
        _tok("Paid to", 180, 120),
        _tok("Blue Tokai Coffee", 160, 165),
        _tok("₹", 200, 260, w=30, h=60),
        _tok("285.00", 240, 260, w=160, h=60),
        _tok("Completed", 210, 340),
        _tok("17 Nov 2024, 7:45 PM", 150, 390),
        _tok("UPI transaction ID", 120, 520),
        _tok("432211223344", 120, 560),
    ]
    parsed = extract_upi_fields_from_tokens(tokens, keep_raw_text=False)
    assert parsed is not None
    assert parsed.amount == 285.0
    assert parsed.merchant == "Blue Tokai Coffee"
    assert parsed.type == "debit"
    assert parsed.date == dt.date(2024, 11, 17)
    assert parsed.txn_ref == "432211223344"
    assert parsed.source == "screenshot"
    assert parsed.raw_text is None


def test_phonepe_credit_receipt_and_vpa_cleanup() -> None:
    tokens = [
        _tok("Transaction Successful", 120, 80),
        _tok("Received from", 120, 160),
        _tok("priya.nair@okaxis", 120, 205),
        _tok("₹3,200", 520, 200, w=140, h=50),
        _tok("16 Nov 2024", 120, 310),
        _tok("Transaction ID: T2411164321667788", 120, 400),
        _tok("Debited from XX4567", 120, 480),
    ]
    parsed = parse_upi_screenshot(
        _make_sample_png(),
        keep_raw_text=True,
        ocr_runner=lambda _arr: tokens,
    )
    assert parsed is not None
    assert parsed.amount == 3200.0
    assert parsed.merchant == "Priya Nair"
    assert parsed.type == "credit"
    assert parsed.date == dt.date(2024, 11, 16)
    assert parsed.txn_ref == "T2411164321667788"
    assert parsed.account_last4 == "4567"
    assert parsed.raw_text is not None

