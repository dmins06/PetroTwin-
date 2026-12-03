"""T45/T46 Streamlit Dashboard for PetroTwin Forecasting, BOG Scenarios, Q1-Q6 XAI & Monitoring."""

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
    "gasoline_e10_ron95_iii": "Xăng E10 RON 95-III",
    "gasoline_e5_ron92_ii": "Xăng E5 RON 92-II",
    "diesel_0001s_v": "Dầu Diesel 0.001S-V",
    "diesel_005s_ii": "Dầu Diesel 0.05S-II",
    "gasoline_ron95_iii": "Xăng RON 95-III",
    "gasoline_ron95_iv": "Xăng RON 95-IV",
    "diesel_0005s_iv": "Dầu Diesel 0.005S-IV",
    "kerosene_ko": "Dầu Hỏa (KO)",
    "fuel_oil_35s": "Dầu Mazut 3.5S",
}

Q1_Q6_LABELS: list[tuple[str, str]] = [
    ("q1_brent_impact", "1️⃣ [Original Spec] Tác động của giá dầu thô Brent"),
    ("q2_usd_vnd_impact", "2️⃣ [Original Spec] Tác động của tỷ giá USD/VND"),
    ("q3_historical_price_impact", "3️⃣ [Original Spec] Vai trò của lịch sử giá bán lẻ trong nước"),
    ("q4_bog_usage_reason", "4️⃣ [Original Spec] Đánh giá xác suất & yếu tố liên quan Quỹ BOG"),
    ("q5_scenario_difference", "5️⃣ [Original Spec] Chênh lệch giữa Kịch bản 1 (Không BOG) và Kịch bản 2 (Có BOG)"),
    ("q6_reliability_and_limitations", "6️⃣ [Supplementary Spec · T33 Q6] Độ tin cậy dữ liệu đầu vào, hỗ trợ lịch sử & giới hạn mô hình"),
]


