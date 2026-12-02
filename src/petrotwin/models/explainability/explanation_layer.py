"""Automated SHAP explanation layer and chart generation for PetroTwin M4 T33."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import spearmanr


def compute_fold_rank_stability(importance_per_fold: pd.DataFrame) -> dict[str, Any]:
    """Compute pairwise Spearman rank correlation of feature SHAP importances across folds."""
    if importance_per_fold.empty or "fold_id" not in importance_per_fold.columns:
        return {"n_folds": 0, "n_pairs": 0, "mean_spearman_rho": None, "min_spearman_rho": None}

    sub = importance_per_fold
    if "mode" in sub.columns and (sub["mode"] == "expanding").any():
        sub = sub[sub["mode"] == "expanding"]

    val_col = "mean_absolute_shap" if "mean_absolute_shap" in sub.columns else "mean_abs_shap"
    fold_tables = [grp for _, grp in sub.groupby("fold_id", sort=True)]
    if len(fold_tables) < 2:
        return {"n_folds": len(fold_tables), "n_pairs": 0, "mean_spearman_rho": None, "min_spearman_rho": None}

    common_feats = sorted(set.intersection(*(set(df["feature_name"]) for df in fold_tables)))
    if len(common_feats) < 2:
        return {"n_folds": len(fold_tables), "n_pairs": 0, "mean_spearman_rho": None, "min_spearman_rho": None}

    vecs = [
        df.set_index("feature_name").loc[common_feats, val_col].to_numpy(dtype=float)
        for df in fold_tables
    ]
    rhos: list[float] = []
    for i in range(len(vecs)):
        for j in range(i + 1, len(vecs)):
            rho = float(spearmanr(vecs[i], vecs[j]).statistic)
            if np.isfinite(rho):
                rhos.append(rho)
    if not rhos:
        return {"n_folds": len(fold_tables), "n_pairs": 0, "mean_spearman_rho": None, "min_spearman_rho": None}

    return {
        "n_folds": len(fold_tables),
        "n_pairs": len(rhos),
        "mean_spearman_rho": round(float(np.mean(rhos)), 4),
        "min_spearman_rho": round(float(np.min(rhos)), 4),
        "max_spearman_rho": round(float(np.max(rhos)), 4),
    }


def build_automated_explanation(
    *,
    local_row: pd.Series,
    feature_rows: pd.DataFrame,
    bog_row: pd.Series | None = None,
    scenario_row: pd.Series | None = None,
    stability: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build associative (non-causal) explanation for one forecast event.

    Answers the 5 explicitly specified categories in the task description and
    transparently records the 6th question as unresolved/not verified when no
    original specification document defines it.
    """
    group_totals: dict[str, float] = {
        "brent": 0.0,
        "exchange_rate": 0.0,
        "domestic_price_history": 0.0,
        "combined_market": 0.0,
        "product_identity": 0.0,
    }
    top_feature_by_group: dict[str, tuple[str, float]] = {}

    for row in feature_rows.itertuples(index=False):
        grp = str(row.feature_group)
        sv = float(row.shap_value)
        fname = str(row.feature_name)
        if grp in group_totals:
            group_totals[grp] += sv
            prev = top_feature_by_group.get(grp)
            if prev is None or abs(sv) > abs(prev[1]):
                top_feature_by_group[grp] = (fname, sv)

    brent_total = round(group_totals["brent"] + group_totals["combined_market"], 2)
    fx_total = round(group_totals["exchange_rate"], 2)
    hist_total = round(group_totals["domestic_price_history"], 2)

    brent_top = top_feature_by_group.get("brent") or top_feature_by_group.get("combined_market") or ("brent_usd_per_barrel", 0.0)
    fx_top = top_feature_by_group.get("exchange_rate", ("usd_vnd_rate", 0.0))
    hist_top = top_feature_by_group.get("domestic_price_history", ("price_value_lag_1", 0.0))

    if bog_row is not None and pd.notna(bog_row.get("p_spend")):
        p_spend = float(bog_row["p_spend"])
        bog_answer = (
            f"Mô hình phân loại BOG ước lượng xác suất chi quỹ P(SPEND) = {p_spend * 100:.1f}% "
            "(lưu ý: mô hình BOG hiện ở trạng thái provisional do validation 2024–2025 không có mẫu SPEND "
            "và calibration chưa được kiểm chứng độc lập; không khẳng định quyết định điều hành của Liên Bộ)."
        )
    else:
        p_spend = None
        bog_answer = (
            "Không có bản ghi xác suất BOG đi kèm cho kỳ dự báo này "
            "(lưu ý: BOG không phải biến đầu vào trực tiếp trong mô hình giá XGBoost)."
        )

    if scenario_row is not None and pd.notna(scenario_row.get("with_bog_price")):
        s1 = float(scenario_row["no_bog_price"])
        s2 = float(scenario_row["with_bog_price"])
        delta = float(scenario_row["scenario_delta"])
        assumed = float(scenario_row["assumed_bog_amount"])
        scenario_answer = (
            f"Kịch bản 1 (Không chi BOG tham chiếu) = {s1:,.1f} VND/lít; "
            f"Kịch bản 2 (Có chi BOG giả định {assumed:,.1f} VND/lít) = {s2:,.1f} VND/lít; "
            f"chênh lệch = {delta:+,.1f} VND/lít (kịch bản minh họa có điều kiện, chưa xác minh công thức giá cơ sở)."
        )
    else:
        s1 = float(local_row["y_pred"])
        s2 = None
        delta = None
        scenario_answer = (
            f"Giá dự báo tham chiếu (Không BOG) = {s1:,.1f} VND/lít; "
            "Kịch bản 2 (Có BOG) chưa khả dụng do thiếu lịch sử chi quỹ đủ mẫu cho sản phẩm này."
        )

    rho = stability.get("mean_spearman_rho") if stability else None
    stability_note = (
        f"Độ ổn định xếp hạng SHAP giữa các fold expanding: Spearman trung bình = {rho}."
        if rho is not None
        else "Độ ổn định SHAP theo fold được lưu trong importance_per_fold.csv."
    )

    return {
        "product_id": str(local_row["product_id"]),
        "effective_at_local": str(local_row["effective_at_local"]),
        "y_pred": float(local_row["y_pred"]),
        "base_value": float(local_row["base_value"]),
        "causal_interpretation": False,
        "contributions_vnd": {
            "brent_and_combined": brent_total,
            "exchange_rate": fx_total,
            "domestic_price_history": hist_total,
        },
        "p_spend": p_spend,
        "scenario_1_no_bog_price": s1,
        "scenario_2_with_bog_price": s2,
        "scenario_delta_vnd": delta,
        "stability_summary": stability or {},
        "specification_status": {
            "verified_questions": [
                "q1_brent_impact",
                "q2_usd_vnd_impact",
                "q3_historical_price_impact",
                "q4_bog_usage_reason",
                "q5_scenario_difference",
            ],
            "unresolved_questions": [
                "q6_unresolved_specification",
            ],
            "verified_count": 5,
            "unresolved_count": 1,
            "t33_completion_status": "PARTIALLY_COMPLETE_BLOCKED",
        },
        "answers": {
            "q1_brent_impact": (
                f"Nhóm đặc trưng Brent (và Brent quy đổi VND) gắn liền với mức đóng góp mô hình "
                f"{brent_total:+.2f} VND/lít (biến nổi bật: {brent_top[0]} = {brent_top[1]:+.2f} VND/lít). "
                "Lưu ý: SHAP phản ánh đóng góp dự báo trong mô hình, không chứng minh quan hệ nhân quả."
            ),
            "q2_usd_vnd_impact": (
                f"Nhóm tỷ giá USD/VND gắn liền với mức đóng góp mô hình {fx_total:+.2f} VND/lít "
                f"(biến nổi bật: {fx_top[0]} = {fx_top[1]:+.2f} VND/lít)."
            ),
            "q3_historical_price_impact": (
                f"Nhóm lịch sử giá bán lẻ (lag/rolling) gắn liền với mức đóng góp mô hình {hist_total:+.2f} VND/lít "
                f"(biến nổi bật: {hist_top[0]} = {hist_top[1]:+.2f} VND/lít)."
            ),
            "q4_bog_usage_reason": bog_answer,
            "q5_scenario_difference": scenario_answer,
            "q6_unresolved_specification": (
                "NOT VERIFIED — Tài liệu đặc tả gốc của dự án không định nghĩa tường minh câu hỏi thứ 6 "
                "(bảng yêu cầu chỉ liệt kê 5 nhóm: Brent, USD/VND, lịch sử giá, lý do dùng BOG, chênh lệch 2 kịch bản). "
                f"Bổ sung ghi chú kiểm soát: {stability_note}"
            ),
        },
    }


