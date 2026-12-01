
"""Tests for PetroTwin T31 hyperparameter tuning."""

import json
from pathlib import Path

import numpy as np
import optuna
import pandas as pd
import pytest
import yaml

from petrotwin.models.tuning.search import (
    apply_metric_scope,
    build_candidate_config,
    generate_sarimax_candidates,
    suggest_xgboost_parameters,
    load_config,
)
from petrotwin.evaluation.model_benchmark import (
    file_sha256,
)


REPORT_DIR = Path("reports/t31")


@pytest.fixture
def tuning_config():
    return load_config("configs/tuning.yaml")


@pytest.fixture
def trial_history():
    return pd.read_csv(
        REPORT_DIR / "trial_history.csv"
    )


@pytest.fixture
def selected_predictions():
    return pd.read_csv(
        REPORT_DIR / "selected_oof_predictions.csv"
    )


@pytest.fixture
def best_summary():
    return pd.read_csv(
        REPORT_DIR / "best_models_summary.csv"
    )


def test_final_test_locked(tuning_config):
    assert tuning_config["validation"]["final_test_locked"]


def test_primary_metric(tuning_config):
    assert (
        tuning_config["validation"]["primary_metric"]
        == "mae"
    )


def test_sarimax_candidate_count(tuning_config):
    candidates = list(
        generate_sarimax_candidates(
            tuning_config["sarimax"]
        )
    )

    assert len(candidates) == 8


def test_sarimax_candidates_unique(tuning_config):
    candidates = list(
        generate_sarimax_candidates(
            tuning_config["sarimax"]
        )
    )

    keys = {
        json.dumps(item, sort_keys=True)
        for item in candidates
    }

    assert len(keys) == len(candidates)


def test_candidate_config_does_not_modify_base():
    base = {
        "model_version": "original",
        "model": {
            "order": [1, 1, 1],
            "maxiter": 200,
        },
    }

    candidate = build_candidate_config(
        base,
        {"order": [2, 1, 0]},
        "candidate",
    )

    assert base["model"]["order"] == [1, 1, 1]
    assert base["model_version"] == "original"

    assert candidate["model"]["order"] == [2, 1, 0]
    assert candidate["model"]["maxiter"] == 200
    assert candidate["model_version"] == "candidate"


def test_xgboost_parameter_sampling(tuning_config):
    study = optuna.create_study(
        sampler=optuna.samplers.RandomSampler(
            seed=42
        )
    )

    trial = study.ask()

    space = tuning_config["xgboost"]["search_space"]

    parameters = suggest_xgboost_parameters(
        trial,
        space,
    )

    assert set(parameters) == set(space)

    for name, specification in space.items():
        value = parameters[name]

        if specification["type"] == "categorical":
            assert value in specification["choices"]
        else:
            assert (
                specification["low"]
                <= value
                <= specification["high"]
            )


def test_metric_scope_excludes_fuel_oil():
    data = pd.DataFrame({
        "product_id": [
            "gasoline_ron95_iii",
            "fuel_oil_35s",
        ],
        "y_pred": [20000, 15000],
    })

    result = apply_metric_scope(
        data,
        "excluding_fuel_oil",
    )

    assert len(result) == 1
    assert "fuel_oil_35s" not in result["product_id"].values
    assert len(data) == 2


def test_metric_scope_t25_compatible():
    data = pd.DataFrame({
        "product_id": [
            "gasoline_ron95_iii",
            "fuel_oil_35s",
        ]
    })

    result = apply_metric_scope(
        data,
        "t25_compatible",
    )

    assert len(result) == 2


def test_invalid_metric_scope_rejected():
    data = pd.DataFrame({
        "product_id": ["gasoline_ron95_iii"]
    })

    with pytest.raises(ValueError):
        apply_metric_scope(data, "invalid_scope")


def test_all_candidates_completed(trial_history):
    assert len(trial_history) == 23

    counts = (
        trial_history.groupby("model_name")
        .size()
        .to_dict()
    )

    assert counts == {
        "sarimax": 8,
        "xgboost": 15,
    }

    assert trial_history["status"].eq(
        "completed"
    ).all()

    assert trial_history["candidate_id"].is_unique


def test_default_candidates_included(trial_history):
    candidates = set(
        trial_history["candidate_id"]
    )

    assert "sarimax_default" in candidates
    assert "xgboost_default" in candidates


