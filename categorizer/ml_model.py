"""Layer 2: TF-IDF + Logistic Regression merchant text classifier."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.pipeline import FeatureUnion, Pipeline

from config import BASE_DIR, DEFAULT_CATEGORY
from categorizer.dictionary import normalize_merchant_name

DEFAULT_MODEL_PATH = BASE_DIR / "models" / "merchant_clf.joblib"

# Curated Indian merchant & payee training corpus across all 8 categories.
# Includes multiple realistic merchant naming variations so TF-IDF (word + char_wb)
# learns both brand tokens and category cues (cafe, travels, billpay, rent, cinema, etc.).
SEED_TRAINING_SAMPLES: tuple[tuple[str, str], ...] = (
    # Food
    ("Swiggy Food Delivery", "Food"),
    ("Swiggy Order", "Food"),
    ("Swiggy Instamart Groceries", "Food"),
    ("Zomato Food Order", "Food"),
    ("Zomato Media", "Food"),
    ("Blinkit Grocery Delivery", "Food"),
    ("Zeptonow Groceries", "Food"),
    ("Zepto Supermarket Fresh", "Food"),
    ("BigBasket Daily Groceries", "Food"),
    ("DMart Ready Supermarket", "Food"),
    ("Starbucks Coffee Cafe", "Food"),
    ("Blue Tokai Coffee Roasters", "Food"),
    ("Third Wave Coffee Cafe", "Food"),
    ("Chai Point Tea Cafe", "Food"),
    ("Cafe Coffee Day", "Food"),
    ("Dominos Pizza Kitchen", "Food"),
    ("Pizza Hut Restaurant", "Food"),
    ("McDonalds Burgers Kitchen", "Food"),
    ("Haldiram Sweets Snacks", "Food"),
    ("Udupi Sagar Veg Restaurant", "Food"),
    ("Darshini Tiffin Meals", "Food"),
    ("Biryani Blues Kitchen", "Food"),
    ("Behrouz Biryani Meals", "Food"),
    ("Licious Fresh Foods", "Food"),
    ("Country Delight Milk Dairy", "Food"),
    ("Karachi Bakery Cakes", "Food"),
    ("Theobroma Bakery Cafe", "Food"),
    ("Eatfit Healthy Meals", "Food"),
    ("Freshmenu Kitchen Meals", "Food"),
    ("Local Kirana Grocery Mart", "Food"),
    # Transport
    ("Uber India Trip", "Transport"),
    ("Uber Cab Ride", "Transport"),
    ("Ola Cabs Ride", "Transport"),
    ("Ola Auto Trip", "Transport"),
    ("Rapido Bike Taxi", "Transport"),
    ("Rapido Auto Ride", "Transport"),
    ("Namma Metro Rail", "Transport"),
    ("Delhi Metro Rail", "Transport"),
    ("Metro Card Travel", "Transport"),
    ("IRCTC Rail Ticket", "Transport"),
    ("Indian Railways Ticket", "Transport"),
    ("IndiGo Airlines Flight", "Transport"),
    ("Air India Flight Ticket", "Transport"),
    ("MakeMyTrip Flight Travels", "Transport"),
    ("Goibibo Bus Travels", "Transport"),
    ("RedBus Travels Ticket", "Transport"),
    ("Kaveri Travels Bus", "Transport"),
    ("SRS Travels Bus", "Transport"),
    ("Shell Petrol Pump Fuel", "Transport"),
    ("Indian Oil Petrol Fuel", "Transport"),
    ("HPCL Petrol Bunk Fuel", "Transport"),
    ("BPCL Fuel Station", "Transport"),
    ("NHAI FASTag Toll", "Transport"),
    ("Airport Parking Toll", "Transport"),
    ("BluSmart Cab Mobility", "Transport"),
    # Shopping
    ("Amazon.in Retail Store", "Shopping"),
    ("Amazon Pay Shopping", "Shopping"),
    ("Flipkart Retail Store", "Shopping"),
    ("Myntra Fashion Apparel", "Shopping"),
    ("Ajio Fashion Store", "Shopping"),
    ("Nykaa Cosmetics Store", "Shopping"),
    ("Meesho Online Shopping", "Shopping"),
    ("Tata Cliq Store", "Shopping"),
    ("Croma Electronics Store", "Shopping"),
    ("Reliance Digital Electronics", "Shopping"),
    ("Vijay Sales Electronics", "Shopping"),
    ("Decathlon Sports Store", "Shopping"),
    ("IKEA Home Store", "Shopping"),
    ("Lenskart Eyewear Store", "Shopping"),
    ("Westside Fashion Store", "Shopping"),
    ("Pantaloons Fashion Apparel", "Shopping"),
    ("Zara Apparel Store", "Shopping"),
    ("Uniqlo Apparel Store", "Shopping"),
    ("Apollo Pharmacy Store", "Shopping"),
    ("MedPlus Pharmacy Medicines", "Shopping"),
    ("1mg Pharmacy Medicines", "Shopping"),
    ("Pharmeasy Medicines Store", "Shopping"),
    ("Reliance Smart Bazaar", "Shopping"),
    ("Max Fashion Apparel", "Shopping"),
    # Bills
    ("Airtel Postpaid Bill", "Bills"),
    ("Airtel Broadband Billpay", "Bills"),
    ("Jio Prepaid Recharge", "Bills"),
    ("JioFiber Broadband Billpay", "Bills"),
    ("Vodafone Idea Postpaid Bill", "Bills"),
    ("ACT Fibernet Broadband Bill", "Bills"),
    ("Hathway Broadband Bill", "Bills"),
    ("Bescom Electricity Billpay", "Bills"),
    ("Tata Power Electricity Bill", "Bills"),
    ("MSEDCL Electricity Billpay", "Bills"),
    ("Adani Electricity Bill", "Bills"),
    ("BSES Electricity Power Bill", "Bills"),
    ("Mahanagar Power Billpay", "Bills"),
    ("Indane Gas Cylinder Bill", "Bills"),
    ("HP Gas Booking Bill", "Bills"),
    ("Mahanagar Gas Piped Bill", "Bills"),
    ("BWSSB Water Billpay", "Bills"),
    ("Tata Play DTH Recharge", "Bills"),
    ("LIC Insurance Premium", "Bills"),
    ("HDFC Ergo Insurance Bill", "Bills"),
    ("Cred Credit Card Billpay", "Bills"),
    ("BSNL Broadband Bill", "Bills"),
    # Rent
    ("NoBroker House Rent", "Rent"),
    ("Landlord Ramesh Rent", "Rent"),
    ("Suresh Landlord Rent", "Rent"),
    ("House Rent Monthly", "Rent"),
    ("Flat Rent Monthly", "Rent"),
    ("Owner Flat Rent", "Rent"),
    ("PG Rent Bangalore", "Rent"),
    ("Mens PG Accommodation Rent", "Rent"),
    ("Ladies Hostel PG Rent", "Rent"),
    ("Zolo Stays PG Rent", "Rent"),
    ("Stanza Living Hostel Rent", "Rent"),
    ("Colive Accommodation Rent", "Rent"),
    ("Nestaway Flat Rent", "Rent"),
    ("Apartment Society Maintenance", "Rent"),
    ("MyGate Society Maintenance", "Rent"),
    ("Flat Brokerage Rent", "Rent"),
    # Entertainment
    ("Netflix OTT Subscription", "Entertainment"),
    ("Disney Hotstar Subscription", "Entertainment"),
    ("JioHotstar OTT Subscription", "Entertainment"),
    ("Amazon Prime Video Subscription", "Entertainment"),
    ("Spotify Music Subscription", "Entertainment"),
    ("YouTube Premium Subscription", "Entertainment"),
    ("SonyLIV OTT Subscription", "Entertainment"),
    ("Zee5 OTT Subscription", "Entertainment"),
    ("Apple Music Subscription", "Entertainment"),
    ("BookMyShow Movie Tickets", "Entertainment"),
    ("PVR Cinemas Movie Tickets", "Entertainment"),
    ("INOX Cinemas Movie", "Entertainment"),
    ("Cinepolis IMAX Movie", "Entertainment"),
    ("IMAX Multiplex Tickets", "Entertainment"),
    ("PlayStation Gaming Store", "Entertainment"),
    ("Steam Gaming Tickets", "Entertainment"),
    ("District Concert Events Tickets", "Entertainment"),
    ("Wonderla Amusement Events", "Entertainment"),
    # Transfers
    ("Rahul Sharma", "Transfers"),
    ("Ananya Verma", "Transfers"),
    ("Priya Nair", "Transfers"),
    ("Rohan Kumar", "Transfers"),
    ("Neha Kapoor", "Transfers"),
    ("Kavita Joshi", "Transfers"),
    ("Arjun Mehta", "Transfers"),
    ("Vikram Singh", "Transfers"),
    ("Siddharth Patel", "Transfers"),
    ("Sneha Reddy", "Transfers"),
    ("Aditya Gupta", "Transfers"),
    ("Meera Iyer", "Transfers"),
    ("Bank Transfer", "Transfers"),
    ("Incoming Transfer", "Transfers"),
    ("ATM Cash Withdrawal", "Transfers"),
    ("NEFT Self Transfer", "Transfers"),
    ("IMPS Fund Transfer", "Transfers"),
    ("Infosys Ltd Salary", "Transfers"),
    ("Acme Tech Pvt Ltd", "Transfers"),
    ("TCS Payroll Salary", "Transfers"),
    ("Wipro Tech Pvt Ltd", "Transfers"),
    # Other
    ("Unknown Merchant", "Other"),
    ("Charity Relief Donation", "Other"),
    ("NGO Fund Donation", "Other"),
    ("Temple Trust Donation", "Other"),
    ("Income Tax Challan Fee", "Other"),
    ("Passport Seva Govt Fee", "Other"),
    ("University Exam Fee", "Other"),
    ("Bank Annual AMC Charge", "Other"),
    ("Debit Card Annual Fee", "Other"),
    ("Courier Parcel Service", "Other"),
    ("Dry Cleaning Laundry Service", "Other"),
    ("Local Salon Haircut", "Other"),
    ("Pet Clinic Vet Care", "Other"),
    ("Photocopy Stationery Print", "Other"),
    ("Tailor Alteration Service", "Other"),
    ("Notary Stamp Duty Fee", "Other"),
)


def build_pipeline() -> Pipeline:
    """Create the TF-IDF (word + char_wb) + LogisticRegression pipeline."""
    features = FeatureUnion(
        transformer_list=[
            (
                "word_tfidf",
                TfidfVectorizer(
                    ngram_range=(1, 2),
                    lowercase=True,
                    sublinear_tf=True,
                ),
            ),
            (
                "char_tfidf",
                TfidfVectorizer(
                    analyzer="char_wb",
                    ngram_range=(3, 5),
                    lowercase=True,
                    sublinear_tf=True,
                ),
            ),
        ]
    )
    clf = LogisticRegression(
        max_iter=1000,
        C=3.0,
        class_weight="balanced",
        random_state=42,
    )
    return Pipeline([("features", features), ("clf", clf)])


class MerchantClassifier:
    """Scikit-learn TF-IDF + Logistic Regression classifier for merchant text."""

    def __init__(self, min_confidence: float = 0.28) -> None:
        self.min_confidence = min_confidence
        self.pipeline: Optional[Pipeline] = None

    def fit(self, extra_samples: Optional[Iterable[tuple[str, str]]] = None) -> "MerchantClassifier":
        """Train on seed Indian merchant corpus plus any optional user-labeled samples."""
        samples = list(SEED_TRAINING_SAMPLES)
        if extra_samples:
            samples.extend(extra_samples)

        texts = [normalize_merchant_name(text) or text.lower() for text, _ in samples]
        labels = [label for _, label in samples]

        pipeline = build_pipeline()
        pipeline.fit(texts, labels)
        self.pipeline = pipeline
        return self

    def evaluate_cv(self, n_splits: int = 5) -> float:
        """Compute stratified k-fold cross-validation accuracy on the seed dataset."""
        texts = [normalize_merchant_name(t) or t.lower() for t, _ in SEED_TRAINING_SAMPLES]
        labels = [label for _, label in SEED_TRAINING_SAMPLES]
        cv = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42)
        scores = cross_val_score(build_pipeline(), texts, labels, cv=cv, scoring="accuracy")
        return float(np.mean(scores))

    def predict(self, merchant: str) -> tuple[str, float]:
        """Predict (category, confidence) for a merchant string."""
        if self.pipeline is None:
            self.fit()
        assert self.pipeline is not None

        cleaned = normalize_merchant_name(merchant)
        if not cleaned or cleaned == "unknown merchant":
            return DEFAULT_CATEGORY, 1.0

        probs = self.pipeline.predict_proba([cleaned])[0]
        best_idx = int(np.argmax(probs))
        confidence = float(probs[best_idx])
        category = str(self.pipeline.classes_[best_idx])

        if confidence < self.min_confidence:
            return DEFAULT_CATEGORY, confidence
        return category, confidence

    def save(self, path: Path = DEFAULT_MODEL_PATH) -> Path:
        """Persist trained pipeline to disk."""
        if self.pipeline is None:
            self.fit()
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self.pipeline, path)
        return path

    @classmethod
    def load_or_train(cls, path: Path = DEFAULT_MODEL_PATH, min_confidence: float = 0.28) -> "MerchantClassifier":
        """Load persisted pipeline if available, otherwise train and return a fresh classifier."""
        instance = cls(min_confidence=min_confidence)
        if path.exists():
            instance.pipeline = joblib.load(path)
        else:
            instance.fit()
        return instance