def _fmt_price(val: float | None, unit: str = "VND/liter") -> str:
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
        with st.spinner("Đang kết nối & tải trạng thái hệ thống..."):
            status_data = client.get_status()
            products_data = client.get_products()
    except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
        st.error(
            f"Không thể kết nối tới FastAPI Backend tại `{api_url}`.\n\n"
            f"Chi tiết lỗi: `{exc}`\n\n"
            "Hãy khởi chạy backend bằng lệnh:\n"
            "`uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`"
        )
        return

    try:
        ready_data = client.get_ready()
        ready_state = bool(ready_data.get("ready", False))
    except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
        ready_state = False
        ready_data = {"ready": False, "status": "not_ready", "reason": str(exc)}

    health = status_data["health"]
    freshness = status_data["freshness"]
    alerts = status_data.get("alerts", [])

    # --- Header Status & Freshness Bar ---
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(
        "Trạng thái API & Readiness",
        "Sẵn sàng (200)" if ready_state and health["package_loaded"] else "Chưa sẵn sàng (503)",
        delta=f"{health.get('package_id') or 'N/A'} v{health.get('package_version') or '-'}",
    )
    c2.metric(
        "Mô hình chính / Dự phòng",
        health.get("primary_model_version") or "N/A",
        delta=f"Backup: {health.get('backup_model_version') or 'N/A'}",
    )
    brent_src = freshness["sources"].get("brent", {})
    fx_src = freshness["sources"].get("fx", {})
    brent_age = brent_src.get("age_days")
    fx_age = fx_src.get("age_days")
    age_note = (
        f"Cảnh báo dữ liệu cũ (Brent: {brent_age}d, FX: {fx_age}d)"
        if freshness.get("any_stale")
        else f"Dữ liệu tươi (Brent: {brent_age}d, FX: {fx_age}d)"
    )
    c3.metric(
        "Độ tươi Brent / USD-VND",
        f"{brent_src.get('latest_date') or 'N/A'} | {fx_src.get('latest_date') or 'N/A'}",
        delta=age_note,
        delta_color="inverse" if freshness.get("any_stale") else "normal",
    )
    log_counts = status_data.get("forecast_log_summary", {})
    c4.metric(
        "Nhật ký dự báo (forecast_log)",
        f"{log_counts.get('total', 0)} bản ghi",
        delta=f"Đã đối soát: {log_counts.get('reconciled', 0)} | Chờ giá: {log_counts.get('pending_actual', 0)}",
    )

    if not ready_state and ready_data.get("reason"):
        st.warning(f"Readiness check cảnh báo: `{ready_data['reason']}`")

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
    products_list = products_data.get("products", [])
    unit_by_product = {p["product_id"]: p.get("unit_code", "VND/liter") for p in products_list}
    available_products = [p["product_id"] for p in products_list]
    preferred_defaults = [
        "gasoline_e5_ron92_ii",
        "diesel_005s_ii",
        "gasoline_e10_ron95_iii",
        "diesel_0001s_v",
    ]
    default_idx = next(
        (available_products.index(p) for p in preferred_defaults if p in available_products),
        0,
    )
    selected_product = st.sidebar.selectbox(
        "Mặt hàng theo dõi",
        options=available_products,
        index=default_idx,
        format_func=lambda pid: f"{PRODUCT_LABELS.get(pid, pid)} ({pid})",
    )
    selected_unit = unit_by_product.get(selected_product, "VND/liter")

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
        with st.spinner("Đang chạy dự báo giá + xác suất BOG + giải thích Q1–Q6..."):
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
                st.sidebar.success(
                    f"Đã tạo dự báo `{fc_resp['batch_id']}` ({fc_resp.get('execution_duration_ms', 0)} ms)!"
                )
            except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
                st.sidebar.error(f"Lỗi khi chạy dự báo: {exc}")

    if st.sidebar.button("🔄 Đối soát với giá điều hành mới nhất", use_container_width=True):
        try:
            rec_res = client.reconcile_actuals()
            st.sidebar.success(
                f"Đã đối soát xong ({rec_res['newly_matched_count']} bản ghi khớp mới)."
            )
        except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
            st.sidebar.error(f"Lỗi đối soát: {exc}")

    # --- Per-Panel Resilient Data Loading ---
    history_data: dict[str, Any] = {}
    history_error: str | None = None
    try:
        history_data = client.get_forecast_history(
            product_id=selected_product, limit=100, official_tail=40
        )
    except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
        history_error = str(exc)

    metrics_data: dict[str, Any] | None = None
    metrics_error: str | None = None
    try:
        metrics_data = client.get_monitoring_metrics(product_id=selected_product)
    except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
        metrics_error = str(exc)

    reconcile_runs: list[dict[str, Any]] = []
    reconcile_error: str | None = None
    try:
        rec_hist = client.get_reconciliation_history(limit=50)
        reconcile_runs = rec_hist.get("runs", [])
    except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
        reconcile_error = str(exc)

    continuous_list: list[dict[str, Any]] = history_data.get("continuous_forecasts", [])
    official_list: list[dict[str, Any]] = history_data.get("official_actuals", [])

    # Historical forecast selector (allows inspecting any logged forecast, not just latest)
    selected_logged: dict[str, Any] | None = None
    if continuous_list:
        options_idx = list(range(len(continuous_list)))
        chosen_idx = st.sidebar.selectbox(
            "Chọn bản ghi dự báo lịch sử để xem chi tiết",
            options=options_idx,
            index=0,
            format_func=lambda i: (
                f"{continuous_list[i]['forecast_id']} | "
                f"{str(continuous_list[i]['forecasted_at_utc'])[:19]} | "
                f"{continuous_list[i]['model_version']}"
            ),
        )
        selected_logged = continuous_list[chosen_idx]

    active_fc: dict[str, Any] | None = None
    sess_fc = st.session_state.get("latest_forecast")
    if (
        sess_fc
        and sess_fc.get("product_id") == selected_product
        and (selected_logged is None or selected_logged.get("forecast_id") == sess_fc.get("forecast_id"))
    ):
        active_fc = sess_fc
    elif selected_logged is not None:
        active_fc = {
            "forecast_id": selected_logged["forecast_id"],
            "product_id": selected_logged["product_id"],
            "horizon": selected_logged.get("horizon", 1),
            "unit_code": selected_logged["unit_code"],
            "target_effective_at_local": selected_logged["target_effective_at_local"],
            "latest_domestic_price": selected_logged["latest_domestic_price"],
            "scenario_no_bog": {
                "predicted_price": selected_logged["scenario_no_bog"],
                "unit_code": selected_logged["unit_code"],
                "model_version": selected_logged["model_version"],
                "model_role": selected_logged["model_role"],
            },
            "scenario_with_bog": {
                "available": selected_logged["scenario_with_bog"] is not None,
                "predicted_price": selected_logged["scenario_with_bog"],
                "assumed_bog_amount": selected_logged["assumed_bog_amount"],
                "scenario_delta": selected_logged["scenario_delta"],
                "unit_code": selected_logged["unit_code"],
                "assumption_note": "Kịch bản minh họa có điều kiện theo trung vị mức chi quỹ BOG lịch sử.",
            },
            "bog_probability": {
                "p_spend": selected_logged["bog_probability"],
                "predicted_label": selected_logged["bog_predicted_label"],
                "calibration_verified": False,
                "provisional_note": "Mô hình BOG ở trạng thái provisional (chưa kiểm chứng calibration độc lập).",
            },
            "explanation": selected_logged.get("explanation"),
        }

    # =========================================================================
    # AREA 2: 2 KỊCH BẢN GIÁ & XÁC SUẤT SỬ DỤNG QUỸ BOG
    # =========================================================================
    st.divider()
    st.subheader(
        f"📊 Khu vực 2 · 2 Kịch bản giá & Xác suất BOG — {PRODUCT_LABELS.get(selected_product, selected_product)}"
    )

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
        unit = s1.get("unit_code", selected_unit)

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
            st.caption(
                f"Mô hình: `{s1['model_version']}` ({s1['model_role']}) · Horizon: `h={active_fc.get('horizon', 1)}`"
            )
            if active_fc.get("used_fallback"):
                fb_reason = active_fc.get("fallback_reason") or "unspecified"
                st.warning(
                    f"⚠️ **Fallback đang hoạt động (`naive_persistence`)** — lý do: `{fb_reason}`. "
                    "Mặt hàng này không sử dụng dự báo SARIMAX đầy đủ."
                )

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

    if history_error:
        st.error(f"Không thể tải lịch sử dự báo từ API: `{history_error}`")
    elif official_list:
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
                y=alt.Y("price:Q", title=f"Giá bán lẻ ({selected_unit})", scale=alt.Scale(zero=False)),
                color=alt.Color("series:N", title="Chuỗi giá"),
                tooltip=["timestamp:T", "series:N", alt.Tooltip("price:Q", format=",.0f")],
            )
            .properties(height=320, title="Đối chiếu Giá điều hành thực tế & Chuỗi dự báo liên tục giữa kỳ")
            .interactive()
        )
        st.altair_chart(price_chart, use_container_width=True)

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
    # AREA 3: KHUNG GIẢI THÍCH XAI (Q1–Q6 HỢP NHẤT)
    # =========================================================================
    st.divider()
    st.subheader("🧠 Khu vực 3 · Khung giải thích XAI (TreeSHAP & Q1–Q6 hợp nhất)")

    expl = active_fc.get("explanation") if active_fc else None
    if expl:
        expl_status = expl.get("status", "available")
        spec_status = expl.get("specification_status", {})
        if expl_status == "unavailable":
            st.warning(
                f"**TreeSHAP không khả dụng cho kỳ dự báo này:** "
                f"{expl.get('unavailable_reason') or 'SHAP attribution unavailable (không bịa giá trị).'}"
            )
        if spec_status:
            st.caption(
                f"Trạng thái đặc tả T33: `{spec_status.get('t33_completion_status')}` · "
                f"Q1–Q5 (Original Spec) + Q6 (`{spec_status.get('q6_spec_source', 'supplementary_specification')}` · "
                f"`{spec_status.get('q6_spec_doc', 'docs/T33_Q6_Specification.md')}`)"
            )

        x_col1, x_col2 = st.columns([1, 1.3])
        with x_col1:
            contribs = expl.get("contributions_vnd", {})
            if contribs:
                contrib_df = pd.DataFrame(
                    [
                        {"Nhóm yếu tố": "Dầu Brent & Brent quy đổi VND", f"Đóng góp ({selected_unit})": contribs.get("brent_and_combined", 0.0)},
                        {"Nhóm yếu tố": "Tỷ giá USD/VND", f"Đóng góp ({selected_unit})": contribs.get("exchange_rate", 0.0)},
                        {"Nhóm yếu tố": "Lịch sử giá bán lẻ (Lag/Rolling)", f"Đóng góp ({selected_unit})": contribs.get("domestic_price_history", 0.0)},
                    ]
                )
                val_col = f"Đóng góp ({selected_unit})"
                shap_chart = (
                    alt.Chart(contrib_df)
                    .mark_bar()
                    .encode(
                        x=alt.X(f"{val_col}:Q"),
                        y=alt.Y("Nhóm yếu tố:N", sort="-x"),
                        color=alt.condition(
                            alt.datum[val_col] >= 0,
                            alt.value("#dc2626"),
                            alt.value("#0d9488"),
                        ),
                        tooltip=["Nhóm yếu tố", alt.Tooltip(f"{val_col}:Q", format="+.2f")],
                    )
                    .properties(height=220, title="Đóng góp SHAP theo nhóm yếu tố (không nhân quả)")
                )
                st.altair_chart(shap_chart, use_container_width=True)
            else:
                st.info("Không có đóng góp TreeSHAP để vẽ biểu đồ cho kỳ dự báo này.")

            top_feats = expl.get("top_features", [])
            if top_feats:
                st.markdown("**Top đặc trưng tác động mạnh nhất:**")
                st.dataframe(pd.DataFrame(top_feats), use_container_width=True, hide_index=True)

        with x_col2:
            answers = expl.get("answers", {})
            for key, label in Q1_Q6_LABELS:
                if key in answers:
                    with st.expander(
                        label,
                        expanded=(key in {"q1_brent_impact", "q5_scenario_difference", "q6_reliability_and_limitations"}),
                    ):
                        st.write(answers[key])
    else:
        st.info("Chạy một lần dự báo ở thanh bên trái để xem chi tiết giải thích SHAP & Q1–Q6.")

    # =========================================================================
    # AREA 4: ĐỐI SOÁT ACTUAL VS FORECAST, METRIC & T42 AUDIT
    # =========================================================================
    st.divider()
    st.subheader("📏 Khu vực 4 · Đối soát Actual vs Forecast, Bảng Metric MAE/RMSE & Kiểm toán T42")

    if metrics_error or metrics_data is None:
        st.error(f"Không thể tải dữ liệu giám sát từ API: `{metrics_error}`")
    else:
        live_mon = metrics_data["live_monitoring"]
        overall = live_mon["overall"]
        retrain = live_mon["retrain_policy"]

        m1, m2, m3, m4 = st.columns(4)
        m1.metric(
            "Live MAE (đã đối soát)",
            f"{overall['mae']:,.2f} {selected_unit}" if overall["mae"] is not None else "Chờ giá thực tế",
        )
        m2.metric(
            "Live RMSE (đã đối soát)",
            f"{overall['rmse']:,.2f} {selected_unit}" if overall["rmse"] is not None else "Chờ giá thực tế",
        )
        m3.metric("Live MAPE", f"{overall['mape']:.2f}%" if overall["mape"] is not None else "N/A")
        m4.metric(
            "Chính sách Retrain (T40)",
            "Đề xuất duyệt Retrain" if retrain["retrain_recommended"] else "Ổn định (Không retrain)",
            delta="Auto-retrain: TẮT (bắt buộc duyệt tay)",
        )

        tab_live, tab_breakdown, tab_rec_hist, tab_audit = st.tabs(
            [
                "📋 Nhật ký dự báo (forecast_log)",
                "📊 Phân rã theo Horizon & Model Version",
                "🕒 Lịch sử đối soát (T41)",
                "✅ Bảng đối soát độc lập M5 (T42)",
            ]
        )
        with tab_live:
            if continuous_list:
                display_cols = [
                    "forecast_id",
                    "forecasted_at_utc",
                    "target_effective_at_local",
                    "horizon",
                    "model_version",
                    "execution_duration_ms",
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

        with tab_breakdown:
            by_h = live_mon.get("by_horizon", {})
            by_m = live_mon.get("by_model_version", {})
            b1, b2 = st.columns(2)
            with b1:
                st.markdown("**Theo Horizon:**")
                if by_h:
                    st.dataframe(
                        pd.DataFrame([{"horizon": k, **v} for k, v in by_h.items()]),
                        use_container_width=True,
                        hide_index=True,
                    )
                else:
                    st.info("Chưa có dữ liệu đã đối soát theo horizon.")
            with b2:
                st.markdown("**Theo Model Version:**")
                if by_m:
                    st.dataframe(
                        pd.DataFrame([{"model_version": k, **v} for k, v in by_m.items()]),
                        use_container_width=True,
                        hide_index=True,
                    )
                else:
                    st.info("Chưa có dữ liệu đã đối soát theo model version.")

        with tab_rec_hist:
            if reconcile_error:
                st.error(f"Không thể tải lịch sử đối soát: `{reconcile_error}`")
            elif reconcile_runs:
                st.dataframe(pd.DataFrame(reconcile_runs), use_container_width=True, hide_index=True)
            else:
                st.info("Chưa có lần chạy đối soát giá thực tế nào được ghi nhận.")

        with tab_audit:
            audit = metrics_data.get("independent_audit_t42", {})
            audit_summary = audit.get("summary")
            if audit_summary:
                st.success(
                    f"Trạng thái kiểm toán độc lập T42: **{audit_summary['overall_status']}** · "
                    f"Pooled: {audit_summary['price_reconciliation']['matched_rows']}/{audit_summary['price_reconciliation']['total_rows_checked']} MATCH · "
                    f"Per-fold: {audit_summary.get('per_fold_reconciliation', {}).get('matched_rows', 'N/A')}/{audit_summary.get('per_fold_reconciliation', {}).get('total_rows_checked', 'N/A')} · "
                    f"Per-product: {audit_summary.get('per_product_reconciliation', {}).get('matched_rows', 'N/A')}/{audit_summary.get('per_product_reconciliation', {}).get('total_rows_checked', 'N/A')} · "
                    f"BOG: {audit_summary['bog_reconciliation']['matched_rows']}/{audit_summary['bog_reconciliation']['total_rows_checked']} MATCH."
                )
                price_audit_rows = audit.get("price_metrics", [])
                if price_audit_rows:
                    st.dataframe(pd.DataFrame(price_audit_rows), use_container_width=True, hide_index=True)
            else:
                st.warning("Chưa tìm thấy báo cáo T42 (`reports/t42/reconciliation_summary.json`).")


if __name__ == "__main__":
    main()
