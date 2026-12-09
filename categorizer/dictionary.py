"""Layer 1: Curated Indian merchant-to-category keyword dictionary."""

from __future__ import annotations

import re
from typing import Optional

# Ordered from more specific phrases to general keywords so multi-word matches
# like "swiggy instamart" or "landlord ramesh" resolve unambiguously.
MERCHANT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Rent": (
        "nobroker",
        "house rent",
        "flat rent",
        "pg rent",
        "landlord",
        "zolo",
        "stanza living",
        "colive",
        "nestaway",
        "society maintenance",
        "rent",
        "brokerage",
    ),
    "Bills": (
        "bescom",
        "tata power",
        "adani electricity",
        "msedcl",
        "mahavitaran",
        "bses",
        "cesc",
        "electricity",
        "water bill",
        "bwssb",
        "indane",
        "hp gas",
        "bharat gas",
        "mahanagar gas",
        "igl",
        "act fibernet",
        "jiofiber",
        "jio fiber",
        "hathway",
        "airtel",
        "jio prepaid",
        "jio postpaid",
        "vodafone",
        "vi prepaid",
        "bsnl",
        "tata play",
        "dth",
        "broadband",
        "postpaid",
        "prepaid",
        "recharge",
        "billpay",
        "lic",
        "insurance",
        "cred",
    ),
    "Entertainment": (
        "bookmyshow",
        "pvr",
        "inox",
        "cinepolis",
        "netflix",
        "hotstar",
        "jiohotstar",
        "disney",
        "prime video",
        "spotify",
        "youtube premium",
        "sonyliv",
        "zee5",
        "apple music",
        "gaana",
        "jiosaavn",
        "playstation",
        "steam",
        "xbox",
        "cinema",
    ),
    "Transport": (
        "namma metro",
        "delhi metro",
        "mumbai metro",
        "metro card",
        "uber",
        "ola",
        "rapido",
        "meru",
        "irctc",
        "indigo",
        "air india",
        "vistara",
        "akasa",
        "spicejet",
        "makemytrip",
        "goibibo",
        "redbus",
        "abhibus",
        "yulu",
        "fastag",
        "shell petrol",
        "indian oil",
        "hpcl",
        "bpcl",
        "petrol",
        "diesel",
        "fuel",
        "cab",
        "parking",
        "toll",
    ),
    "Food": (
        "swiggy instamart",
        "swiggy",
        "zomato",
        "blinkit",
        "zeptonow",
        "zepto",
        "bigbasket",
        "dmart ready",
        "dmart",
        "starbucks",
        "blue tokai",
        "third wave",
        "chai point",
        "dominos",
        "pizza hut",
        "mcdonalds",
        "kfc",
        "burger king",
        "haldiram",
        "barbeque nation",
        "faasos",
        "behrouz",
        "eatfit",
        "freshmenu",
        "licious",
        "country delight",
        "dunzo",
        "cafe coffee day",
        "subway",
        "bakery",
        "restaurant",
        "biryani",
        "coffee",
        "tea",
    ),
    "Shopping": (
        "amazon",
        "flipkart",
        "myntra",
        "ajio",
        "nykaa",
        "meesho",
        "tatacliq",
        "tata cliq",
        "croma",
        "reliance digital",
        "decathlon",
        "ikea",
        "lenskart",
        "westside",
        "pantaloons",
        "zara",
        "uniqlo",
        "max fashion",
        "firstcry",
        "pharmeasy",
        "1mg",
        "netmeds",
        "apollo pharmacy",
        "urbanic",
        "supermarket",
    ),
    "Transfers": (
        "atm withdrawal",
        "bank transfer",
        "incoming transfer",
        "self transfer",
        "neft",
        "imps",
        "rtgs",
        "salary",
        "pvt ltd",
        "ltd salary",
    ),
}

# Precompile word-boundary-aware patterns for fast, collision-free lookups.
_COMPILED_RULES: list[tuple[str, str, re.Pattern[str]]] = []
for _category, _keywords in MERCHANT_KEYWORDS.items():
    for _kw in _keywords:
        # Match keyword as whole word/phrase (also allow joined uppercase like ZEPTONOW)
        _pattern = re.compile(rf"(?i)(?:^|[^a-z0-9]){re.escape(_kw)}(?:$|[^a-z0-9])")
        _COMPILED_RULES.append((_kw, _category, _pattern))


def normalize_merchant_name(merchant: str) -> str:
    """Normalize merchant text for consistent rule and dictionary matching."""
    cleaned = re.sub(r"[^a-z0-9\s.&'-]", " ", merchant.strip().lower())
    return " ".join(cleaned.split())


def lookup_merchant_dictionary(merchant: str) -> Optional[str]:
    """Return a category from the curated dictionary, or None if no keyword matches."""
    norm = normalize_merchant_name(merchant)
    if not norm:
        return None

    padded = f" {norm} "
    for _kw, category, pattern in _COMPILED_RULES:
        if pattern.search(padded):
            return category

    # Secondary check for concatenated merchant tokens (e.g., "bescombillpay", "swiggyorder")
    compact = norm.replace(" ", "")
    for kw, category, _pattern in _COMPILED_RULES:
        kw_compact = kw.replace(" ", "")
        if len(kw_compact) >= 5 and kw_compact in compact:
            return category

    return None