def test_candidate_metrics_valid(trial_history):
    assert np.isfinite(
        trial_history["mae"]
    ).all()

    assert np.isfinite(
        trial_history["rmse"]
    ).all()

    assert trial_history["mae"].ge(0).all()
    assert trial_history["rmse"].ge(0).all()

    assert trial_history["valid_n"].eq(515).all()
    assert trial_history["prediction_n"].eq(516).all()

    assert trial_history["fallback_rate"].between(
        0, 1
    ).all()


def test_best_candidates_have_minimum_mae(
    trial_history,
    best_summary,
):
    for row in best_summary.itertuples():
        candidates = trial_history.loc[
            trial_history["model_name"]
            == row.model_name
        ]

        assert row.tuning_mae == pytest.approx(
            candidates["mae"].min()
        )

        assert row.candidate_id in set(
            candidates["candidate_id"]
        )


def test_tuning_not_worse_than_default(
    trial_history,
    best_summary,
):
    for row in best_summary.itertuples():
        default = trial_history.loc[
            trial_history["candidate_id"]
            == f"{row.model_name}_default",
            "mae",
        ].iloc[0]

        assert row.tuning_mae <= default


def test_selected_prediction_coverage(
    selected_predictions,
):
    assert len(selected_predictions) == 2064

    counts = selected_predictions.groupby(
        ["model_name", "mode"]
    ).size()

    assert len(counts) == 4
    assert counts.eq(516).all()


def test_selected_predictions_unique(
    selected_predictions,
):
    keys = [
        "model_name",
        "mode",
        "fold_id",
        "product_id",
        "effective_at_local",
    ]

    assert not selected_predictions.duplicated(
        keys
    ).any()


def test_selected_predictions_valid(
    selected_predictions,
):
    assert np.isfinite(
        selected_predictions["y_pred"]
    ).all()

    assert selected_predictions["y_pred"].gt(0).all()


def test_no_final_test_predictions(
    selected_predictions,
):
    dates = pd.to_datetime(
        selected_predictions["effective_at_local"],
        utc=True,
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    assert dates.dt.year.lt(2026).all()


def test_forecast_origin_precedes_target(
    selected_predictions,
):
    origins = pd.to_datetime(
        selected_predictions["forecast_origin_local"],
        utc=True,
    )

    targets = pd.to_datetime(
        selected_predictions["effective_at_local"],
        utc=True,
    )

    assert (origins < targets).all()


def test_best_config_integrity(best_summary):
    for row in best_summary.itertuples():
        path = REPORT_DIR / (
            f"{row.model_name}_best.yaml"
        )

        assert path.exists()

        assert file_sha256(path) == row.config_sha256

        config = yaml.safe_load(
            path.read_text(encoding="utf-8")
        )

        assert config["model_name"] == row.model_name

        assert (
            config["model_version"]
            == row.model_version
        )

        assert config["evaluation"]["final_test_locked"]


def test_metadata_integrity():
    metadata = json.loads(
        (REPORT_DIR / "metadata.json").read_text(
            encoding="utf-8"
        )
    )

    assert metadata["completed_candidates"] == 23
    assert metadata["final_test_locked"] is True
    assert metadata["smoke_test"] is False
    assert metadata["point_in_time_verified"] is False

    assert metadata["primary_metric"] == "mae"

    assert metadata["metric_scope"] == (
        "excluding_fuel_oil"
    )


def test_reported_mae_matches_predictions(
    selected_predictions,
    best_summary,
):
    data = selected_predictions.loc[
        selected_predictions["product_id"]
        != "fuel_oil_35s"
    ]

    for row in best_summary.itertuples():
        for mode, expected in [
            ("expanding", row.tuning_mae),
            ("rolling", row.robustness_mae),
        ]:
            group = data.loc[
                (data["model_name"] == row.model_name)
                & (data["mode"] == mode)
            ]

            assert len(group) == 515

            mae = (
                group["y_true"] - group["y_pred"]
            ).abs().mean()

            assert mae == pytest.approx(
                expected,
                abs=0.0001,
            )

def test_selected_model_versions(
    selected_predictions,
    best_summary,
):
    versions = best_summary.set_index(
        "model_name"
    )["model_version"].to_dict()

    expected = selected_predictions[
        "model_name"
    ].map(versions)

    assert expected.notna().all()

    assert selected_predictions[
        "model_version"
    ].eq(expected).all()