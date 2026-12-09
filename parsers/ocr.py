"""Image preprocessing and OCR parser for GPay, PhonePe, and Paytm UPI screenshots."""

from __future__ import annotations

import datetime as dt
import io
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence

import numpy as np
from PIL import Image, ImageOps

from db.models import redact_sensitive_text
from parsers.models import ParsedTransaction

_DATE_FORMATS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (
        re.compile(r"\b(\d{1,2}[ \t]+[A-Za-z]{3,9},?[ \t]+\d{2,4})\b"),
        ("%d %b %Y", "%d %b, %Y", "%d %B %Y", "%d %B, %Y", "%d %b %y", "%d %b, %y"),
    ),
    (
        re.compile(r"\b([A-Za-z]{3,9}[ \t]+\d{1,2},?[ \t]+\d{4})\b"),
        ("%b %d, %Y", "%b %d %Y", "%B %d, %Y", "%B %d %Y"),
    ),
    (
        re.compile(r"\b(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\b"),
        ("%d-%m-%Y", "%d/%m/%Y", "%d-%m-%y", "%d/%m/%y"),
    ),
)

_CURRENCY_INLINE_RE = re.compile(r"(?i)(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d{1,2})?)")
_PURE_AMOUNT_RE = re.compile(r"^[\s₹$RsINR.?*]*([\d,]+(?:\.\d{1,2})?)$", re.IGNORECASE)
_PAYEE_LABEL_RE = re.compile(
    r"(?i)^(?:paid\s*to|paying|sent\s*to|received\s*from|money\s*received\s*from|to|from)\s*[:\-]?\s*(.*)$"
)
_TXN_ID_LABEL_RE = re.compile(
    r"(?i)\b(?:upi\s*transaction\s*id|transaction\s*id|upi\s*ref(?:\s*no\.?)?|utr|txn\s*id|order\s*id)\b\s*[:\-]?\s*([A-Za-z0-9]{8,30})?"
)
_TXN_ID_VALUE_RE = re.compile(r"^\s*([A-Z0-9]{10,30}|\d{10,16})\s*$")
_NOISE_PAYEE_RE = re.compile(
    r"(?i)^(?:completed|successful|payment\s*successful|paid|verified|banking\s*name|pay\s*again|share|view\s*details|split|₹.*|\d[\d,.]*)$"
)
_VPA_RE = re.compile(r"^([A-Za-z0-9._-]+)@[A-Za-z0-9._-]+$")
_ACCOUNT_LAST4_RE = re.compile(r"(?i)(?:[xX*]{2,}|\bending\s*|a/c\s*[xX*]*)(\d{4})\b")


@dataclass
class OCRToken:
    """Single recognized text span with bounding-box center coordinates."""

    text: str
    cx: float
    cy: float
    x_min: float
    x_max: float
    y_min: float
    y_max: float
    confidence: float = 1.0


_EASYOCR_READER: Any = None


def _get_easyocr_reader() -> Any:
    """Lazy-load a singleton EasyOCR reader (CPU mode for broad compatibility)."""
    global _EASYOCR_READER
    if _EASYOCR_READER is None:
        import easyocr  # Imported lazily so SMS/DB workflows never pay OCR import cost.

        _EASYOCR_READER = easyocr.Reader(["en"], gpu=False, verbose=False)
    return _EASYOCR_READER


def preprocess_image(image_bytes: bytes, target_width: int = 1200) -> np.ndarray:
    """Convert raw screenshot bytes to a contrast-normalized, resized grayscale array."""
    with Image.open(io.BytesIO(image_bytes)) as img:
        img = ImageOps.exif_transpose(img)
        gray = img.convert("L")
        width, height = gray.size
        if width > 0 and width != target_width:
            # Upscale small phone screenshots and downscale oversized ones for stable OCR.
            scale = target_width / float(width)
            new_height = max(1, int(round(height * scale)))
            gray = gray.resize((target_width, new_height), Image.Resampling.LANCZOS)
        enhanced = ImageOps.autocontrast(gray, cutoff=1)
        return np.asarray(enhanced, dtype=np.uint8)


