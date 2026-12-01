
"""Compare T30 models against official T25 baselines."""

from pathlib import Path

import numpy as np
import pandas as pd

from petrotwin.evaluation.model_benchmark import (
    calculate_group_metrics,
    load_development_data,
    DEFAULT_RUN_ID,
)

from petrotwin.evaluation.benchmark import (
    evaluate_baselines_on_t21,
)

from petrotwin.evaluation.splits import (
    iter_validation_splits,
)


def run_comparison(
    output_dir="reports/t30",
    run_id=DEFAULT_RUN_ID,
):

    output_dir = Path(output_dir)

    panel, _ = load_development_data(
        Path("data/processed"),
        run_id,
    )

    baseline_frames = []

    for mode in ["expanding", "rolling"]:

        result = evaluate_baselines_on_t21(
            panel_df=panel,
            validation_config_path="configs/validation.yaml",
            baseline_config_path="configs/baseline.yaml",
            mode=mode,
            dataset_run_id=run_id,
        )

        baseline_frames.append(
            result["oof_predictions"].copy()
        )

    baseline = pd.concat(
        baseline_frames,
        ignore_index=True,
    )

    advanced = pd.read_csv(
        output_dir / "oof_predictions.csv"
    )

    if set(advanced["dataset_run_id"]) != {run_id}:
        raise ValueError("Dataset run mismatch.")

    for frame in [baseline, advanced]:

        frame["effective_at_local"] = pd.to_datetime(
            frame["effective_at_local"],
            utc=True,
        ).dt.tz_convert("Asia/Ho_Chi_Minh")

    keys = [
        "mode",
        "fold_id",
        "product_id",
        "effective_at_local",
    ]

    common_columns = [
        "model_name",
        *keys,
        "unit_code",
        "horizon",
        "y_true",
        "y_pred",
        "y_prev",
        "used_fallback",
    ]

    combined = pd.concat(
        [
            baseline[common_columns],
            advanced[common_columns],
        ],
        ignore_index=True,
    )

    assert len(combined) == 4128

    assert not combined.duplicated(
        ["model_name", *keys]
    ).any()

    # Reconstruct previous actual prices using
    # the training and earlier validation history.

    reference_frames = []

    for mode in ["expanding", "rolling"]:

        for split in iter_validation_splits(
            panel,
            mode=mode,
        ):

            history = pd.concat(
                [split.train_df, split.eval_df],
                ignore_index=True,
            ).sort_values(
                ["product_id", "effective_at_local"]
            )

            history["reference_y_prev"] = (
                history.groupby("product_id")[
                    "price_value"
                ].shift(1)
            )

            reference = split.eval_df[
                [
                    "product_id",
                    "effective_at_local",
                    "price_value",
                    "unit_code",
                ]
            ].merge(
                history[
                    [
                        "product_id",
                        "effective_at_local",
                        "reference_y_prev",
                    ]
                ],
                on=[
                    "product_id",
                    "effective_at_local",
                ],
                validate="one_to_one",
            )

            reference["mode"] = mode

            reference["fold_id"] = split.fold_id

            reference_frames.append(reference)

    reference = pd.concat(
        reference_frames,
        ignore_index=True,
    )

    assert len(reference) == 1032

    for model_name, group in combined.groupby(
        "model_name"
    ):

        checked = group.merge(
            reference,
            on=keys,
            how="outer",
            indicator=True,
            validate="one_to_one",
            suffixes=("_prediction", "_reference"),
        )

        assert (checked["_merge"] == "both").all()

        np.testing.assert_allclose(
            checked["y_true"],
            checked["price_value"],
        )

        assert (
            checked["unit_code_prediction"]
            == checked["unit_code_reference"]
        ).all()

        print(
            model_name,
            "| matched:", len(checked),
            "| PASS",
        )

    combined = combined.merge(
        reference[keys + ["reference_y_prev"]],
        on=keys,
        how="left",
        validate="many_to_one",
    )

    combined["original_y_prev"] = combined["y_prev"]

    print("\nPREVIOUS PRICE DIFFERENCES:")

    for model_name, group in combined.groupby(
        "model_name"
    ):

        equal = np.isclose(
            group["y_prev"].to_numpy(dtype=float),
            group["reference_y_prev"].to_numpy(dtype=float),
            equal_nan=True,
        )

        print(
            model_name,
            "| differences:", int((~equal).sum()),
        )

    combined["y_prev"] = combined["reference_y_prev"]

    combined["dataset_run_id"] = run_id

    scopes = {
        "t25_compatible": combined,
        "excluding_fuel_oil": combined.loc[
            combined["product_id"] != "fuel_oil_35s"
        ].copy(),
    }

    pooled_frames = []
    fold_frames = []
    product_frames = []

    for scope, frame in scopes.items():

        frame = frame.copy()

        frame["metric_scope"] = scope

        group_columns = [
            "metric_scope",
            "model_name",
            "mode",
            "unit_code",
        ]

        pooled_frames.append(
            calculate_group_metrics(
                frame,
                group_columns,
            )
        )

        fold_frames.append(
            calculate_group_metrics(
                frame,
                group_columns + ["fold_id"],
            )
        )

        product_frames.append(
            calculate_group_metrics(
                frame,
                group_columns + ["product_id"],
            )
        )

    pooled = pd.concat(
        pooled_frames,
        ignore_index=True,
    )

    per_fold = pd.concat(
        fold_frames,
        ignore_index=True,
    )

    per_product = pd.concat(
        product_frames,
        ignore_index=True,
    )

    baseline_mae = pooled.loc[
        pooled["model_name"] == "naive_persistence",
        ["metric_scope", "mode", "unit_code", "mae"],
    ].rename(
        columns={"mae": "baseline_mae"}
    )

    pooled = pooled.merge(
        baseline_mae,
        on=["metric_scope", "mode", "unit_code"],
        validate="many_to_one",
    )

    pooled["mae_improvement_pct"] = (
        (
            pooled["baseline_mae"]
            - pooled["mae"]
        )
        / pooled["baseline_mae"]
        * 100
    ).round(4)

    pooled["mae_rank"] = pooled.groupby(
        ["metric_scope", "mode", "unit_code"]
    )["mae"].rank(
        method="min"
    ).astype(int)

    pooled = pooled.sort_values(
        ["metric_scope", "mode", "mae_rank"]
    )

    baseline.to_csv(
        output_dir / "baseline_oof_predictions.csv",
        index=False,
    )

    combined.to_csv(
        output_dir / "comparison_oof_predictions.csv",
        index=False,
    )

    pooled.to_csv(
        output_dir / "comparison_pooled.csv",
        index=False,
    )

    per_fold.to_csv(
        output_dir / "comparison_per_fold.csv",
        index=False,
    )

    per_product.to_csv(
        output_dir / "comparison_per_product.csv",
        index=False,
    )

    print("\nMODEL COMPARISON:")

    print(
        pooled[
            [
                "metric_scope",
                "mode",
                "model_name",
                "valid_n",
                "mae",
                "rmse",
                "mape",
                "directional_accuracy",
                "directional_valid_n",
                "mae_improvement_pct",
                "mae_rank",
            ]
        ].to_string(index=False)
    )

    print("\nTOTAL COMPARISON ROWS:", len(combined))

    print("\nT30 MODEL COMPARISON PASS")

    return {
        "oof_predictions": combined,
        "pooled": pooled,
        "per_fold": per_fold,
        "per_product": per_product,
    }


if __name__ == "__main__":
    run_comparison()