def generate_shap_charts(
    *,
    global_importance: pd.DataFrame,
    group_importance: pd.DataFrame,
    local_sample_features: pd.DataFrame | None,
    output_dir: str | Path = "reports/figures/t33",
) -> dict[str, str]:
    """Generate publication-quality SHAP charts from actual benchmark outputs."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    saved: dict[str, str] = {}

    # 1. Global top-12 feature importance
    gi = global_importance
    if "mode" in gi.columns and (gi["mode"] == "expanding").any():
        gi = gi[gi["mode"] == "expanding"]
    val_col = "mean_absolute_shap" if "mean_absolute_shap" in gi.columns else "mean_abs_shap"
    top12 = gi.sort_values(val_col, ascending=False).head(12).iloc[::-1]
    fig, ax = plt.subplots(figsize=(9.5, 5.2))
    ax.barh(top12["feature_name"], top12[val_col], color="#2563eb", alpha=0.9)
    ax.set_title("PetroTwin T33 — Global TreeSHAP Importance (Top 12 Features, Expanding)", fontsize=11, fontweight="bold")
    ax.set_xlabel("Mean |SHAP value| (VND/liter — model attribution, non-causal)")
    ax.grid(axis="x", linestyle="--", alpha=0.4)
    fig.tight_layout()
    p1 = out / "shap_global_importance.png"
    fig.savefig(p1, dpi=140)
    plt.close(fig)
    saved["global_importance_chart"] = p1.as_posix()

    # 2. Feature group importance
    grp = group_importance
    if "mode" in grp.columns and (grp["mode"] == "expanding").any():
        grp = grp[grp["mode"] == "expanding"]
    for candidate in (
        "mean_abs_group_shap",
        "mean_absolute_signed_group_sum",
        "mean_abs_shap",
        "mean_absolute_shap",
    ):
        if candidate in grp.columns:
            gcol = candidate
            break
    else:
        raise KeyError(f"No recognized group SHAP column in {list(grp.columns)}")
    grp_sorted = grp.sort_values(gcol, ascending=True)
    fig, ax = plt.subplots(figsize=(8.5, 4.2))
    ax.barh(grp_sorted["feature_group"], grp_sorted[gcol], color="#0d9488", alpha=0.9)
    ax.set_title("PetroTwin T33 — TreeSHAP Attribution by Feature Group (Expanding)", fontsize=11, fontweight="bold")
    ax.set_xlabel("Mean |Group SHAP sum| (VND/liter — model attribution, non-causal)")
    ax.grid(axis="x", linestyle="--", alpha=0.4)
    fig.tight_layout()
    p2 = out / "shap_group_importance.png"
    fig.savefig(p2, dpi=140)
    plt.close(fig)
    saved["group_importance_chart"] = p2.as_posix()

    # 3. Local explanation bar chart for sample forecast event
    if local_sample_features is not None and not local_sample_features.empty:
        loc_top = (
            local_sample_features.assign(_abs=local_sample_features["shap_value"].abs())
            .sort_values("_abs", ascending=False)
            .head(10)
            .iloc[::-1]
        )
        colors = ["#dc2626" if v > 0 else "#16a34a" for v in loc_top["shap_value"]]
        fig, ax = plt.subplots(figsize=(9.0, 4.8))
        ax.barh(loc_top["feature_name"], loc_top["shap_value"], color=colors, alpha=0.9)
        ax.axvline(0.0, color="#334155", linewidth=0.9)
        ax.set_title("PetroTwin T33 — Local TreeSHAP Attribution (Sample Forecast Event)", fontsize=11, fontweight="bold")
        ax.set_xlabel("Signed SHAP value (VND/liter — model attribution, non-causal)")
        ax.grid(axis="x", linestyle="--", alpha=0.4)
        fig.tight_layout()
        p3 = out / "shap_local_sample.png"
        fig.savefig(p3, dpi=140)
        plt.close(fig)
        saved["local_sample_chart"] = p3.as_posix()

    return saved
