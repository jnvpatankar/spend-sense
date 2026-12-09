"""Regex-based parser for Indian bank and UPI transaction SMS messages."""

from __future__ import annotations

import datetime as dt
import re
from typing import Optional

from db.models import redact_sensitive_text, sanitize_last4
from parsers.models import ParsedTransaction

# ---------------------------------------------------------------------------
# Non-transaction filter patterns (OTPs, reminders, promos, failures)
# ---------------------------------------------------------------------------
_IGNORE_RE = re.compile(
    r"(?i)\b("
    r"otp|one\s*time\s*password|verification\s*code|do\s*not\s*share|"
    r"has\s*failed|transaction\s*failed|payment\s*failed|declined|unsuccessful|"
    r"could\s*not\s*be\s*processed|reversed\s*back|"
    r"is\s*due\s*on|due\s*date|bill\s*generated|minimum\s*due|payment\s*reminder|"
    r"has\s*requested\s*(?:rs|inr|₹)|collect\s*request|approve\s*the\s*request|"
    r"get\s*upto|cashback\s*offer|apply\s*now|pre-?approved\s*loan"
    r")\b"
)

# Footer / balance clauses stripped before extracting merchant & amount
_FOOTER_STRIP_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:not\s*you\??|if\s*not\s*u\??|to\s*block|call\s*1800\d+|sms\s*block|for\s*dispute)\b.*"
    r"|\b(?:avl\.?\s*bal(?:ance)?|avail\.?\s*bal|available\s*bal(?:ance)?|avl\.?\s*limit|total\s*bal)\b[^.]*\.?"
    r")"
)

# ---------------------------------------------------------------------------
# Bank detection
# ---------------------------------------------------------------------------
_BANK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("HDFC", re.compile(r"(?i)\bhdfc\b")),
    ("SBI", re.compile(r"(?i)\bsbi\b|state\s*bank\s*of\s*india")),
    ("ICICI", re.compile(r"(?i)\bicici\b")),
    ("AXIS", re.compile(r"(?i)\baxis\b")),
    ("KOTAK", re.compile(r"(?i)\bkotak\b")),
    ("UPI", re.compile(r"(?i)\b(?:upi|gpay|google\s*pay|phonepe|paytm|bhim|cred)\b")),
)

# ---------------------------------------------------------------------------
# Amount, account last4, transaction reference, and date patterns
# ---------------------------------------------------------------------------
_CURRENCY_AMOUNT_RE = re.compile(
    r"(?i)(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d{1,2})?)"
)
_ACTION_AMOUNT_RE = re.compile(
    r"(?i)\b(?:debited|credited|spent|paid|sent|received)\s+"
    r"(?:by|for|with|of)?\s*(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d{1,2})?)"
)

_ACCOUNT_LAST4_RE = re.compile(
    r"(?i)\b(?:a/c|ac|acct|account|card)\s*(?:no\.?|number|ending(?:\s+with)?|x+)?\s*"
    r"[:#-]?\s*[xX*]*\d*?(\d{3,4})\b"
)

_TXN_REF_RE = re.compile(
    r"(?i)(?:\b(?:upi\s*ref(?:\s*no\.?)?|ref(?:\s*no\.?|no)?|utr|rrn|order/ref|imps\s*ref)\s*[:#-]?\s*"
    r"|\bupi\s*[:/]\s*(?:p2[ma]/)?)"
    r"([A-Za-z0-9]{6,22})\b"
)

_DATE_PATTERNS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    # 2024-11-10
    (re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"), ("%Y-%m-%d",)),
    # 14-11-2024 or 14/11/2024 or 14-11-24 or 14/11/24
    (
        re.compile(r"\b(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\b"),
        ("%d-%m-%Y", "%d/%m/%Y", "%d-%m-%y", "%d/%m/%y"),
    ),
    # 11-Nov-24, 11-Nov-2024, 18 Nov 2024, 18 Nov 24
    (
        re.compile(r"\b(\d{1,2}[-\s][A-Za-z]{3}[-\s]\d{2,4})\b"),
        ("%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d %b %y"),
    ),
    # 15Nov24, 15Nov2024
    (
        re.compile(r"\b(\d{1,2}[A-Za-z]{3}\d{2,4})\b"),
        ("%d%b%Y", "%d%b%y"),
    ),
)

