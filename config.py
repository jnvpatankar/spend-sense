"""Central configuration for SpendSense."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# Database settings
DATABASE_URL: str = os.getenv("SPENDSENSE_DB_URL", f"sqlite:///{BASE_DIR / 'spendsense.db'}")

# Privacy defaults: raw SMS/screenshot text is discarded after parsing unless opted in.
KEEP_RAW_TEXT: bool = os.getenv("SPENDSENSE_KEEP_RAW_TEXT", "false").strip().lower() in {
    "1",
    "true",
    "yes",
}

# Supported expense categories
CATEGORIES: tuple[str, ...] = (
    "Food",
    "Transport",
    "Shopping",
    "Bills",
    "Rent",
    "Entertainment",
    "Transfers",
    "Other",
)

DEFAULT_CATEGORY: str = "Other"

# Budget alert threshold (80% of monthly limit)
BUDGET_WARNING_RATIO: float = 0.80

