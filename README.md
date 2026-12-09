# SpendSense — Smart Expense Tracker for Indian Users

SpendSense turns pasted Indian bank/UPI SMS messages and uploaded UPI payment screenshots (GPay, PhonePe, Paytm) into a categorized, privacy-first expense dashboard.

> **Note:** Because web browsers cannot read a phone's SMS inbox directly, SpendSense uses paste/upload input only.

---

## Features

- **Multi-Bank SMS Parser (`parsers/sms.py`)**: Regex extraction for HDFC, SBI, ICICI, Axis, Kotak, and generic UPI/card/NEFT/IMPS alerts. Supports pasting many messages at once while filtering out OTPs, promos, and failed transaction alerts.
- **UPI Screenshot OCR (`parsers/ocr.py`)**: In-memory grayscale + resize preprocessing and EasyOCR extraction using keyword & spatial positions (`Paid to`, `₹`, `Transaction ID`, `UTR`).
- **3-Layer Categorization (`categorizer/`)**:
  1. **User Override Rules (`merchant_rules` table, `set_by='user'`)** — overrides everything else.
  2. **Curated Merchant Dictionary** (`Swiggy` → `Food`, `Uber` → `Transport`, etc.).
  3. **TF-IDF + Logistic Regression Classifier** (`scikit-learn` word + `char_wb` n-grams) across 8 categories: `Food`, `Transport`, `Shopping`, `Bills`, `Rent`, `Entertainment`, `Transfers`, `Other`.
- **Cross-Source Duplicate Detection (`db/dedup.py`)**: Matches payments arriving as both SMS and screenshot on `txn_ref` (UPI Ref / Transaction ID) or `(amount + date + merchant)`.
- **Anomaly Detection (`anomaly/detector.py`)**: Combines per-category z-score/median multiples and `IsolationForest` to generate readable alerts such as *"This spend is 4x your usual shopping transaction"*.
- **Monthly Budgets & 80% Alerts**: Set monthly limits per category with automatic warnings at 80% usage and alerts at 100%.
- **Real-Time Web Dashboard & CSV Export (`frontend/` + `api/events.py`)**: Clean responsive HTML/CSS/JS single-page app served directly by FastAPI with Server-Sent Events (`GET /events`) for instant live updates across charts (Plotly.js), anomaly alerts, budget progress bars, transactions, and dark/light mode.

---

## Privacy Guarantees

- **No Full Account Numbers**: Only the last 4 digits (`account_last4`) are extracted and stored.
- **No Raw Content Retention by Default**: `raw_text` is discarded immediately after parsing (`SPENDSENSE_KEEP_RAW_TEXT=false`). Even if explicitly enabled, account numbers are automatically redacted before persistence.
- **In-Memory Screenshot Processing**: Uploaded UPI screenshots are processed in memory and never saved to disk.

---

## Project Structure

```text
.
├── api/
│   ├── main.py              # FastAPI app entry point
│   ├── schemas.py           # Pydantic request/response schemas
│   ├── services.py          # Ingestion, dashboard aggregation, budgets
│   └── routes/              # transactions, dashboard, budgets, rules
├── anomaly/
│   └── detector.py          # Z-score + Isolation Forest anomaly detector
├── categorizer/
│   ├── dictionary.py        # Layer 1 Indian merchant dictionary
│   ├── ml_model.py          # Layer 2 TF-IDF + Logistic Regression
│   └── service.py           # Layer 3 orchestrator & merchant_rules CRUD
├── db/
│   ├── database.py          # SQLAlchemy engine & session management
│   ├── dedup.py             # SMS/screenshot duplicate detection
│   └── models.py            # User, Transaction, MerchantRule, Budget
├── parsers/
│   ├── models.py            # ParsedTransaction dataclass
│   ├── sms.py               # Multi-bank + bulk SMS parser
│   └── ocr.py               # Image preprocessing + EasyOCR UPI parser
├── ui/
│   └── app.py               # Streamlit + Plotly dashboard
├── data/
│   ├── sample_sms.json      # 60 labeled anonymized SMS test cases
│   └── sample_sms.txt       # Batch paste demo file
├── tests/                   # Pytest unit & integration suite
├── config.py
└── requirements.txt
```

---

## Local Setup & Running

### 1. Create a virtual environment and install dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Run the test suite
```bash
pytest
```

### 3. Start the SpendSense Web App (FastAPI + Real-Time HTML/CSS/JS UI)
```bash
uvicorn api.main:app --host 127.0.0.1 --port 8000 --reload
```
- **Web App**: http://127.0.0.1:8000 (click **Load 60 Sample SMS** in the header to explore immediately)
- **Swagger API Docs**: http://127.0.0.1:8000/docs

---

## Deployment Notes

### Option A: Render (Backend + Frontend Services)
1. **FastAPI Web Service**:
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `uvicorn api.main:app --host 0.0.0.0 --port $PORT`
   - Optional persistent disk mounted at `/data` with `SPENDSENSE_DB_URL=sqlite:////data/spendsense.db`.
2. **Streamlit Web Service**:
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `streamlit run ui/app.py --server.port $PORT --server.address 0.0.0.0 --server.headless true`
   - Environment variable: `SPENDSENSE_API_URL=https://<your-fastapi-service>.onrender.com`

### Option B: Hugging Face Spaces (Docker Space)
1. Create a **Docker** Space with exposed port `7860`.
2. Start Uvicorn on `127.0.0.1:8000` in the background and Streamlit on `0.0.0.0:7860` (`--server.headless true`) in a lightweight startup script:
   ```bash
   uvicorn api.main:app --host 127.0.0.1 --port 8000 &
   streamlit run ui/app.py --server.port 7860 --server.address 0.0.0.0 --server.headless true
   ```
3. Note: First OCR call downloads EasyOCR English weights (~100 MB); on free-tier CPU Spaces, pre-download weights in the `Dockerfile` or allow ~10–15 seconds on the first screenshot upload.

