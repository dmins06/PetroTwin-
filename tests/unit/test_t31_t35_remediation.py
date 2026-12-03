"""Unit and integration tests covering T31-T35 audit remediation requirements."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from petrotwin.evaluation.model_benchmark import (
    file_sha256 as benchmark_sha256,
)
from petrotwin.evaluation.model_benchmark import (
    load_development_data,
)
from petrotwin.evaluation.splits import iter_validation_splits
from petrotwin.models.bog import BOGScenarioEstimator
from petrotwin.models.explainability.explanation_layer import (
    build_automated_explanation,
    compute_fold_rank_stability,
    generate_shap_charts,
)
from petrotwin.models.packaging.builder import (
    build_synthetic_forecast_event,
    load_training_data,
)
from petrotwin.models.packaging.inference import PackageInference
from petrotwin.models.packaging.loader import load_model_package
from petrotwin.models.packaging.manifest import (
    file_sha256 as manifest_sha256,
)
from petrotwin.models.packaging.manifest import (
    load_config as load_package_config,
)
from petrotwin.models.packaging.verification import build_synthetic_bog_features
from petrotwin.scenarios.bog_what_if import BOGWhatIfEngine

# ---------------------------------------------------------------------------
# Phase 1: OS-independent hashing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("hash_fn", [benchmark_sha256, manifest_sha256])
def test_text_file_sha256_is_os_independent(tmp_path: Path, hash_fn):
    lf_file = tmp_path / "sample.yaml"
    crlf_file = tmp_path / "sample_crlf.yaml"
    changed_file = tmp_path / "sample_changed.yaml"

    lf_file.write_bytes(b"key: value\nlist:\n  - a\n  - b\n")
    crlf_file.write_bytes(b"key: value\r\nlist:\r\n  - a\r\n  - b\r\n")
    changed_file.write_bytes(b"key: value2\nlist:\n  - a\n  - b\n")

    assert hash_fn(lf_file) == hash_fn(crlf_file)
    assert hash_fn(lf_file) != hash_fn(changed_file)


@pytest.mark.parametrize("hash_fn", [benchmark_sha256, manifest_sha256])
def test_binary_file_sha256_preserves_exact_bytes(tmp_path: Path, hash_fn):
    b1 = tmp_path / "artifact1.joblib"
    b2 = tmp_path / "artifact2.joblib"
    b1.write_bytes(b"\x80\x04\r\n\x00binary")
    b2.write_bytes(b"\x80\x04\n\x00binary")

    assert hash_fn(b1) != hash_fn(b2)


# ---------------------------------------------------------------------------
# T31 & T32: Overfitting control + strict final_test 2026 exclusion (data flow & metadata)
# ---------------------------------------------------------------------------


def test_t31_overfitting_control_columns_and_posix_paths():
    history = pd.read_csv("reports/t31/trial_history.csv")
    folds = pd.read_csv("reports/t31/trial_fold_metrics.csv")

    for col in ("train_mae", "train_rmse", "val_train_mae_gap", "overfit_ratio"):
        assert col in history.columns
        assert col in folds.columns

    valid_hist = history.dropna(subset=["train_mae", "mae"])
    assert not valid_hist.empty
    assert (valid_hist["train_mae"] >= 0).all()
    assert (valid_hist["overfit_ratio"] > 0).all()

    meta = json.loads(Path("reports/t31/metadata.json").read_text(encoding="utf-8"))
    for family_meta in meta.get("models", {}).values():
        best_cfg = family_meta.get("best_config", "")
        assert "\\" not in best_cfg


def test_t31_and_t32_final_test_strictly_excluded_in_data_flow_and_metadata():
    # 1. Metadata locks
    t31_meta = json.loads(Path("reports/t31/metadata.json").read_text(encoding="utf-8"))
    t32_meta = json.loads(Path("reports/t32/metadata.json").read_text(encoding="utf-8"))
    t32_decision = json.loads(
        Path("reports/t32/selection_decision.json").read_text(encoding="utf-8")
    )

    assert t31_meta["dataset_metadata"]["development_rows"] == 1148
    assert pd.Timestamp(t31_meta["dataset_metadata"]["development_end"]).year < 2026
    assert t31_meta["final_test_locked"] is True
    assert t32_meta["final_test_locked"] is True
    assert t32_decision["final_test_locked"] is True
    assert t32_decision["independent_test_evaluated"] is False

    # 2. Persisted OOF prediction data flow (zero 2026 timestamps)
    for csv_path in (
        Path("reports/t31/selected_oof_predictions.csv"),
        Path("reports/t32/comparison_oof_predictions.csv"),
    ):
        oof = pd.read_csv(csv_path)
        assert not oof.empty
        for col in ("effective_at_local", "forecast_origin_local"):
            ts = pd.to_datetime(oof[col], utc=True).dt.tz_convert("Asia/Ho_Chi_Minh")
            assert ts.dt.year.lt(2026).all(), f"2026 leakage found in {csv_path}:{col}"

    # 3. Live development loader & walk-forward split data flow
    dev_df, _ = load_development_data(Path("data/processed"), "28b22922e761cb08a8d8")
    dev_times = pd.to_datetime(dev_df["effective_at_local"], utc=True).dt.tz_convert(
        "Asia/Ho_Chi_Minh"
    )
    assert len(dev_df) == 1148
    assert dev_times.dt.year.lt(2026).all()

    for mode in ("expanding", "rolling"):
        splits = list(
            iter_validation_splits(
                dev_df,
                config_path="configs/validation.yaml",
                mode=mode,
            )
        )
        assert len(splits) == 4
        for fold in splits:
            train_t = pd.to_datetime(
                fold.train_df["effective_at_local"], utc=True
            ).dt.tz_convert("Asia/Ho_Chi_Minh")
            eval_t = pd.to_datetime(
                fold.eval_df["effective_at_local"], utc=True
            ).dt.tz_convert("Asia/Ho_Chi_Minh")
            assert train_t.dt.year.lt(2026).all()
            assert eval_t.dt.year.lt(2026).all()
            assert train_t.max() < eval_t.min()


# ---------------------------------------------------------------------------
# T33: Explicitly distinguish 5 verified answers vs 1 unresolved Q6 (PARTIAL/BLOCKED)
# ---------------------------------------------------------------------------


def test_t33_distinguishes_verified_answers_from_unresolved_q6(tmp_path: Path):
    per_fold = pd.DataFrame(
        {
            "mode": ["expanding"] * 6,
            "fold_id": ["f1", "f1", "f1", "f2", "f2", "f2"],
            "feature_name": ["a", "b", "c", "a", "b", "c"],
            "mean_abs_shap": [100.0, 50.0, 10.0, 95.0, 40.0, 12.0],
        }
    )
    stability = compute_fold_rank_stability(per_fold)
    assert stability["n_folds"] == 2
    assert stability["n_pairs"] == 1
    assert stability["mean_spearman_rho"] == pytest.approx(1.0)

    local_row = pd.Series(
        {
            "product_id": "gasoline_ron95_iii",
            "effective_at_local": "2025-12-18T15:00:00+07:00",
            "y_pred": 20500.0,
            "base_value": 20000.0,
        }
    )
    feat_rows = pd.DataFrame(
        {
            "feature_name": ["brent_rolling_mean_7d", "usd_vnd_rate", "price_value_lag_1"],
            "feature_group": ["brent", "exchange_rate", "domestic_price_history"],
            "shap_value": [320.0, -45.0, 225.0],
        }
    )
    expl = build_automated_explanation(
        local_row=local_row,
        feature_rows=feat_rows,
        stability=stability,
    )
    assert expl["causal_interpretation"] is False

    # Strict separation between original Q1-Q5 and supplementary Q6
    status = expl["specification_status"]
    assert status["verified_count"] == 6
    assert status["unresolved_count"] == 0
    assert status["q6_spec_source"] == "supplementary_specification"
    assert status["q6_spec_doc"] == "docs/T33_Q6_Specification.md"
    assert status["t33_completion_status"] == "DONE_WITH_SUPPLEMENTARY_Q6"
    assert status["unresolved_questions"] == []
    assert status["supplementary_questions"] == ["q6_reliability_and_limitations"]

    answers = expl["answers"]
    for verified_key in status["verified_questions"]:
        text = answers[verified_key]
        assert isinstance(text, str) and len(text) > 20
        assert "NOT VERIFIED" not in text

    assert "q6_reliability_and_limitations" in answers
    assert "calibration_verified=False" in answers["q6_reliability_and_limitations"]

    # Charts generation
    gi = pd.DataFrame(
        {
            "mode": ["expanding"] * 3,
            "feature_name": ["a", "b", "c"],
            "mean_abs_shap": [100.0, 50.0, 10.0],
        }
    )
    grp = pd.DataFrame(
        {
            "mode": ["expanding"] * 3,
            "feature_group": ["brent", "exchange_rate", "domestic_price_history"],
            "mean_abs_group_shap": [120.0, 30.0, 90.0],
        }
    )
    charts = generate_shap_charts(
        global_importance=gi,
        group_importance=grp,
        local_sample_features=feat_rows,
        output_dir=tmp_path / "charts",
    )
    assert len(charts) == 3
    for chart_path in charts.values():
        p = Path(chart_path)
        assert p.is_file() and p.stat().st_size > 1000


# ---------------------------------------------------------------------------
# T34: Calibration grid unit + real pipeline integration & anti-leakage guard
# ---------------------------------------------------------------------------


def test_t34_bog_calibration_grid_bounds_unit():
    estimator = BOGScenarioEstimator("configs/bog.yaml")
    train_df = pd.DataFrame(
        {
            "product_id": ["gasoline_ron95_iii"] * 5,
            "effective_at_local": pd.date_range(
                "2022-01-01", periods=5, freq="10D", tz="Asia/Ho_Chi_Minh"
            ),
            "unit_code": ["VND/liter"] * 5,
            "stabilization_fund_subsidy": [True] * 5,
            "stabilization_fund_subsidy_amount": [300.0, 300.0, 400.0, 200.0, 300.0],
            "stabilization_fund_subsidy_unit": ["VND/liter"] * 5,
        }
    )
    estimator.fit(train_df)
    engine = BOGWhatIfEngine(estimator)

    market_df = pd.DataFrame(
        {
            "product_id": ["gasoline_ron95_iii"],
            "effective_at_local": ["2025-12-18T15:00:00+07:00"],
            "forecast_origin_local": ["2025-12-18T14:59:59+07:00"],
            "unit_code": ["VND/liter"],
            "model_name": ["sarimax_tuned"],
            "model_version": ["sarimax-t31-tuned-v1"],
            "scenario_id": ["brent_0_fx_0"],
            "y_pred": [21000.0],
            "baseline_y_pred": [21000.0],
            "sensitivity_valid": [True],
            "used_fallback": [False],
        }
    )
    grid = engine.run_calibration_grid(
        market_df,
        spend_levels=(0.0, 300.0, 500.0),
        contribute_levels=(300.0,),
    )
    assert len(grid) == 4
    assert not grid["causal_interpretation"].any()
    assert grid["scenario_only"].eq(True).all()
    assert set(grid["bog_action"]) == {"NO_SPEND", "SPEND", "CONTRIBUTE"}

    spend_300 = grid.loc[grid["calibration_level_id"] == "spend_300_vnd"].iloc[0]
    assert spend_300["bog_adjusted_price"] == pytest.approx(20700.0)
    contrib_300 = grid.loc[grid["calibration_level_id"] == "contribute_300_vnd"].iloc[0]
    assert contrib_300["bog_adjusted_price"] == pytest.approx(21300.0)

    with pytest.raises(ValueError):
        engine.run_calibration_grid(market_df, spend_levels=(-100.0,))

    with pytest.raises(ValueError):
        engine.run_calibration_grid(market_df, contribute_levels=(-50.0,))


def test_t34_calibration_grid_real_pipeline_and_no_validation_leakage():
    # 1. Verify persisted calibration grid provenance & structure from real T34 run
    persisted = pd.read_csv("reports/t34/bog_calibration_grid.csv")
    assert not persisted.empty
    assert persisted["dataset_run_id"].eq("28b22922e761cb08a8d8").all()
    assert persisted["mode"].eq("expanding").all()
    assert persisted["model_name"].eq("sarimax_tuned").all()
    assert persisted["scenario_only"].eq(True).all()
    assert persisted["causal_interpretation"].eq(False).all()
    grid_times = pd.to_datetime(persisted["effective_at_local"], utc=True).dt.tz_convert(
        "Asia/Ho_Chi_Minh"
    )
    assert grid_times.dt.year.lt(2026).all()
    assert persisted["calibration_level_id"].nunique() == 6

    # 2. Re-run on real expanding_fold_1 using fold.train_df only -> matches persisted
    dev_df, _ = load_development_data(Path("data/processed"), "28b22922e761cb08a8d8")
    fold_1 = next(
        iter_validation_splits(
            dev_df,
            config_path="configs/validation.yaml",
            mode="expanding",
        )
    )
    market_preds = pd.read_csv("reports/t34/market_predictions.csv")
    fold_1_base = market_preds.loc[
        market_preds["mode"].eq("expanding")
        & market_preds["fold_id"].eq(fold_1.fold_id)
        & market_preds["model_name"].eq("sarimax_tuned")
        & market_preds["is_baseline"]
    ].copy()
    assert not fold_1_base.empty

    clean_est = BOGScenarioEstimator("configs/bog.yaml")
    clean_est.fit(fold_1.train_df)
    clean_grid = BOGWhatIfEngine(clean_est).run_calibration_grid(
        fold_1_base,
        spend_levels=(0.0, 150.0, 300.0, 500.0, 700.0),
        contribute_levels=(300.0,),
    )
    persisted_f1 = persisted.loc[persisted["fold_id"].eq(fold_1.fold_id)]
    assert len(clean_grid) == len(persisted_f1)
    np.testing.assert_allclose(
        clean_grid.sort_values(["product_id", "effective_at_local", "calibration_level_id"])[
            "bog_adjusted_price"
        ].to_numpy(dtype=float),
        persisted_f1.sort_values(["product_id", "effective_at_local", "calibration_level_id"])[
            "bog_adjusted_price"
        ].to_numpy(dtype=float),
        atol=1e-6,
    )

    # 3. Leakage check: fitting BOG estimator on train+eval MUST be rejected by engine
    leaked_est = BOGScenarioEstimator("configs/bog.yaml")
    leaked_est.fit(pd.concat([fold_1.train_df, fold_1.eval_df], ignore_index=True))
    with pytest.raises(ValueError, match="precedes BOG training cutoff"):
        BOGWhatIfEngine(leaked_est).run_calibration_grid(fold_1_base)


# ---------------------------------------------------------------------------
# End-to-End Integration: PackageInference + BOG + TreeSHAP + Explanation Layer
# ---------------------------------------------------------------------------


def test_end_to_end_package_inference_bog_shap_explanation_integration():
    pkg_dir = Path("artifacts/models/petrotwin-m4-v1")
    assert pkg_dir.is_dir(), "T35 model package must be built and verified before integration test."

    config = load_package_config()
    history, _ = load_training_data(config)
    event = build_synthetic_forecast_event(config, history)

    loaded = load_model_package(pkg_dir, trusted=True)
    inference = PackageInference(loaded)

    # 1. Price forecasts (primary SARIMAX + backup XGBoost)
    primary_preds = inference.predict_price(event, role="primary")
    backup_preds = inference.predict_price(event, role="backup")
    assert len(primary_preds) == len(event)
    assert len(backup_preds) == len(event)
    assert (primary_preds["y_pred"] > 0).all()
    assert (backup_preds["y_pred"] > 0).all()

    # 2. BOG probability + dual scenarios
    bog_feats = build_synthetic_bog_features(config, history, event)
    bog_probs = inference.predict_bog_probability(bog_feats)
    merged_forecasts = primary_preds[
        ["product_id", "effective_at_local", "forecast_origin_local", "unit_code", "y_pred"]
    ].merge(
        bog_probs[["product_id", "effective_at_local", "p_spend"]],
        on=["product_id", "effective_at_local"],
        how="inner",
        validate="one_to_one",
    )
    bog_scenarios = inference.predict_bog_scenario(merged_forecasts)
    assert len(bog_scenarios) == len(event)

    # 3. TreeSHAP explanation via package inference
    local_shap, feat_shap = inference.explain_price(event)
    assert len(local_shap) == len(event)
    assert not feat_shap.empty
    assert local_shap["additivity_error"].abs().max() <= 0.1

    # 4. Feed combined outputs into automated explanation layer with real T33 fold stability
    stability = json.loads(
        Path("reports/t33/fold_rank_stability.json").read_text(encoding="utf-8")
    )
    first_product = str(local_shap.iloc[0]["product_id"])
    local_row = local_shap.loc[local_shap["product_id"].eq(first_product)].iloc[0]
    feat_rows = feat_shap.loc[feat_shap["product_id"].eq(first_product)]
    bog_row = bog_probs.loc[bog_probs["product_id"].eq(first_product)].iloc[0]
    scen_row = bog_scenarios.loc[bog_scenarios["product_id"].eq(first_product)].iloc[0]

    explanation = build_automated_explanation(
        local_row=local_row,
        feature_rows=feat_rows,
        bog_row=bog_row,
        scenario_row=scen_row,
        stability=stability,
    )
    assert explanation["product_id"] == first_product
    assert explanation["causal_interpretation"] is False
    assert explanation["p_spend"] == pytest.approx(float(bog_row["p_spend"]))
    if pd.notna(scen_row["with_bog_price"]):
        assert explanation["scenario_2_with_bog_price"] == pytest.approx(
            float(scen_row["with_bog_price"])
        )
        assert explanation["scenario_delta_vnd"] == pytest.approx(
            float(scen_row["scenario_delta"])
        )
    assert explanation["specification_status"]["verified_count"] == 6
    assert explanation["specification_status"]["unresolved_count"] == 0
    assert (
        explanation["specification_status"]["q6_spec_source"]
        == "supplementary_specification"
    )
    assert explanation["specification_status"]["t33_completion_status"] == (
        "DONE_WITH_SUPPLEMENTARY_Q6"
    )
    assert "q6_reliability_and_limitations" in explanation["answers"]
