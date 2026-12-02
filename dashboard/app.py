"""T46 Streamlit Dashboard for PetroTwin Forecasting, BOG Scenarios, XAI & Monitoring."""

from __future__ import annotations

import os
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

try:
    from dashboard.api_client import PetroTwinAPIClient
except ModuleNotFoundError:
    from api_client import PetroTwinAPIClient

st.set_page_config(
    page_title="PetroTwin · Dự báo & Giám sát Giá Xăng Dầu",
    page_icon="⛽",
    layout="wide",
)

PRODUCT_LABELS: dict[str, str] = {
    "gasoline_ron95_iii": "Xăng RON 95-III",
    "gasoline_ron95_iv": "Xăng RON 95-IV",
    "gasoline_e5_ron92_ii": "Xăng E5 RON 92-II",
    "gasoline_e10_ron95_iii": "Xăng E10 RON 95-III",
    "diesel_005s_ii": "Dầu Diesel 0.05S-II",
    "diesel_0001s_v": "Dầu Diesel 0.001S-V",
    "diesel_0005s_iv": "Dầu Diesel 0.005S-IV",
    "kerosene_ko": "Dầu Hỏa (KO)",
    "fuel_oil_35s": "Dầu Mazut 3.5S",
}


def _fmt_price(val: float | None, unit: str = "VND/lít") -> str:
    if val is None:
        return "N/A"
    return f"{val:,.0f} {unit}"