# ---------------------------------------------------------------------------
# Debit / Credit classification patterns
# ---------------------------------------------------------------------------
_DEBIT_CUE_RE = re.compile(
    r"(?i)\b(?:debited|debit|spent|sent|paid|withdrawn|purchase(?:d)?|auto-?debit)\b"
)
_CREDIT_CUE_RE = re.compile(
    r"(?i)\b(?:credited|credit|received|deposited|refund(?:ed)?|cashback\s+credited)\b"
)

# ---------------------------------------------------------------------------
# Merchant extraction patterns (ordered from most specific to fallback)
# ---------------------------------------------------------------------------
_MERCHANT_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Axis Info- UPI/P2M/432211223344/CHAI POINT or Info: UPI/P2A/123456/NAME
    re.compile(r"(?i)\bInfo[-:\s]+UPI(?:/P2[MA])?/\d+/([^.\n]+)"),
    # Axis/HDFC Info: NEFT-INFOSYS LTD SALARY or NEFT Cr-SBIN0001234-ACME TECH PVT LTD
    re.compile(r"(?i)\bNEFT\s*(?:Cr)?[-:\s]+(?:[A-Z]{4}0[A-Z0-9]{6}[-/\s]+)?([^.\n]+)"),
    re.compile(r"(?i)\bInfo[-:\s]+(?:IMPS|RTGS|UPI)[-/](?:\d+[-/])?([^.\n]+)"),
    # ICICI: "; ZEPTONOW credited."
    re.compile(r"(?i);\s*([A-Za-z0-9@._&'\- ]+?)\s+credited\b"),
    # HDFC credit VPA: "by a/c linked to VPA rahul@okicici"
    re.compile(r"(?i)\blinked\s+to\s+VPA\s+([A-Za-z0-9._-]+@[A-Za-z0-9._-]+)"),
    # Generic "to VPA <vpa>" or "from VPA <vpa>"
    re.compile(r"(?i)\b(?:to|from)\s+VPA\s+([A-Za-z0-9._-]+@[A-Za-z0-9._-]+)"),
    # SBI "trf to Blinkit Refno" / "transfer from ANANYA VERMA Ref No"
    re.compile(
        r"(?i)\b(?:trf|transfer)\s+(?:to|from)\s+(.+?)(?=\s*(?:\bRef(?:\s*no\.?|no)?\b|\bUPI\b|\bon\b|\bvia\b|\bdated\b|\busing\b|\.(?:\s|$)|[(;]|$))"
    ),
    # Generic "via UPI to <merchant>"
    re.compile(
        r"(?i)\bvia\s+UPI\s+to\s+(.+?)(?=\s*(?:\bRef(?:\s*no\.?|no)?\b|\bUPI\b|\bon\b|\bdated\b|\.(?:\s|$)|[(;]|$))"
    ),
    # Card spend: "at <MERCHANT> on <date>"
    re.compile(
        r"(?i)\bat\s+(.+?)(?=\s*(?:\bon\b|\bfor\b|\bRef(?:\s*no\.?|no)?\b|\bUPI\b|\bdated\b|\.(?:\s|$)|[(;]|$))"
    ),
    # "paid to <merchant> via ..." or "to <merchant> on/via/using/Ref"
    re.compile(
        r"(?i)\b(?:paid\s+to|sent\s+.*?\bto|debited\s+.*?\bto|to)\s+"
        r"(?!your\b|a/c\b|ac\b|acct\b|account\b|hdfc\b|sbi\b|icici\b|axis\b|kotak\b|vpa\b)"
        r"(.+?)(?=\s*(?:\bvia\b|\busing\b|\bon\b|\bfrom\b|\bRef(?:\s*no\.?|no)?\b|\bUPI\b|\bOrder/Ref\b|\bdated\b|\.(?:\s|$)|[(;]|$))"
    ),
    # "towards <merchant>" (skip generic "towards cashback/refund/payment from X")
    re.compile(
        r"(?i)\btowards\s+(?!(?:cashback|refund|payment|transfer)\s+from\b)"
        r"(.+?)(?=\s*(?:\bfrom\b|\bvia\b|\bon\b|\bRef(?:\s*no\.?|no)?\b|\bInfo\b|\bUPI\b|\.(?:\s|$)|[(;]|$))"
    ),
    # "for <merchant>" (avoid "for Rs 780" or "for NEFT" or "for dispute")
    re.compile(
        r"(?i)\bfor\s+(?!(?:rs\.?|inr|₹|\d|neft|imps|dispute|any)\b)"
        r"(.+?)(?=\s*(?:\bvia\b|\bon\b|\bRef(?:\s*no\.?|no)?\b|\bUPI\b|\.(?:\s|$)|[(;]|$))"
    ),
    # Credit: "from <sender>" (skip "from HDFC Bank A/c")
    re.compile(
        r"(?i)\bfrom\s+(?!(?:hdfc|sbi|icici|axis|kotak|your|a/c|ac|acct|account)\b)"
        r"(.+?)(?=\s*(?:\bon\b|\bvia\b|\bRef(?:\s*no\.?|no)?\b|\bUPI\b|\bdated\b|\.(?:\s|$)|[(;]|$))"
    ),
    # ICICI card "on <date> on <MERCHANT>."
    re.compile(
        r"(?i)\bon\s+\d{1,2}[-\s/][A-Za-z0-9]{2,3}[-\s/]\d{2,4}\s+on\s+([^.\n]+)"
    ),
)