def run_ocr(image_array: np.ndarray) -> list[OCRToken]:
    """Run EasyOCR on a preprocessed image array and return positioned OCRToken objects."""
    reader = _get_easyocr_reader()
    raw_results = reader.readtext(image_array, detail=1, paragraph=False)
    tokens: list[OCRToken] = []
    for bbox, text, conf in raw_results:
        clean_text = str(text).strip()
        if not clean_text:
            continue
        xs = [float(pt[0]) for pt in bbox]
        ys = [float(pt[1]) for pt in bbox]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        tokens.append(
            OCRToken(
                text=clean_text,
                cx=(x_min + x_max) / 2.0,
                cy=(y_min + y_max) / 2.0,
                x_min=x_min,
                x_max=x_max,
                y_min=y_min,
                y_max=y_max,
                confidence=float(conf),
            )
        )
    return tokens


def _group_tokens_into_lines(tokens: Sequence[OCRToken]) -> list[list[OCRToken]]:
    """Cluster OCR tokens into horizontal lines sorted top-to-bottom, left-to-right."""
    if not tokens:
        return []
    heights = [max(10.0, t.y_max - t.y_min) for t in tokens]
    median_h = float(np.median(heights))
    y_tol = max(12.0, median_h * 0.6)

    sorted_tokens = sorted(tokens, key=lambda t: (t.cy, t.x_min))
    lines: list[list[OCRToken]] = []
    for tok in sorted_tokens:
        if not lines:
            lines.append([tok])
            continue
        last_line_y = float(np.mean([t.cy for t in lines[-1]]))
        if abs(tok.cy - last_line_y) <= y_tol:
            lines[-1].append(tok)
        else:
            lines.append([tok])

    for line in lines:
        line.sort(key=lambda t: t.x_min)
    return lines


def _clean_payee(raw: str) -> str:
    # Strip any currency amount sharing the same horizontal row (common in PhonePe receipts)
    without_amt = _CURRENCY_INLINE_RE.sub("", raw)
    candidate = without_amt.strip().strip(":-•|")
    vpa_match = _VPA_RE.match(candidate)
    if vpa_match:
        local = vpa_match.group(1)
        if not local.isdigit():
            return re.sub(r"[._-]+", " ", local).strip().title()
    return " ".join(candidate.split())


def _extract_amount_from_lines(lines: Sequence[Sequence[OCRToken]]) -> Optional[float]:
    # Pass 1: Explicit currency symbol or prefix on a line (e.g. "₹450", "₹" + "450.00", "Rs. 1,200")
    for line in lines:
        joined = " ".join(t.text for t in line)
        match = _CURRENCY_INLINE_RE.search(joined)
        if match:
            try:
                val = float(match.group(1).replace(",", ""))
                if 0 < val < 10_000_000:
                    return round(val, 2)
            except ValueError:
                pass

        # Handle EasyOCR splitting "₹" and numeric token, or misreading "₹" as single symbol before number
        for idx, tok in enumerate(line[:-1]):
            if tok.text.strip() in {"₹", "Rs", "Rs.", "INR", "F", "?"}:
                nxt = line[idx + 1].text.replace(",", "").strip()
                if re.fullmatch(r"\d+(?:\.\d{1,2})?", nxt):
                    val = float(nxt)
                    if 0 < val < 10_000_000:
                        return round(val, 2)

    # Pass 2: Largest font-height standalone numeric token (typical hero amount in UPI receipts)
    numeric_candidates: list[tuple[float, float]] = []
    for line in lines:
        for tok in line:
            m = _PURE_AMOUNT_RE.match(tok.text)
            if m:
                raw_num = m.group(1).replace(",", "")
                try:
                    val = float(raw_num)
                except ValueError:
                    continue
                # Avoid matching 10-12 digit phone/UTR numbers as currency amounts
                if 0 < val < 500_000 and len(raw_num.split(".")[0]) <= 6:
                    height = max(1.0, tok.y_max - tok.y_min)
                    numeric_candidates.append((height, val))

    if numeric_candidates:
        numeric_candidates.sort(key=lambda pair: pair[0], reverse=True)
        return round(numeric_candidates[0][1], 2)

    return None


