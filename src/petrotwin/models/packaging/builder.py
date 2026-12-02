
"""Model training and serialization utilities for T35."""

from __future__ import annotations

import argparse
import shutil

from pathlib import Path
from tempfile import TemporaryDirectory

import joblib
import numpy as np
import pandas as pd
import yaml

from petrotwin.features.pipeline import build_features

from petrotwin.evaluation.model_benchmark import (
    load_development_data,
)

from petrotwin.models.xgboost import XGBoostModel
from petrotwin.models.sarimax import SARIMAXModel

from petrotwin.models.bog import (
    BOGProbabilityModel,
    BOGScenarioEstimator,
)

from petrotwin.models.packaging.manifest import (
    DEFAULT_CONFIG,
    load_config,
    validate_selection,
    collect_input_hashes,
    collect_artifact_hashes,
    verify_artifact_hashes,
    collect_dependencies,
    build_manifest,
    write_json,
    read_json,
)

from petrotwin.models.packaging.loader import (
    load_model_package,
)

from petrotwin.models.packaging.verification import (
    verify_package_roundtrip,
)


def load_training_data(config: dict):

    dataset = config["dataset"]

    data, metadata = load_development_data(
        Path(dataset["processed_dir"]),
        dataset["run_id"],
    )

    data = data.copy(deep=True)

    required = {
        "product_id",
        "effective_at_local",
        "price_value",
        "unit_code",
        "brent_usd_per_barrel",
        "usd_vnd_rate",
        "brent_observation_date",
        "fx_observation_date",
        "stabilization_fund_subsidy",
        "stabilization_fund_subsidy_amount",
        "stabilization_fund_subsidy_unit",
    }

    missing = required - set(data.columns)

    if missing:
        raise ValueError(
            f"Missing training columns: {sorted(missing)}"
        )

    if len(data) != dataset["expected_development_rows"]:

        raise ValueError(
            f"Unexpected development row count: {len(data)}"
        )

    data["effective_at_local"] = pd.to_datetime(
        data["effective_at_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    cutoff = pd.Timestamp(
        dataset["training_cutoff_exclusive"],
        tz="Asia/Ho_Chi_Minh",
    )

    if data["effective_at_local"].isna().any():
        raise ValueError("Missing training timestamps.")

    if data["effective_at_local"].ge(cutoff).any():
        raise ValueError("Final test data is locked.")

    if data[["product_id", "unit_code"]].isna().any().any():
        raise ValueError("Missing product or unit.")

    if data.duplicated([
        "product_id",
        "effective_at_local",
    ]).any():

        raise ValueError("Duplicate training observations.")

    prices = pd.to_numeric(
        data["price_value"],
        errors="raise",
    )

    if (
        not np.isfinite(prices).all()
        or not prices.gt(0).all()
    ):

        raise ValueError("Invalid training prices.")

    data["price_value"] = prices

    data = data.sort_values([
        "effective_at_local",
        "product_id",
    ]).reset_index(drop=True)

    return data, metadata


def build_training_metadata(data: pd.DataFrame) -> dict:

    return {
        "training_n": int(len(data)),
        "training_start": (
            data["effective_at_local"].min().isoformat()
        ),
        "training_end": (
            data["effective_at_local"].max().isoformat()
        ),
        "product_count": int(
            data["product_id"].nunique()
        ),
        "product_counts": {
            str(product): int(count)
            for product, count in
            data["product_id"].value_counts().items()
        },
        "units": sorted(
            data["unit_code"].astype(str).unique().tolist()
        ),
        "training_scope": "full_development",
        "final_test_locked": True,
        "independent_test_evaluated": False,
        "hyperparameter_tuning_performed": False,
        "model_reselection_performed": False,
    }


def _instantiate_price_model(config: dict, role: str):
    family = config["models"][role]["family"]
    if family == "xgboost":
        return XGBoostModel(config["inputs"]["xgboost_config"])
    if family == "sarimax":
        return SARIMAXModel(config["inputs"]["sarimax_config"])
    raise ValueError(f"Unsupported price model family for {role}: {family}")


def fit_price_models(
    config: dict,
    data: pd.DataFrame,
) -> dict:

    models = {
        role: _instantiate_price_model(config, role)
        for role in ("primary", "backup")
    }

    for role, model in models.items():

        expected = config["models"][role]

        if model.model_version != expected["version"]:

            raise ValueError(
                f"Unexpected model version: {role}"
            )

        print(
            f"Fitting {expected['name']} "
            f"on {len(data)} development rows..."
        )

        model.fit(data.copy(deep=True))

        if not model.is_fitted_:

            raise RuntimeError(
                f"Model fitting failed: {role}"
            )

        print(
            f"{expected['name']}: FIT PASS"
        )

    return models


def fit_bog_scenario(
    config: dict,
    data: pd.DataFrame,
):

    estimator = BOGScenarioEstimator(
        config["inputs"]["bog_config"]
    )

    estimator.fit(data.copy(deep=True))

    if not estimator.is_fitted_:
        raise RuntimeError("BOG scenario fitting failed.")

    print("BOG scenario estimator: FIT PASS")

    return estimator


def serialize_models(
    config: dict,
    models: dict,
    package_dir: str | Path,
) -> dict:

    package_dir = Path(package_dir)

    package_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    compression = config["package"]["compression"]

    filenames = []

    for role, model in models.items():

        if role not in {
            "primary",
            "backup",
            "bog_probability",
            "bog_scenario",
        }:

            raise ValueError(
                f"Unsupported model role: {role}"
            )

        if not getattr(model, "is_fitted_", False):

            raise RuntimeError(
                f"Cannot serialize unfitted model: {role}"
            )

        filename = config["models"][role]["artifact"]

        path = package_dir / filename

        if path.exists() or path.is_symlink():

            raise FileExistsError(
                f"Artifact already exists: {path}"
            )

        written = joblib.dump(
            model,
            path,
            compress=compression,
        )

        if len(written) != 1:

            raise RuntimeError(
                "Expected a single serialized artifact."
            )

        filenames.append(filename)

        print(
            f"Serialized {role}: "
            f"{path.stat().st_size:,} bytes"
        )

    artifacts = collect_artifact_hashes(
        package_dir,
        filenames,
    )

    verify_artifact_hashes(
        package_dir,
        artifacts,
    )

    return artifacts


def prepare_bog_training_features(
    config: dict,
    data: pd.DataFrame,
) -> pd.DataFrame:
    """Build BOG training features using the T32b configuration."""

    bog_config = yaml.safe_load(
        Path(config["inputs"]["bog_config"]).read_text(
            encoding="utf-8"
        )
    )

    feature_config = bog_config["features"]

    training = data.copy(deep=True)

    training["effective_at_local"] = pd.to_datetime(
        training["effective_at_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    if training.empty:
        raise ValueError("Empty BOG training data.")

    if training["effective_at_local"].isna().any():
        raise ValueError("Missing training timestamps.")

    if training["effective_at_local"].dt.year.ge(2026).any():
        raise ValueError("Final test data is locked.")

    keys = [
        "product_id",
        "effective_at_local",
    ]

    if training.duplicated(keys).any():
        raise ValueError("Duplicate BOG training keys.")

    features = build_features(
        training,
        lags=tuple(feature_config["lags"]),
        rolling_windows=tuple(
            feature_config["rolling_windows"]
        ),
        bog_annotations=None,
        market_observations=None,
        fx_max_age_days=int(
            feature_config["fx_max_age_days"]
        ),
        require_target=True,
    )

    features["effective_at_local"] = pd.to_datetime(
        features["effective_at_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert("Asia/Ho_Chi_Minh")

    required = (
        feature_config["numeric_columns"]
        + feature_config["categorical_columns"]
        + [
            "product_id",
            "effective_at_local",
            "stabilization_fund_subsidy",
        ]
    )

    missing = set(required) - set(features.columns)

    if missing:
        raise ValueError(
            f"Missing BOG features: {sorted(missing)}"
        )

    if features.duplicated(keys).any():
        raise ValueError("Duplicate BOG feature keys.")

    result = training[keys].merge(
        features,
        on=keys,
        how="left",
        validate="one_to_one",
        indicator=True,
    )

    if not result["_merge"].eq("both").all():
        raise ValueError("Missing BOG feature rows.")

    result = result.drop(columns="_merge")

    if len(result) != len(training):
        raise ValueError("Unexpected BOG feature row count.")

    # Preserve unknown BOG labels.
    pd.testing.assert_series_equal(
        result["stabilization_fund_subsidy"],
        training["stabilization_fund_subsidy"].reset_index(
            drop=True
        ),
        check_dtype=False,
    )

    return result


def fit_bog_probability(
    config: dict,
    data: pd.DataFrame,
):
    """Fit the selected provisional BOG probability model."""

    features = prepare_bog_training_features(
        config,
        data,
    )

    model = BOGProbabilityModel(
        config_path=config["inputs"]["bog_config"],
        method=config["models"]["bog_probability"]["method"],
    )

    model.fit(features)

    if not model.is_fitted_:
        raise RuntimeError(
            "BOG probability fitting failed."
        )

    print("BOG probability model: FIT PASS")

    print("Training rows:", model.train_n_)
    print("Labeled rows:", model.labeled_n_)
    print("Unlabeled rows:", model.unlabeled_n_)
    print("Class counts:", model.class_counts_)
    print("Used fallback:", model.used_fallback_)
    print("Fallback reason:", model.fallback_reason_)

    return model


def _price_model_schema(config: dict, role: str, model, price_input_columns: list[str]) -> dict:
    family = config["models"][role]["family"]
    base = {
        "name": config["models"][role]["name"],
        "version": model.model_version,
        "family": family,
        "input_columns": price_input_columns,
    }
    if family == "xgboost":
        base["numeric_features"] = list(model.feature_columns_)
        base["transformed_feature_names"] = list(model.input_feature_names_)
        base["known_products"] = sorted(model.known_products_)
    elif family == "sarimax":
        base["exogenous_columns"] = list(model.exogenous_columns)
        base["fitted_products"] = sorted(model.models_)
    else:
        raise ValueError(f"Unsupported price model family: {family}")
    return base


def _price_model_metadata(config: dict, role: str, model) -> dict:
    family = config["models"][role]["family"]
    base = {
        "model_name": config["models"][role]["name"],
        "model_family": family,
        "model_version": model.model_version,
        "artifact": config["models"][role]["artifact"],
        "is_fitted": bool(model.is_fitted_),
    }
    if family == "xgboost":
        base["known_products"] = sorted(model.known_products_)
        base["feature_count"] = len(model.input_feature_names_)
    elif family == "sarimax":
        base["fitted_products"] = sorted(model.models_)
        base["history_products"] = sorted(model.histories_)
        base["fit_failure_products"] = sorted(model.fit_failures_)
    else:
        raise ValueError(f"Unsupported price model family: {family}")
    return base


def build_feature_schema(
    config: dict,
    models: dict,
) -> dict:
    """Describe model inputs and fitted feature schemas."""

    forecast = config["forecast"]

    primary = models["primary"]
    backup = models["backup"]
    bog_probability = models["bog_probability"]

    price_input_columns = [
        forecast["product_column"],
        forecast["time_column"],
        *forecast["market_columns"],
        *forecast["market_date_columns"],
    ]

    return {
        "schema_version": "petrotwin-feature-schema-v1",
        "package_id": config["package"]["package_id"],
        "timezone": forecast["timezone"],
        "target": {
            "column": forecast["target_column"],
            "definition": "Official post-adjustment retail fuel price",
            "horizon": forecast["horizon"],
            "unit_column": "unit_code",
        },
        "forecast_origin_policy": (
            forecast["forecast_origin_policy"]
        ),
        "availability_policy": (
            config["dataset"]["availability_policy"]
        ),
        "point_in_time_verified": False,
        "fx_max_age_days": forecast["fx_max_age_days"],
        "price_forecast": {
            "required_input_columns": price_input_columns,
            "optional_metadata_columns": [
                "unit_code",
            ],
            "forbidden_prediction_inputs": [
                "price_value",
                "price_change_value",
                "stabilization_fund_subsidy",
                "stabilization_fund_subsidy_amount",
                "y_true",
                "y_pred",
            ],
            "missing_market_values_allowed": True,
            "one_event_per_request": True,
            "unique_product_per_event": True,
            "automatic_history_update": False,
        },
        "models": {
            "primary": _price_model_schema(
                config, "primary", primary, price_input_columns
            ),
            "backup": _price_model_schema(
                config, "backup", backup, price_input_columns
            ),
            "bog_probability": {
                "name": bog_probability.model_name,
                "version": bog_probability.model_version,
                "input_type": "engineered_features",
                "required_feature_columns": list(
                    bog_probability.feature_columns
                ),
                "numeric_columns": list(
                    bog_probability.numeric_columns
                ),
                "categorical_columns": list(
                    bog_probability.categorical_columns
                ),
                "required_metadata_columns": [
                    "product_id",
                    "effective_at_local",
                    "forecast_origin_local",
                ],
                "supported_classes": [
                    "NO_SPEND",
                    "SPEND",
                ],
                "probability_outputs": [
                    "p_no_spend",
                    "p_spend",
                ],
                "raw_input_pipeline_included": False,
                "calibration_verified": False,
            },
            "bog_scenario": {
                "required_input_columns": [
                    "product_id",
                    "effective_at_local",
                    "forecast_origin_local",
                    "unit_code",
                    "y_pred",
                    "p_spend",
                ],
                "price_reference": (
                    "post_adjustment_retail_forecast"
                ),
                "pre_bog_formula_verified": False,
                "causal_interpretation": False,
            },
        },
        "safety": {
            "final_test_locked": True,
            "independent_test_evaluated": False,
            "production_ready": False,
        },
    }

def build_model_metadata(
    config: dict,
    models: dict,
) -> dict:
    """Summarize the fitted models for the package manifest."""

    primary = models["primary"]
    backup = models["backup"]
    bog_probability = models["bog_probability"]
    bog_scenario = models["bog_scenario"]

    return {
        "primary": _price_model_metadata(config, "primary", primary),
        "backup": _price_model_metadata(config, "backup", backup),
        "fallback": {
            "model_name": "naive_persistence",
            "strategy": "last_observed_price",
            "separate_artifact": False,
        },
        "bog_probability": {
            "model_name": bog_probability.model_name,
            "model_version": bog_probability.model_version,
            "artifact": config["models"][
                "bog_probability"
            ]["artifact"],
            "is_fitted": bool(
                bog_probability.is_fitted_
            ),
            "training_n": int(
                bog_probability.train_n_
            ),
            "labeled_n": int(
                bog_probability.labeled_n_
            ),
            "unlabeled_n": int(
                bog_probability.unlabeled_n_
            ),
            "class_counts": {
                str(key): int(value)
                for key, value in
                bog_probability.class_counts_.items()
            },
            "feature_count": len(
                bog_probability.feature_columns
            ),
            "used_fallback": bool(
                bog_probability.used_fallback_
            ),
            "fallback_reason": (
                bog_probability.fallback_reason_
            ),
            "training_end": (
                bog_probability.train_end_.isoformat()
            ),
            "calibration_verified": False,
        },
        "bog_scenario": {
            "model_name": "bog_scenario_median",
            "model_version": "bog-scenario-median-v1",
            "artifact": config["models"][
                "bog_scenario"
            ]["artifact"],
            "is_fitted": bool(
                bog_scenario.is_fitted_
            ),
            "strategy": "historical_positive_median",
            "supported_product_unit_pairs": len(
                bog_scenario.amounts_
            ),
            "training_end": (
                bog_scenario.train_end_.isoformat()
            ),
            "pre_bog_formula_verified": False,
            "causal_interpretation": False,
        },
    }

def build_synthetic_forecast_event(
    config: dict,
    data: pd.DataFrame,
) -> pd.DataFrame:
    """Create a synthetic event without reading final test data."""

    history = data.copy(deep=True)

    timezone = config["forecast"]["timezone"]

    history["effective_at_local"] = pd.to_datetime(
        history["effective_at_local"],
        utc=True,
        errors="raise",
    ).dt.tz_convert(timezone)

    cutoff = pd.Timestamp(
        config["dataset"]["training_cutoff_exclusive"],
        tz=timezone,
    )

    train_end = history["effective_at_local"].max()

    if train_end >= cutoff:
        raise ValueError("Final test data is locked.")

    event_time = train_end + pd.Timedelta(hours=3)

    if event_time >= cutoff:
        raise ValueError(
            "Synthetic event exceeds development cutoff."
        )

    origin = event_time - pd.Timedelta(seconds=1)

    products = [
        "diesel_005s_ii",
        "gasoline_e5_ron92_ii",
        "gasoline_ron95_iii",
        "kerosene_ko",
    ]

    latest = (
        history.loc[
            history["product_id"].isin(products)
        ]
        .sort_values("effective_at_local")
        .groupby("product_id", sort=False)
        .tail(1)
    )

    columns = [
        "product_id",
        "effective_at_local",
        "unit_code",
        "brent_usd_per_barrel",
        "usd_vnd_rate",
        "brent_observation_date",
        "fx_observation_date",
    ]

    event = latest[columns].copy(deep=True)

    event["effective_at_local"] = event_time

    for value_column, date_column in [
        (
            "brent_usd_per_barrel",
            "brent_observation_date",
        ),
        (
            "usd_vnd_rate",
            "fx_observation_date",
        ),
    ]:

        dates = pd.to_datetime(
            event[date_column],
            errors="raise",
        )

        if dates.dt.tz is not None:

            dates = dates.dt.tz_convert(
                timezone
            ).dt.tz_localize(None)

        origin_day = origin.tz_localize(None).normalize()

        invalid = (
            event[value_column].notna()
            & (
                dates.isna()
                | dates.dt.normalize().ge(origin_day)
            )
        )

        if invalid.any():
            raise ValueError(
                f"Invalid synthetic market dates: {date_column}"
            )

        if value_column == "usd_vnd_rate":

            age = (
                origin_day - dates.dt.normalize()
            ).dt.days

            stale = age.gt(
                config["forecast"]["fx_max_age_days"]
            )

            event.loc[stale, value_column] = np.nan

    if len(event) != len(products):
        raise ValueError(
            "Missing synthetic forecast products."
        )

    return event.sort_values(
        "product_id"
    ).reset_index(drop=True)


def build_model_package(
    config_path: str | Path = DEFAULT_CONFIG,
) -> Path:
    """Build and verify the complete T35 model package."""

    config_path = Path(config_path)

    config = load_config(config_path)

    validate_selection(config)

    package_config = config["package"]

    package_id = package_config["package_id"]

    artifact_root = Path(
        package_config["artifact_dir"]
    )

    report_dir = Path(
        package_config["report_dir"]
    )

    package_dir = artifact_root / package_id

    if package_dir.exists() or package_dir.is_symlink():
        raise FileExistsError(
            f"Package already exists: {package_dir}"
        )

    artifact_root.mkdir(
        parents=True,
        exist_ok=True,
    )

    report_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    print("=" * 60)
    print("PETROTWIN T35 MODEL PACKAGING")
    print("=" * 60)

    print("\n=== PACKAGE CONFIGURATION ===")
    print("Package ID:", package_id)
    print("Package version:", package_config["version"])
    print("Package directory:", package_dir)
    print("Report directory:", report_dir)

    print("\n=== LOAD DEVELOPMENT DATA ===")

    data, dataset_metadata = load_training_data(
        config
    )

    data_before = data.copy(deep=True)

    training_metadata = build_training_metadata(
        data
    )

    print("Training rows:", len(data))
    print("Final test locked: True")

    print("\n=== FIT ALL MODELS ===")

    models = fit_price_models(
        config,
        data,
    )

    models["bog_probability"] = fit_bog_probability(
        config,
        data,
    )

    models["bog_scenario"] = fit_bog_scenario(
        config,
        data,
    )

    feature_schema = build_feature_schema(
        config,
        models,
    )

    model_metadata = build_model_metadata(
        config,
        models,
    )

    dependencies = collect_dependencies(
        config
    )

    event = build_synthetic_forecast_event(
        config,
        data,
    )

    model_card_source = Path(
        config["model_card"]["source"]
    )

    if not model_card_source.is_file():
        raise FileNotFoundError(
            f"Missing model card: {model_card_source}"
        )

    with TemporaryDirectory(
        prefix=".t35-build-",
        dir=artifact_root,
    ) as temporary_directory:

        staging_dir = (
            Path(temporary_directory) / package_id
        )

        staging_dir.mkdir()

        print("\n=== SERIALIZE MODELS ===")

        artifacts = serialize_models(
            config,
            models,
            staging_dir,
        )

        print("\n=== WRITE PACKAGE DOCUMENTS ===")

        schema_filename = config[
            "feature_schema"
        ]["filename"]

        dependencies_filename = config[
            "dependencies"
        ]["filename"]

        model_card_filename = config[
            "model_card"
        ]["filename"]

        manifest_filename = config[
            "manifest"
        ]["filename"]

        write_json(
            staging_dir / schema_filename,
            feature_schema,
        )

        write_json(
            staging_dir / dependencies_filename,
            dependencies,
        )

        shutil.copyfile(
            model_card_source,
            staging_dir / model_card_filename,
        )

        artifact_filenames = [
            *artifacts.keys(),
            schema_filename,
            dependencies_filename,
            model_card_filename,
        ]

        print("\n=== CREATE INITIAL MANIFEST ===")

        manifest = build_manifest(
            config=config,
            config_path=config_path,
            package_dir=staging_dir,
            artifact_filenames=artifact_filenames,
            training_metadata=training_metadata,
            model_metadata=model_metadata,
            dataset_metadata=dataset_metadata,
            verification_metadata={
                "status": "pending",
                "roundtrip_verified": False,
            },
        )

        write_json(
            staging_dir / manifest_filename,
            manifest,
        )

        print("\n=== VERIFIED PACKAGE LOADING ===")

        loaded = load_model_package(
            staging_dir,
            trusted=True,
            allow_unverified=True,
        )
        print("\n=== FULL ROUNDTRIP VERIFICATION ===")

        verification = verify_package_roundtrip(
            config,
            models,
            loaded,
            data,
            event,
        )

        if (
            verification.get("status") != "PASS"
            or verification.get(
                "roundtrip_verified"
            ) is not True
        ):
            raise RuntimeError(
                "Package roundtrip verification failed."
            )

        pd.testing.assert_frame_equal(
            data,
            data_before,
        )

        print("\n=== FINALIZE MANIFEST ===")

        manifest = build_manifest(
            config=config,
            config_path=config_path,
            package_dir=staging_dir,
            artifact_filenames=artifact_filenames,
            training_metadata=training_metadata,
            model_metadata=model_metadata,
            dataset_metadata=dataset_metadata,
            verification_metadata=verification,
        )

        write_json(
            staging_dir / manifest_filename,
            manifest,
        )

        verify_artifact_hashes(
            staging_dir,
            manifest["artifacts"],
        )

        final_loaded = load_model_package(
            staging_dir,
            trusted=True,
        )

        if final_loaded.manifest != manifest:
            raise RuntimeError(
                "Final manifest mismatch."
            )

        expected_files = {
            *artifact_filenames,
            manifest_filename,
        }

        actual_files = {
            path.name
            for path in staging_dir.iterdir()
        }

        if actual_files != expected_files:
            raise RuntimeError(
                "Unexpected package contents."
            )

        print("\n=== PUBLISH LOCAL PACKAGE ===")

        if package_dir.exists() or package_dir.is_symlink():
            raise FileExistsError(
                f"Package already exists: {package_dir}"
            )

        staging_dir.rename(package_dir)

    print("\n=== WRITE T35 REPORTS ===")

    total_bytes = sum(
        path.stat().st_size
        for path in package_dir.iterdir()
        if path.is_file()
    )

    summary = {
        "schema_version": "petrotwin-t35-summary-v1",
        "status": "PASS",
        "package_id": package_id,
        "package_version": package_config["version"],
        "package_directory": package_dir.as_posix(),
        "package_file_count": len(expected_files),
        "serialized_model_count": len(models),
        "package_size_bytes": int(total_bytes),
        "training_rows": int(len(data)),
        "model_roles": model_metadata,
        "roundtrip_verified": True,
        "final_test_locked": True,
        "independent_test_evaluated": False,
        "point_in_time_verified": False,
        "production_ready": False,
        "team_review_completed": False,
    }

    write_json(
        report_dir / "package_summary.json",
        summary,
    )

    write_json(
        report_dir / "roundtrip_verification.json",
        verification,
    )

    write_json(
        report_dir / "metadata.json",
        manifest,
    )

    print("\n" + "=" * 60)
    print("T35 MODEL PACKAGE BUILD PASS")
    print("=" * 60)

    print("Package:", package_dir)
    print("Package files:", len(expected_files))
    print("Serialized models:", len(models))
    print("Package size:", total_bytes, "bytes")
    print("Reports:", report_dir)
    print("Roundtrip verified: True")
    print("Final test locked: True")
    print("Production ready: False")

    return package_dir


def main() -> None:
    """Command-line entry point for model packaging."""

    parser = argparse.ArgumentParser(
        description="Build the PetroTwin T35 model package."
    )

    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Path to model package configuration.",
    )

    args = parser.parse_args()

    build_model_package(
        config_path=args.config,
    )


if __name__ == "__main__":
    main()