# Starters indicating a new SMS when multiple single-line messages are pasted together
_SMS_STARTER_RE = re.compile(
    r"(?i)^(?:(?:VM|AD|AX|BZ|JD|JX|TM|VK|QP|TX)-[A-Z0-9]+[:\s]+)?(?:"
    r"sent\s+(?:rs|inr|₹)|amt\s+sent|dear\s+(?:upi|sbi|customer|cardholder)|"
    r"icici\s+bank|hdfc\s+bank|axis\s+bank|kotak\s+bank|update:|alert:|"
    r"inr\s*[\d,]+|rs\.?\s*[\d,]+|₹\s*[\d,]+|your\s+(?:a/?c|otp)|acct\s+[x*\d]+|"
    r"spent\s+(?:rs|inr|₹)|you\s+have\s+paid|paid\s+(?:rs|inr|₹)|received\s+(?:rs|inr|₹)|"
    r"transaction\s+(?:of|for)|otp\b"
    r")"
)

_TRAILING_NOISE_RE = re.compile(
    r"(?i)(?:\s+(?:on|via|from|ref|upi|order/ref|dated|info|a/c|acct)\b.*$|\s*[-.,:;()]+$)"
)


def detect_bank(text: str) -> str:
    """Identify the bank or payment network mentioned in the SMS."""
    for bank, pattern in _BANK_PATTERNS:
        if pattern.search(text):
            return bank
    return "UNKNOWN"


def _extract_amount(text: str) -> Optional[float]:
    for pattern in (_CURRENCY_AMOUNT_RE, _ACTION_AMOUNT_RE):
        match = pattern.search(text)
        if match:
            raw_num = match.group(1).replace(",", "")
            try:
                value = float(raw_num)
                if value > 0:
                    return value
            except ValueError:
                continue
    return None


def _extract_type(text: str) -> Optional[str]:
    """Determine whether the user's account was debited or credited."""
    debit_match = _DEBIT_CUE_RE.search(text)
    credit_match = _CREDIT_CUE_RE.search(text)

    if debit_match and not credit_match:
        return "debit"
    if credit_match and not debit_match:
        return "credit"
    if debit_match and credit_match:
        # Handle templates like: "ICICI Bank Acct XX123 debited for Rs 780; ZEPTONOW credited."
        # Whichever action applies first to the user's account determines direction.
        return "debit" if debit_match.start() < credit_match.start() else "credit"
    return None


def _extract_date(text: str) -> dt.date:
    for pattern, formats in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            token = match.group(1).strip()
            for fmt in formats:
                try:
                    return dt.datetime.strptime(token, fmt).date()
                except ValueError:
                    continue
    return dt.date.today()


def _extract_account_last4(text: str) -> Optional[str]:
    match = _ACCOUNT_LAST4_RE.search(text)
    if match:
        return sanitize_last4(match.group(1))
    return None


def _extract_txn_ref(text: str) -> Optional[str]:
    match = _TXN_REF_RE.search(text)
    if match:
        return match.group(1).strip()
    return None


