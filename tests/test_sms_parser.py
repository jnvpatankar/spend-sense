"""Accuracy and behavior tests for the Indian bank/UPI SMS parser."""

from __future__ import annotations

import json
from pathlib import Path

from parsers.sms import parse_bulk_sms, parse_sms

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "sample_sms.json"


def _norm(value: str) -> str:
    return " ".join(value.strip().lower().split())


def test_labeled_sms_dataset_accuracy() -> None:
    """Evaluate extraction accuracy across 50+ labeled multi-bank SMS samples."""
    samples = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    assert len(samples) >= 50, f"Expected at least 50 labeled SMS samples, got {len(samples)}"

    total = len(samples)
    amount_ok = 0
    type_ok = 0
    merchant_ok = 0
    date_ok = 0
    last4_ok = 0
    ref_total = 0
    ref_ok = 0
    core_all_ok = 0  # amount + merchant + type all correct
    failures: list[str] = []

    for item in samples:
        parsed = parse_sms(item["sms"], keep_raw_text=False)
        exp = item["expected"]
        if parsed is None:
            failures.append(f"#{item['id']} ({item['bank']}): returned None")
            continue

        amt_match = abs(parsed.amount - exp["amount"]) < 0.01
        type_match = parsed.type == exp["type"]
        merch_match = _norm(parsed.merchant) == _norm(exp["merchant"])
        date_match = parsed.date.isoformat() == exp["date"]
        last4_match = parsed.account_last4 == exp["account_last4"]

        amount_ok += int(amt_match)
        type_ok += int(type_match)
        merchant_ok += int(merch_match)
        date_ok += int(date_match)
        last4_ok += int(last4_match)
        if exp["txn_ref"] is not None:
            ref_total += 1
            ref_ok += int(parsed.txn_ref == exp["txn_ref"])

        if amt_match and type_match and merch_match:
            core_all_ok += 1
        else:
            failures.append(
                f"#{item['id']} ({item['bank']}): got "
                f"(amount={parsed.amount}, type={parsed.type}, merchant={parsed.merchant!r}) "
                f"expected (amount={exp['amount']}, type={exp['type']}, merchant={exp['merchant']!r})"
            )

        # Ensure raw_text is discarded by default for privacy
        assert parsed.raw_text is None

    core_acc = core_all_ok / total
    print(
        f"\nSMS Extraction Accuracy Report ({total} messages):\n"
        f"  Amount accuracy:        {amount_ok}/{total} ({amount_ok / total:.1%})\n"
        f"  Type accuracy:          {type_ok}/{total} ({type_ok / total:.1%})\n"
        f"  Merchant accuracy:      {merchant_ok}/{total} ({merchant_ok / total:.1%})\n"
        f"  Date accuracy:          {date_ok}/{total} ({date_ok / total:.1%})\n"
        f"  Account last4 accuracy: {last4_ok}/{total} ({last4_ok / total:.1%})\n"
        f"  Txn Ref accuracy:       {ref_ok}/{ref_total} ({ref_ok / ref_total:.1%})\n"
        f"  Core exact (amt+merch+type): {core_all_ok}/{total} ({core_acc:.1%})"
    )
    if failures:
        print("Mismatches:\n  " + "\n  ".join(failures))

    assert core_acc >= 0.95, f"Core SMS extraction accuracy {core_acc:.1%} below 95% threshold"
    assert date_ok / total >= 0.95
    assert last4_ok / total >= 0.95
    assert ref_ok / ref_total >= 0.95


def test_bulk_sms_parsing_and_non_txn_filtering() -> None:
    """Support pasting multiple messages at once while ignoring OTPs/promos/failures."""
    bulk_text = """
    Sent Rs.450.00 From HDFC Bank A/C *1234 To Swiggy On 14-11-24 Ref 431987654321.
    Your OTP is 492811 for Rs 500 transaction. Do not share with anyone.
    ---
    Dear UPI user A/C X1234 debited by 320.0 on date 15Nov24 trf to Blinkit Refno 432011223344. -SBI
    Transaction of Rs.999.00 at Flipkart has failed and will be reversed back.
    ICICI Bank Acct XX1234 debited for Rs 780.00 on 11-Nov-24; ZEPTONOW credited. UPI:431655443322.
    """
    txns = parse_bulk_sms(bulk_text)
    assert len(txns) == 3
    assert [t.merchant for t in txns] == ["Swiggy", "Blinkit", "ZEPTONOW"]
    assert [t.amount for t in txns] == [450.0, 320.0, 780.0]


def test_sample_sms_txt_bulk_file() -> None:
    sample_txt = Path(__file__).resolve().parent.parent / "data" / "sample_sms.txt"
    txns = parse_bulk_sms(sample_txt.read_text(encoding="utf-8"))
    assert len(txns) == 8


def test_sms_privacy_raw_text_toggle() -> None:
    sms = "Rs. 500.00 debited from A/c 123456789012 on 10-11-24 to Swiggy. Ref 431500001111."
    tx_private = parse_sms(sms, keep_raw_text=False)
    assert tx_private is not None
    assert tx_private.raw_text is None
    assert tx_private.account_last4 == "9012"

    tx_kept = parse_sms(sms, keep_raw_text=True)
    assert tx_kept is not None
    assert tx_kept.raw_text is not None
    assert "123456789012" not in tx_kept.raw_text
    assert "9012" in tx_kept.raw_text