def main() -> None:
    st.title("⛽ PetroTwin · Bảng Giám Sát & Dự Báo Giá Xăng Dầu Việt Nam")

    # --- Sidebar Configuration ---
    st.sidebar.header("⚙️ Cấu hình kết nối & Dự báo")
    default_api = os.environ.get("PETROTWIN_API_URL", "http://127.0.0.1:8000")
    api_url = st.sidebar.text_input("FastAPI Backend URL", value=default_api)
    client = PetroTwinAPIClient(base_url=api_url)

    try:
        status_data = client.get_status()
        products_data = client.get_products()
    except Exception as exc:
        st.error(
            f"Không thể kết nối tới FastAPI Backend tại `{api_url}`.\n\n"
            f"Chi tiết lỗi: `{exc}`\n\n"
            "Hãy khởi chạy backend bằng lệnh:\n"
            "`uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`"
        )
        return

    health = status_data["health"]
    freshness = status_data["freshness"]
    alerts = status_data.get("alerts", [])

    # --- Header Status & Freshness Bar ---
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(
        "Trạng thái API & Model",
        "Sẵn sàng" if health["package_loaded"] else "Chưa tải model",
        delta=f"{health.get('package_id') or 'N/A'} v{health.get('package_version') or '-'}",
    )
    c2.metric(
        "Mô hình chính / Dự phòng",
        health.get("primary_model_version") or "N/A",
        delta=f"Backup: {health.get('backup_model_version') or 'N/A'}",
    )
    brent_src = freshness["sources"].get("brent", {})
    fx_src = freshness["sources"].get("fx", {})
    c3.metric(
        "Độ tươi Brent / USD-VND",
        f"{brent_src.get('latest_date') or 'N/A'} | {fx_src.get('latest_date') or 'N/A'}",
        delta="Cảnh báo dữ liệu cũ" if freshness.get("any_stale") else "Dữ liệu mới",
        delta_color="inverse" if freshness.get("any_stale") else "normal",
    )
    log_counts = status_data.get("forecast_log_summary", {})
    c4.metric(
        "Nhật ký dự báo (forecast_log)",
        f"{log_counts.get('total', 0)} bản ghi",
        delta=f"Đã đối soát: {log_counts.get('reconciled', 0)} | Chờ giá: {log_counts.get('pending_actual', 0)}",
    )

    if alerts:
        for alert in alerts:
            if alert["severity"] == "warning":
                st.warning(f"**[{alert['code']}]** {alert['message']}")
            else:
                st.info(f"**[{alert['code']}]** {alert['message']}")

    st.caption(
        "⚠️ *Giới hạn diễn giải: PetroTwin là dự án nghiên cứu/giáo dục. Giá dự báo chỉ mang tính "
        "tham khảo có điều kiện, không phải giá điều hành chính thức của Liên Bộ. SHAP phản ánh "
        "mức đóng góp trong mô hình, không khẳng định quan hệ nhân quả.*"
    )

    # --- Sidebar Product & On-Demand Forecast Form ---
    available_products = [p["product_id"] for p in products_data.get("products", [])]
    default_idx = (
        available_products.index("gasoline_ron95_iii")
        if "gasoline_ron95_iii" in available_products
        else 0
    )
    selected_product = st.sidebar.selectbox(
        "Mặt hàng theo dõi",
        options=available_products,
        index=default_idx,
        format_func=lambda pid: f"{PRODUCT_LABELS.get(pid, pid)} ({pid})",
    )

    model_role = st.sidebar.radio(
        "Vai trò mô hình dự báo",
        options=["primary", "backup"],
        format_func=lambda r: "Primary (SARIMAX tuned)" if r == "primary" else "Backup (XGBoost tuned)",
    )

    latest_mkt = products_data.get("latest_market", {})
    st.sidebar.subheader("🧪 Chạy dự báo mới / Giả lập đầu vào")
    with st.sidebar.form("forecast_form"):
        brent_input = st.number_input(
            "Giá dầu Brent (USD/thùng)",
            min_value=1.0,
            max_value=300.0,
            value=float(latest_mkt.get("brent_usd_per_barrel") or 75.0),
            step=0.5,
        )
        fx_input = st.number_input(
            "Tỷ giá USD/VND",
            min_value=10000.0,
            max_value=40000.0,
            value=float(latest_mkt.get("usd_vnd_rate") or 25400.0),
            step=50.0,
        )
        persist_flag = st.checkbox("Lưu vào forecast_log (T41)", value=True)
        run_btn = st.form_submit_button("🚀 Tạo dự báo ngay", use_container_width=True)

    if run_btn:
        with st.spinner("Đang chạy dự báo giá + xác suất BOG + giải thích TreeSHAP..."):
            try:
                fc_resp = client.create_forecast(
                    {
                        "product_ids": [selected_product],
                        "brent_usd_per_barrel": brent_input,
                        "brent_observation_date": latest_mkt.get("brent_observation_date"),
                        "usd_vnd_rate": fx_input,
                        "fx_observation_date": latest_mkt.get("fx_observation_date"),
                        "model_role": model_role,
                        "persist_to_log": persist_flag,
                        "trigger_source": "dashboard_manual",
                    }
                )
                st.session_state["latest_forecast"] = fc_resp["forecasts"][0]
                st.sidebar.success(f"Đã tạo dự báo `{fc_resp['batch_id']}`!")
            except Exception as exc:
                st.sidebar.error(f"Lỗi khi chạy dự báo: {exc}")

    if st.sidebar.button("🔄 Đối soát với giá điều hành mới nhất", use_container_width=True):
        try:
            rec_res = client.reconcile_actuals()
            st.sidebar.success(
                f"Đã đối soát xong ({rec_res['newly_matched_count']} bản ghi khớp mới)."
            )
        except Exception as exc:
            st.sidebar.error(f"Lỗi đối soát: {exc}")

    # Load history and monitoring data
    history_data = client.get_forecast_history(product_id=selected_product, limit=100, official_tail=40)
    metrics_data = client.get_monitoring_metrics(product_id=selected_product)

    continuous_list: list[dict[str, Any]] = history_data.get("continuous_forecasts", [])
    official_list: list[dict[str, Any]] = history_data.get("official_actuals", [])

    # Determine which forecast record to display in Area 2 & Area 3
    active_fc: dict[str, Any] | None = None
    sess_fc = st.session_state.get("latest_forecast")
    if sess_fc and sess_fc.get("product_id") == selected_product:
        active_fc = sess_fc
    elif continuous_list:
        latest_logged = continuous_list[0]
        active_fc = {
            "forecast_id": latest_logged["forecast_id"],
            "product_id": latest_logged["product_id"],
            "unit_code": latest_logged["unit_code"],
            "target_effective_at_local": latest_logged["target_effective_at_local"],
            "latest_domestic_price": latest_logged["latest_domestic_price"],
            "scenario_no_bog": {
                "predicted_price": latest_logged["scenario_no_bog"],
                "unit_code": latest_logged["unit_code"],
                "model_version": latest_logged["model_version"],
                "model_role": latest_logged["model_role"],
            },
            "scenario_with_bog": {
                "available": latest_logged["scenario_with_bog"] is not None,
                "predicted_price": latest_logged["scenario_with_bog"],
                "assumed_bog_amount": latest_logged["assumed_bog_amount"],
                "scenario_delta": latest_logged["scenario_delta"],
                "unit_code": latest_logged["unit_code"],
                "assumption_note": "Kịch bản minh họa có điều kiện theo trung vị mức chi quỹ BOG lịch sử.",
            },
            "bog_probability": {
                "p_spend": latest_logged["bog_probability"],
                "predicted_label": latest_logged["bog_predicted_label"],
                "calibration_verified": False,
                "provisional_note": "Mô hình BOG ở trạng thái provisional (chưa kiểm chứng calibration độc lập).",
            },
            "explanation": latest_logged.get("explanation"),
        }

    # =========================================================================
    # AREA 2: 2 KỊCH BẢN GIÁ & XÁC SUẤT SỬ DỤNG QUỸ BOG
    # =========================================================================
    st.divider()
    st.subheader(f"📊 Khu vực 2 · 2 Kịch bản giá & Xác suất BOG — {PRODUCT_LABELS.get(selected_product, selected_product)}")

    if active_fc is None:
        st.info(
            "Chưa có bản ghi dự báo nào cho mặt hàng này trong `forecast_log`. "
            "Nhấn **🚀 Tạo dự báo ngay** ở thanh bên trái để chạy inference trực tiếp từ gói mô hình T35."
        )
    else:
        s1 = active_fc["scenario_no_bog"]
        s2 = active_fc["scenario_with_bog"]
        bog = active_fc["bog_probability"]
        latest_dom = active_fc.get("latest_domestic_price")
        unit = s1.get("unit_code", "VND/liter")

        col_s1, col_s2, col_bog = st.columns([1, 1, 1.2])
        with col_s1:
            diff_vs_prev = (
                f"{s1['predicted_price'] - latest_dom:+,.0f} so với kỳ trước"
                if latest_dom is not None
                else None
            )
            st.metric(
                label="Kịch bản 1 · Không sử dụng Quỹ BOG",
                value=_fmt_price(s1["predicted_price"], unit),
                delta=diff_vs_prev,
            )
            st.caption(f"Mô hình: `{s1['model_version']}` ({s1['model_role']})")

        with col_s2:
            if s2.get("available") and s2.get("predicted_price") is not None:
                delta_str = (
                    f"Chênh lệch: {s2['scenario_delta']:+,.0f} {unit} (giả định chi {s2['assumed_bog_amount']:,.0f})"
                    if s2.get("scenario_delta") is not None
                    else None
                )
                st.metric(
                    label="Kịch bản 2 · Có sử dụng Quỹ BOG (Giả định)",
                    value=_fmt_price(s2["predicted_price"], unit),
                    delta=delta_str,
                )
            else:
                st.metric(label="Kịch bản 2 · Có sử dụng Quỹ BOG", value="Chưa khả dụng")
            st.caption(s2.get("assumption_note", ""))

        with col_bog:
            p_spend = bog.get("p_spend")
            st.markdown("**Xác suất / Độ tin cậy chi Quỹ BOG — P(SPEND)**")
            if p_spend is not None:
                st.progress(min(max(float(p_spend), 0.0), 1.0))
                st.write(
                    f"**P(SPEND) = {p_spend * 100:.1f}%** · Nhãn dự báo: `{bog.get('predicted_label')}` "
                    f"· Ngưỡng: `0.50`"
                )
            else:
                st.write("Không có dữ liệu xác suất BOG.")
            st.caption(f"⚠️ {bog.get('provisional_note', '')}")

    # =========================================================================
    # AREA 1: BIỂU ĐỒ DIỄN BIẾN THỜI GIAN
    # =========================================================================
    st.divider()
    st.subheader("📈 Khu vực 1 · Biểu đồ diễn biến thời gian (Đầu vào · Dự báo liên tục · Giá điều hành thực tế)")

    if official_list:
        off_df = pd.DataFrame(official_list)
        off_df["timestamp"] = pd.to_datetime(off_df["effective_at_local"], utc=True).dt.tz_convert(
            "Asia/Ho_Chi_Minh"
        )

        price_series_frames = [
            pd.DataFrame(
                {
                    "timestamp": off_df["timestamp"],
                    "price": off_df["price_value"],
                    "series": "Giá điều hành thực tế (Actual)",
                }
            )
        ]

        if continuous_list:
            fc_df = pd.DataFrame(continuous_list)
            fc_df["timestamp"] = pd.to_datetime(fc_df["forecasted_at_utc"], utc=True).dt.tz_convert(
                "Asia/Ho_Chi_Minh"
            )
            price_series_frames.append(
                pd.DataFrame(
                    {
                        "timestamp": fc_df["timestamp"],
                        "price": fc_df["scenario_no_bog"],
                        "series": "Dự báo liên tục · Kịch bản 1 (Không BOG)",
                    }
                )
            )
            valid_s2 = fc_df.dropna(subset=["scenario_with_bog"])
            if not valid_s2.empty:
                price_series_frames.append(
                    pd.DataFrame(
                        {
                            "timestamp": valid_s2["timestamp"],
                            "price": valid_s2["scenario_with_bog"],
                            "series": "Dự báo liên tục · Kịch bản 2 (Có BOG)",
                        }
                    )
                )

        combined_price = pd.concat(price_series_frames, ignore_index=True)
        price_chart = (
            alt.Chart(combined_price)
            .mark_line(point=True)
            .encode(
                x=alt.X("timestamp:T", title="Thời gian (+07:00)"),
                y=alt.Y("price:Q", title="Giá bán lẻ (VND/lít)", scale=alt.Scale(zero=False)),
                color=alt.Color("series:N", title="Chuỗi giá"),
                tooltip=["timestamp:T", "series:N", alt.Tooltip("price:Q", format=",.0f")],
            )
            .properties(height=320, title="Đối chiếu Giá điều hành thực tế & Chuỗi dự báo liên tục giữa kỳ")
            .interactive()
        )
        st.altair_chart(price_chart, use_container_width=True)

        # Market inputs panel (Brent & USD/VND: historical + continuous intra-period snapshots)
        m_col1, m_col2 = st.columns(2)
        with m_col1:
            brent_frames = [
                pd.DataFrame(
                    {
                        "timestamp": off_df["timestamp"],
                        "brent_usd_per_barrel": off_df["brent_usd_per_barrel"],
                        "source": "Lịch sử kỳ điều hành",
                    }
                ).dropna(subset=["brent_usd_per_barrel"])
            ]
            if continuous_list:
                fc_mkt = pd.DataFrame(continuous_list)
                fc_mkt["timestamp"] = pd.to_datetime(
                    fc_mkt["forecasted_at_utc"], utc=True
                ).dt.tz_convert("Asia/Ho_Chi_Minh")
                brent_frames.append(
                    pd.DataFrame(
                        {
                            "timestamp": fc_mkt["timestamp"],
                            "brent_usd_per_barrel": fc_mkt["brent_usd_per_barrel"],
                            "source": "Snapshot dự báo giữa kỳ",
                        }
                    ).dropna(subset=["brent_usd_per_barrel"])
                )
            brent_df = pd.concat(brent_frames, ignore_index=True)
            if not brent_df.empty:
                b_chart = (
                    alt.Chart(brent_df)
                    .mark_line(point=True)
                    .encode(
                        x=alt.X("timestamp:T", title="Thời gian"),
                        y=alt.Y(
                            "brent_usd_per_barrel:Q",
                            title="Brent (USD/thùng)",
                            scale=alt.Scale(zero=False),
                        ),
                        color=alt.Color("source:N", title="Nguồn"),
                        tooltip=["timestamp:T", "source:N", alt.Tooltip("brent_usd_per_barrel:Q", format=".2f")],
                    )
                    .properties(height=220, title="Biến động giá dầu thô Brent (USD/thùng)")
                )
                st.altair_chart(b_chart, use_container_width=True)

        with m_col2:
            fx_frames = [
                pd.DataFrame(
                    {
                        "timestamp": off_df["timestamp"],
                        "usd_vnd_rate": off_df["usd_vnd_rate"],
                        "source": "Lịch sử kỳ điều hành",
                    }
                ).dropna(subset=["usd_vnd_rate"])
            ]
            if continuous_list:
                fx_frames.append(
                    pd.DataFrame(
                        {
                            "timestamp": fc_mkt["timestamp"],
                            "usd_vnd_rate": fc_mkt["usd_vnd_rate"],
                            "source": "Snapshot dự báo giữa kỳ",
                        }
                    ).dropna(subset=["usd_vnd_rate"])
                )
            fx_df = pd.concat(fx_frames, ignore_index=True)
            if not fx_df.empty:
                f_chart = (
                    alt.Chart(fx_df)
                    .mark_line(point=True)
                    .encode(
                        x=alt.X("timestamp:T", title="Thời gian"),
                        y=alt.Y(
                            "usd_vnd_rate:Q",
                            title="Tỷ giá USD/VND",
                            scale=alt.Scale(zero=False),
                        ),
                        color=alt.Color("source:N", title="Nguồn"),
                        tooltip=["timestamp:T", "source:N", alt.Tooltip("usd_vnd_rate:Q", format=",.0f")],
                    )
                    .properties(height=220, title="Biến động tỷ giá USD/VND")
                )
                st.altair_chart(f_chart, use_container_width=True)
    else:
        st.warning("Chưa có dữ liệu giá điều hành lịch sử cho mặt hàng này.")

    # =========================================================================
    # AREA 3: KHUNG GIẢI THÍCH XAI (6 YẾU TỐ)
    # =========================================================================
    st.divider()
    st.subheader("🧠 Khu vực 3 · Khung giải thích XAI (TreeSHAP & 6 yếu tố giải thích)")

    expl = active_fc.get("explanation") if active_fc else None
    if expl:
        x_col1, x_col2 = st.columns([1, 1.3])
        with x_col1:
            contribs = expl.get("contributions_vnd", {})
            contrib_df = pd.DataFrame(
                [
                    {"Nhóm yếu tố": "Dầu Brent & Brent quy đổi VND", "Đóng góp (VND/lít)": contribs.get("brent_and_combined", 0.0)},
                    {"Nhóm yếu tố": "Tỷ giá USD/VND", "Đóng góp (VND/lít)": contribs.get("exchange_rate", 0.0)},
                    {"Nhóm yếu tố": "Lịch sử giá bán lẻ (Lag/Rolling)", "Đóng góp (VND/lít)": contribs.get("domestic_price_history", 0.0)},
                ]
            )
            shap_chart = (
                alt.Chart(contrib_df)
                .mark_bar()
                .encode(
                    x=alt.X("Đóng góp (VND/lít):Q"),
                    y=alt.Y("Nhóm yếu tố:N", sort="-x"),
                    color=alt.condition(
                        alt.datum["Đóng góp (VND/lít)"] >= 0,
                        alt.value("#dc2626"),
                        alt.value("#0d9488"),
                    ),
                    tooltip=["Nhóm yếu tố", alt.Tooltip("Đóng góp (VND/lít):Q", format="+.2f")],
                )
                .properties(height=220, title="Đóng góp SHAP theo nhóm yếu tố (không nhân quả)")
            )
            st.altair_chart(shap_chart, use_container_width=True)

            top_feats = expl.get("top_features", [])
            if top_feats:
                st.markdown("**Top đặc trưng tác động mạnh nhất:**")
                st.dataframe(pd.DataFrame(top_feats), use_container_width=True, hide_index=True)

        with x_col2:
            answers = expl.get("answers", {})
            q_labels = [
                ("q1_top_driver", "1️⃣ Yếu tố nào tác động nhiều nhất đến dự báo?"),
                ("q2_brent_impact", "2️⃣ Giá dầu Brent tăng/giảm ảnh hưởng thế nào?"),
                ("q3_usd_vnd_impact", "3️⃣ Tỷ giá USD/VND biến động ảnh hưởng thế nào?"),
                ("q4_historical_price_impact", "4️⃣ Lịch sử giá trong nước & các kỳ điều hành trước đóng vai trò gì?"),
                ("q5_bog_usage_reason", "5️⃣ Vì sao hệ thống đánh giá kỳ tới có khả năng sử dụng Quỹ BOG?"),
                ("q6_scenario_difference", "6️⃣ Hai kịch bản có BOG và không có BOG chênh lệch bao nhiêu?"),
            ]
            for key, label in q_labels:
                if key in answers:
                    with st.expander(label, expanded=(key in {"q1_top_driver", "q5_bog_usage_reason", "q6_scenario_difference"})):
                        st.write(answers[key])
    else:
        st.info("Chạy một lần dự báo ở thanh bên trái để xem chi tiết giải thích SHAP & 6 yếu tố XAI.")

    # =========================================================================
    # AREA 4: ĐỐI SOÁT ACTUAL VS FORECAST & BẢNG METRIC MAE / RMSE
    # =========================================================================
    st.divider()
    st.subheader("📏 Khu vực 4 · Đối soát Actual vs Forecast, Bảng Metric MAE/RMSE & Kiểm toán T42")

    live_mon = metrics_data["live_monitoring"]
    overall = live_mon["overall"]
    retrain = live_mon["retrain_policy"]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Live MAE (đã đối soát)", f"{overall['mae']:,.2f} VND/L" if overall["mae"] is not None else "Chờ giá thực tế")
    m2.metric("Live RMSE (đã đối soát)", f"{overall['rmse']:,.2f} VND/L" if overall["rmse"] is not None else "Chờ giá thực tế")
    m3.metric("Live MAPE", f"{overall['mape']:.2f}%" if overall["mape"] is not None else "N/A")
    m4.metric(
        "Chính sách Retrain (T40)",
        "Đề xuất duyệt Retrain" if retrain["retrain_recommended"] else "Ổn định (Không retrain)",
        delta="Auto-retrain: TẮT (bắt buộc duyệt tay)",
    )

    tab_live, tab_audit = st.tabs(["📋 Nhật ký dự báo (forecast_log)", "✅ Bảng đối soát độc lập M5 (T42)"])
    with tab_live:
        if continuous_list:
            display_cols = [
                "forecast_id",
                "forecasted_at_utc",
                "target_effective_at_local",
                "model_version",
                "brent_usd_per_barrel",
                "usd_vnd_rate",
                "scenario_no_bog",
                "scenario_with_bog",
                "bog_probability",
                "actual_price",
                "abs_error",
                "status",
            ]
            log_df = pd.DataFrame(continuous_list)
            cols = [c for c in display_cols if c in log_df.columns]
            st.dataframe(log_df[cols], use_container_width=True, hide_index=True)
        else:
            st.info("Chưa có bản ghi dự báo nào cho mặt hàng này.")

    with tab_audit:
        audit = metrics_data.get("independent_audit_t42", {})
        audit_summary = audit.get("summary")
        if audit_summary:
            st.success(
                f"Trạng thái kiểm toán độc lập T42: **{audit_summary['overall_status']}** · "
                f"Giá: {audit_summary['price_reconciliation']['matched_rows']}/{audit_summary['price_reconciliation']['total_rows_checked']} MATCH "
                f"(sai lệch tối đa: {audit_summary['price_reconciliation']['max_mae_diff']}) · "
                f"BOG: {audit_summary['bog_reconciliation']['matched_rows']}/{audit_summary['bog_reconciliation']['total_rows_checked']} MATCH."
            )
            price_audit_rows = audit.get("price_metrics", [])
            if price_audit_rows:
                st.dataframe(pd.DataFrame(price_audit_rows), use_container_width=True, hide_index=True)
        else:
            st.warning("Chưa tìm thấy báo cáo T42 (`reports/t42/reconciliation_summary.json`).")


if __name__ == "__main__":
    main()