def _clean_merchant(raw_merchant: str) -> str:
    """Normalize merchant names and convert alphanumeric VPAs into readable labels."""
    merchant = raw_merchant.strip().strip(".,;:-()")
    # Strip trailing parenthetical ref like "(Ref 432055667788)" or "(UPI Ref No ...)"
    merchant = re.sub(r"\s*\((?:upi|ref|order).*$", "", merchant, flags=re.IGNORECASE).strip()

    # Convert VPA like "blue.tokai@paytm" -> "Blue Tokai", unless local part is purely digits
    if "@" in merchant and " " not in merchant:
        local_part, _domain = merchant.split("@", 1)
        if not local_part.isdigit():
            cleaned = re.sub(r"[._-]+", " ", local_part).strip()
            return cleaned.title() if cleaned else merchant
        return merchant

    merchant = _TRAILING_NOISE_RE.sub("", merchant).strip(" .,;:-()")
    merchant = " ".join(merchant.split())
    return merchant


def _extract_merchant(text: str, tx_type: str) -> str:
    for pattern in _MERCHANT_PATTERNS:
        match = pattern.search(text)
        if match:
            candidate = _clean_merchant(match.group(1))
            if candidate and not re.fullmatch(r"(?i)(?:rs|inr|upi|bank|a/c|ac|acct)", candidate):
                return candidate

    # Fallback labels for ATM withdrawals or unlabelled transfers
    if re.search(r"(?i)\batm\b", text):
        return "ATM Withdrawal"
    if re.search(r"(?i)\b(?:transfer|trf|neft|imps|rtgs)\b", text):
        return "Bank Transfer" if tx_type == "debit" else "Incoming Transfer"
    return "Unknown Merchant"


def parse_sms(sms_text: str, keep_raw_text: bool = False) -> Optional[ParsedTransaction]:
    """Parse a single bank or UPI SMS into a structured ParsedTransaction.

    Returns None for non-transactional messages (OTPs, promos, bill reminders, failed txns).
    """
    if not sms_text or not sms_text.strip():
        return None

    normalized = " ".join(sms_text.strip().split())
    if _IGNORE_RE.search(normalized):
        return None

    # Strip security footers and balance suffixes so they never pollute amount/merchant extraction.
    cleaned = _FOOTER_STRIP_RE.sub("", normalized).strip()
    if not cleaned:
        cleaned = normalized

    tx_type = _extract_type(cleaned)
    amount = _extract_amount(cleaned)
    if tx_type is None or amount is None:
        return None

    merchant = _extract_merchant(cleaned, tx_type)
    tx_date = _extract_date(cleaned)
    account_last4 = _extract_account_last4(cleaned)
    txn_ref = _extract_txn_ref(normalized)
    bank = detect_bank(normalized)

    stored_raw = redact_sensitive_text(normalized) if keep_raw_text else None

    return ParsedTransaction(
        amount=round(amount, 2),
        type=tx_type,
        merchant=merchant,
        date=tx_date,
        source="sms",
        account_last4=account_last4,
        txn_ref=txn_ref,
        bank=bank,
        raw_text=stored_raw,
    )


def split_sms_batch(bulk_text: str) -> list[str]:
    """Split a pasted multi-SMS text block into individual SMS message strings."""
    if not bulk_text or not bulk_text.strip():
        return []

    text = bulk_text.replace("\r\n", "\n").strip()
    # Split on blank lines or explicit divider lines (--- / ===)
    raw_blocks = re.split(r"\n\s*(?:[-=]{3,}\s*\n|\n)+", text)

    messages: list[str] = []
    for block in raw_blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        if len(lines) == 1:
            messages.append(lines[0])
            continue

        # Check if multiple lines start distinct SMS messages (pasted without blank lines)
        starter_indices = [idx for idx, line in enumerate(lines) if _SMS_STARTER_RE.match(line)]
        if len(starter_indices) >= 2:
            current: list[str] = []
            for idx, line in enumerate(lines):
                if idx in starter_indices and current:
                    messages.append(" ".join(current))
                    current = [line]
                else:
                    current.append(line)
            if current:
                messages.append(" ".join(current))
        else:
            messages.append(" ".join(lines))

    return messages


def parse_bulk_sms(bulk_text: str, keep_raw_text: bool = False) -> list[ParsedTransaction]:
    """Parse many pasted bank/UPI SMS messages at once, ignoring non-transaction lines."""
    parsed: list[ParsedTransaction] = []
    for message in split_sms_batch(bulk_text):
        tx = parse_sms(message, keep_raw_text=keep_raw_text)
        if tx is not None:
            parsed.append(tx)
    return parsed