def _extract_payee_from_lines(lines: Sequence[Sequence[OCRToken]]) -> str:
    line_texts = [" ".join(t.text for t in line).strip() for line in lines]

    for idx, text in enumerate(line_texts):
        match = _PAYEE_LABEL_RE.match(text)
        if match:
            inline = _clean_payee(match.group(1))
            if inline and not _NOISE_PAYEE_RE.match(inline):
                return inline
            # Check the next 1-2 lines below "Paid to" / "Received from"
            for offset in (1, 2):
                if idx + offset < len(line_texts):
                    nxt = _clean_payee(line_texts[idx + offset])
                    if nxt and not _NOISE_PAYEE_RE.match(nxt) and not _TXN_ID_LABEL_RE.search(nxt):
                        return nxt

    # Fallback: look for "Banking name: <Merchant>"
    for text in line_texts:
        m = re.search(r"(?i)banking\s*name\s*[:\-]?\s*(.+)", text)
        if m:
            cleaned = _clean_payee(m.group(1))
            if cleaned:
                return cleaned

    return "Unknown Payee"


def _extract_txn_id_from_lines(lines: Sequence[Sequence[OCRToken]]) -> Optional[str]:
    line_texts = [" ".join(t.text for t in line).strip() for line in lines]

    for idx, text in enumerate(line_texts):
        match = _TXN_ID_LABEL_RE.search(text)
        if match:
            if match.group(1):
                return match.group(1).strip()
            # Check immediately below or same-line trailing tokens
            for offset in (1, 2):
                if idx + offset < len(line_texts):
                    val_match = _TXN_ID_VALUE_RE.match(line_texts[idx + offset].replace(" ", ""))
                    if val_match:
                        return val_match.group(1)

    # Fallback: 12-digit UPI reference / UTR anywhere in receipt
    for text in line_texts:
        m = re.search(r"\b(\d{12})\b", text)
        if m:
            return m.group(1)

    return None


def _extract_date_from_text(full_text: str) -> dt.date:
    for pattern, formats in _DATE_FORMATS:
        for match in pattern.finditer(full_text):
            token = " ".join(match.group(1).split())
            for fmt in formats:
                try:
                    return dt.datetime.strptime(token, fmt).date()
                except ValueError:
                    continue
    return dt.date.today()


def _extract_type_from_text(full_text: str) -> str:
    if re.search(r"(?i)\b(?:received\s+from|credited|money\s+received|cashback)\b", full_text):
        return "credit"
    return "debit"


def extract_upi_fields_from_tokens(
    tokens: Sequence[OCRToken],
    keep_raw_text: bool = False,
) -> Optional[ParsedTransaction]:
    """Extract structured UPI transaction fields from positioned OCR tokens."""
    if not tokens:
        return None

    lines = _group_tokens_into_lines(tokens)
    line_texts = [" ".join(t.text for t in line) for line in lines]
    full_text = "\n".join(line_texts)

    amount = _extract_amount_from_lines(lines)
    if amount is None:
        return None

    merchant = _extract_payee_from_lines(lines)
    tx_date = _extract_date_from_text(full_text)
    txn_ref = _extract_txn_id_from_lines(lines)
    tx_type = _extract_type_from_text(full_text)

    acct_match = _ACCOUNT_LAST4_RE.search(full_text)
    account_last4 = acct_match.group(1) if acct_match else None

    stored_raw = redact_sensitive_text(full_text) if keep_raw_text else None

    return ParsedTransaction(
        amount=amount,
        type=tx_type,
        merchant=merchant,
        date=tx_date,
        source="screenshot",
        account_last4=account_last4,
        txn_ref=txn_ref,
        bank="UPI",
        raw_text=stored_raw,
    )


def parse_upi_screenshot(
    image_bytes: bytes,
    keep_raw_text: bool = False,
    ocr_runner: Optional[Callable[[np.ndarray], list[OCRToken]]] = None,
) -> Optional[ParsedTransaction]:
    """Preprocess an uploaded UPI screenshot, run OCR, and extract transaction fields.

    Image bytes are processed strictly in memory and never saved to disk.
    """
    if not image_bytes:
        return None
    preprocessed = preprocess_image(image_bytes)
    runner = ocr_runner or run_ocr
    tokens = runner(preprocessed)
    return extract_upi_fields_from_tokens(tokens, keep_raw_text=keep_raw_text)

