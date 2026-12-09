"""SpendSense Streamlit Frontend — clean expense dashboard for Indian bank SMS & UPI."""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st

from config import CATEGORIES

API_URL = os.getenv("SPENDSENSE_API_URL", "http://127.0.0.1:8000").rstrip("/")
SAMPLE_SMS_TXT = Path(__file__).resolve().parent.parent / "data" / "sample_sms.txt"

_HTTP = requests.Session()
_HTTP.trust_env = False

st.set_page_config(
    page_title="SpendSense — Smart Expense Tracker",
    page_icon="₹",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .block-container { padding-top: 1.5rem; padding-bottom: 2rem; }
    .metric-card {
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        padding: 0.9rem 1.1rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def api_get(path: str, params: dict | None = None):
    resp = _HTTP.get(f"{API_URL}{path}", params=params, timeout=30)
    resp.raise_for_status()
    return resp


def api_post(path: str, json_data: dict | None = None, files=None, data=None, params: dict | None = None):
    resp = _HTTP.post(
        f"{API_URL}{path}",
        json=json_data,
        files=files,
        data=data,
        params=params,
        timeout=120,
    )
    resp.raise_for_status()
    return resp


def api_put(path: str, json_data: dict):
    resp = _HTTP.put(f"{API_URL}{path}", json=json_data, timeout=30)
    resp.raise_for_status()
    return resp


def api_patch(path: str, json_data: dict):
    resp = _HTTP.patch(f"{API_URL}{path}", json=json_data, timeout=30)
    resp.raise_for_status()
    return resp


def api_delete(path: str):
    resp = _HTTP.delete(f"{API_URL}{path}", timeout=30)
    resp.raise_for_status()
    return resp


def format_inr(value: float) -> str:
    return f"₹{value:,.2f}"


# ---------------------------------------------------------------------------
# Sidebar: Status, Quick Demo Seed, Privacy Note & CSV Export
# ---------------------------------------------------------------------------
with st.sidebar:
    st.title("₹ SpendSense")
    st.caption("Indian Bank SMS & UPI Screenshot Expense Tracker")

    try:
        api_get("/health")
        st.success("API connected", icon="✅")
    except Exception as exc:
        st.error(f"Backend unreachable at {API_URL}: {exc}")
        st.stop()

    user_id = st.number_input("Profile ID", min_value=1, max_value=100, value=1, step=1)

    st.divider()
    st.subheader("Quick Start")
    if st.button("Load 60 Sample SMS & Budgets", use_container_width=True, type="primary"):
        try:
            res = api_post("/demo/seed", params={"user_id": int(user_id)}).json()
            st.success(
                f"Added {res['inserted_count']} transactions "
                f"({res['duplicate_count']} duplicates skipped)."
            )
            st.rerun()
        except Exception as exc:
            st.error(f"Failed to seed demo data: {exc}")

    # CSV Export
    try:
        csv_bytes = api_get("/export/csv", params={"user_id": int(user_id)}).content
        st.download_button(
            label="Export All CSV",
            data=csv_bytes,
            file_name="spendsense_transactions.csv",
            mime="text/csv",
            use_container_width=True,
        )
    except Exception:
        pass

    st.divider()
    st.info(
        "**Privacy First**\n"
        "- Only last 4 digits of account numbers are stored.\n"
        "- Raw SMS text and screenshot images are discarded after parsing by default."
    )


# ---------------------------------------------------------------------------
# Main Navigation Tabs
# ---------------------------------------------------------------------------
tab_dash, tab_add, tab_txns, tab_budgets = st.tabs(
    ["Dashboard", "Paste SMS / Upload UPI", "Transactions & Rules", "Budgets"]
)

# ===========================================================================
# TAB 1: DASHBOARD
# ===========================================================================
with tab_dash:
    initial_summary = api_get("/dashboard", params={"user_id": int(user_id)}).json()
    available_months = initial_summary.get("available_months") or [initial_summary["month"]]

    col_title, col_month = st.columns([3, 1])
    with col_title:
        st.header("Monthly Expense Dashboard")
    with col_month:
        selected_month = st.selectbox("Month", options=available_months, index=0)

    summary = (
        initial_summary
        if selected_month == initial_summary["month"]
        else api_get("/dashboard", params={"user_id": int(user_id), "month": selected_month}).json()
    )

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Spend (Debit)", format_inr(summary["total_debit"]))
    k2.metric("Total Income / Credits", format_inr(summary["total_credit"]))
    k3.metric("Net Cash Flow", format_inr(summary["net_flow"]))
    k4.metric("Transactions / Anomalies", f"{summary['transaction_count']} / {len(summary['anomalies'])}")

    # Anomaly alerts
    if summary["anomalies"]:
        st.subheader("Unusual Spend Flags")
        for anom in summary["anomalies"]:
            st.warning(
                f"**{anom['merchant']}** — {format_inr(anom['amount'])} on {anom['date']} "
                f"({anom['category']}): {anom.get('anomaly_reason') or 'Flagged as unusual spend'}"
            )

    # Budget warnings (>= 80%)
    budget_alerts = [b for b in summary["budgets"] if b["status"] in {"warning", "exceeded"}]
    if budget_alerts:
        st.subheader("Budget Alerts")
        for b in budget_alerts:
            if b["status"] == "exceeded":
                st.error(b["message"])
            else:
                st.warning(b["message"])

    if summary["transaction_count"] == 0:
        st.info(
            "No transactions yet for this month. Paste bank SMS or upload a UPI screenshot in the "
            "**Paste SMS / Upload UPI** tab, or click **Load 60 Sample SMS & Budgets** in the sidebar."
        )
    else:
        c_left, c_right = st.columns(2)

        with c_left:
            st.subheader("Spend by Category")
            cat_df = pd.DataFrame(summary["spend_by_category"])
            if not cat_df.empty:
                fig_cat = px.pie(
                    cat_df,
                    names="category",
                    values="amount",
                    hole=0.45,
                    color_discrete_sequence=px.colors.qualitative.Set2,
                )
                fig_cat.update_traces(textposition="inside", textinfo="percent+label")
                fig_cat.update_layout(margin=dict(t=20, b=20, l=10, r=10), showlegend=False)
                st.plotly_chart(fig_cat, use_container_width=True)

        with c_right:
            st.subheader("Top Merchants")
            merch_df = pd.DataFrame(summary["top_merchants"])
            if not merch_df.empty:
                merch_df_sorted = merch_df.sort_values("amount", ascending=True)
                fig_merch = px.bar(
                    merch_df_sorted,
                    x="amount",
                    y="merchant",
                    orientation="h",
                    text_auto=".2s",
                    labels={"amount": "Spend (₹)", "merchant": ""},
                )
                fig_merch.update_layout(margin=dict(t=20, b=20, l=10, r=10))
                st.plotly_chart(fig_merch, use_container_width=True)

        c_trend, c_cd = st.columns([2, 1])

        with c_trend:
            st.subheader("Daily Spend & Credit Trend")
            trend_df = pd.DataFrame(summary["daily_trend"])
            if not trend_df.empty:
                fig_trend = go.Figure()
                fig_trend.add_trace(
                    go.Bar(x=trend_df["date"], y=trend_df["debit"], name="Debit (₹)", marker_color="#ef4444")
                )
                fig_trend.add_trace(
                    go.Bar(x=trend_df["date"], y=trend_df["credit"], name="Credit (₹)", marker_color="#10b981")
                )
                fig_trend.update_layout(
                    barmode="group",
                    margin=dict(t=20, b=20, l=10, r=10),
                    xaxis_title="Date",
                    yaxis_title="Amount (₹)",
                )
                st.plotly_chart(fig_trend, use_container_width=True)

        with c_cd:
            st.subheader("Credit vs Debit")
            fig_cd = go.Figure(
                data=[
                    go.Bar(
                        x=["Debit", "Credit"],
                        y=[summary["total_debit"], summary["total_credit"]],
                        marker_color=["#ef4444", "#10b981"],
                        text=[format_inr(summary["total_debit"]), format_inr(summary["total_credit"])],
                        textposition="auto",
                    )
                ]
            )
            fig_cd.update_layout(margin=dict(t=20, b=20, l=10, r=10), yaxis_title="Amount (₹)")
            st.plotly_chart(fig_cd, use_container_width=True)

        if summary["budgets"]:
            st.subheader("Category Budgets")
            for b in summary["budgets"]:
                ratio = min(1.0, b["usage_pct"] / 100.0)
                st.write(
                    f"**{b['category']}** — {format_inr(b['spent'])} / {format_inr(b['monthly_limit'])} "
                    f"({b['usage_pct']:.1f}%)"
                )
                st.progress(ratio)


# ===========================================================================
# TAB 2: PASTE SMS / UPLOAD UPI SCREENSHOT
# ===========================================================================
with tab_add:
    col_sms, col_ocr = st.columns(2)

    with col_sms:
        st.subheader("Paste Bank or UPI SMS")
        st.caption("Supports HDFC, SBI, ICICI, Axis, Kotak, and generic UPI messages (single or bulk).")

        if "sms_draft" not in st.session_state:
            st.session_state["sms_draft"] = ""

        if st.button("Fill Sample SMS Batch"):
            if SAMPLE_SMS_TXT.exists():
                st.session_state["sms_draft"] = SAMPLE_SMS_TXT.read_text(encoding="utf-8")

        sms_input = st.text_area(
            "Paste one or more SMS messages",
            key="sms_draft",
            height=240,
            placeholder="Sent Rs.450.00 From HDFC Bank A/C *1234 To Swiggy On 14-11-24 Ref 431987654321.",
        )
        keep_raw_sms = st.checkbox("Keep masked raw SMS text (optional; off by default)", value=False)

        if st.button("Extract & Save SMS Transactions", type="primary", use_container_width=True):
            if not sms_input.strip():
                st.warning("Please paste at least one SMS message.")
            else:
                try:
                    res = api_post(
                        "/transactions/sms",
                        json_data={
                            "sms_text": sms_input,
                            "user_id": int(user_id),
                            "keep_raw_text": keep_raw_sms,
                        },
                    ).json()
                    st.success(
                        f"Saved {res['inserted_count']} transaction(s) | "
                        f"Duplicates skipped: {res['duplicate_count']} | "
                        f"Non-txn ignored: {res['ignored_count']}"
                    )
                    if res["transactions"]:
                        st.dataframe(pd.DataFrame(res["transactions"]), use_container_width=True)
                    for anom in res["anomalies_flagged"]:
                        st.warning(f"Anomaly: {anom['merchant']} ({format_inr(anom['amount'])}) — {anom['anomaly_reason']}")
                    for alert in res["budget_alerts"]:
                        st.warning(alert["message"])
                except Exception as exc:
                    st.error(f"SMS extraction failed: {exc}")

    with col_ocr:
        st.subheader("Upload UPI Screenshot")
        st.caption("Supports GPay, PhonePe, and Paytm payment receipts. Image is never saved to disk.")

        uploaded = st.file_uploader(
            "Choose a payment screenshot",
            type=["png", "jpg", "jpeg", "webp"],
        )
        keep_raw_ocr = st.checkbox("Keep redacted OCR text (optional; off by default)", value=False)

        if uploaded is not None:
            st.image(uploaded, caption="Uploaded screenshot preview", width=280)
            if st.button("Run OCR & Save Transaction", type="primary", use_container_width=True):
                with st.spinner("Preprocessing screenshot and running OCR..."):
                    try:
                        res = api_post(
                            "/transactions/screenshot",
                            files={"file": (uploaded.name, uploaded.getvalue(), uploaded.type or "image/png")},
                            data={"user_id": str(int(user_id)), "keep_raw_text": str(keep_raw_ocr).lower()},
                        ).json()
                        if res["duplicate_count"] > 0 and res["inserted_count"] == 0:
                            st.info("Duplicate payment detected (already exists via SMS or earlier upload).")
                        else:
                            st.success(f"Extracted and saved {res['inserted_count']} transaction!")
                            if res["transactions"]:
                                st.dataframe(pd.DataFrame(res["transactions"]), use_container_width=True)
                    except requests.HTTPError as http_err:
                        detail = http_err.response.json().get("detail", str(http_err))
                        st.error(f"OCR parsing error: {detail}")
                    except Exception as exc:
                        st.error(f"OCR failed: {exc}")


# ===========================================================================
# TAB 3: TRANSACTIONS & USER CATEGORY OVERRIDE RULES
# ===========================================================================
with tab_txns:
    st.subheader("Transactions & Category Corrections")

    f1, f2, f3, f4 = st.columns(4)
    cat_filter = f1.selectbox("Filter Category", ["All", *CATEGORIES])
    type_filter = f2.selectbox("Filter Type", ["All", "debit", "credit"])
    source_filter = f3.selectbox("Filter Source", ["All", "sms", "screenshot"])
    anom_only = f4.checkbox("Anomalies Only", value=False)

    params: dict[str, object] = {"user_id": int(user_id), "anomalies_only": anom_only}
    if cat_filter != "All":
        params["category"] = cat_filter
    if type_filter != "All":
        params["type"] = type_filter
    if source_filter != "All":
        params["source"] = source_filter

    txns = api_get("/transactions", params=params).json()
    if txns:
        df_txns = pd.DataFrame(txns)
        display_cols = [
            "id",
            "date",
            "type",
            "amount",
            "merchant",
            "category",
            "source",
            "account_last4",
            "txn_ref",
            "is_anomaly",
            "anomaly_reason",
        ]
        st.dataframe(df_txns[display_cols], use_container_width=True, hide_index=True)

        st.divider()
        c_fix, c_del = st.columns(2)
        with c_fix:
            st.markdown("#### Correct Transaction Category (Creates User Rule)")
            tx_options = {
                f"#{t['id']} | {t['date']} | {t['merchant']} | {format_inr(t['amount'])} [{t['category']}]": t["id"]
                for t in txns
            }
            chosen_label = st.selectbox("Select Transaction", list(tx_options.keys()))
            new_category = st.selectbox("New Category", list(CATEGORIES))
            create_rule = st.checkbox("Remember rule for this merchant (overrides dictionary & ML)", value=True)
            if st.button("Apply Category Correction", type="primary"):
                tx_id = tx_options[chosen_label]
                api_patch(
                    f"/transactions/{tx_id}/category",
                    json_data={
                        "category": new_category,
                        "create_rule": create_rule,
                        "apply_to_merchant_history": create_rule,
                    },
                )
                st.success("Updated category and saved rule!")
                st.rerun()

        with c_del:
            st.markdown("#### Delete Transaction")
            del_label = st.selectbox("Transaction to Delete", list(tx_options.keys()), key="del_select")
            if st.button("Delete Selected Transaction"):
                api_delete(f"/transactions/{tx_options[del_label]}")
                st.success("Transaction deleted.")
                st.rerun()
    else:
        st.info("No transactions match the selected filters.")

    st.divider()
    st.subheader("Merchant Override Rules (`merchant_rules`)")
    rules = api_get("/rules").json()
    if rules:
        st.dataframe(pd.DataFrame(rules), use_container_width=True, hide_index=True)
    else:
        st.caption("No custom merchant rules saved yet.")


# ===========================================================================
# TAB 4: BUDGETS
# ===========================================================================
with tab_budgets:
    st.subheader("Monthly Category Budgets (Alert at 80% Usage)")

    with st.form("budget_form"):
        b_col1, b_col2 = st.columns(2)
        b_cat = b_col1.selectbox("Category", list(CATEGORIES))
        b_limit = b_col2.number_input("Monthly Limit (₹)", min_value=100.0, value=5000.0, step=500.0)
        submitted = st.form_submit_button("Save Budget Limit", type="primary")
        if submitted:
            api_put(
                "/budgets",
                json_data={"user_id": int(user_id), "category": b_cat, "monthly_limit": float(b_limit)},
            )
            st.success(f"Saved monthly budget of {format_inr(b_limit)} for {b_cat}.")
            st.rerun()

    budgets = api_get("/budgets", params={"user_id": int(user_id)}).json()
    if budgets:
        st.dataframe(pd.DataFrame(budgets), use_container_width=True, hide_index=True)
    else:
        st.info("No monthly budgets configured yet.")

