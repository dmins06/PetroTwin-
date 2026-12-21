"""Tests for event-driven automatic forecasting on new Brent or USD/VND data (no auto-retrain).

Proves end-to-end:
1. New Brent observation triggers a new forecast batch using the active verified model package.
2. New USD/VND (FX) observation triggers a new forecast batch using the active verified model package.
3. No market data change skips forecasting cleanly without adding rows to forecast_log.
4. Same trigger_fingerprint (even on an ephemeral runner without trigger_state.json) is
   deduplicated by DB fingerprint check and never creates duplicate forecasts.
5. Forecasts use the active Champion model (`petrotwin-m4-v1@1.0.0`, `primary`) without
   modifying or promoting models.
6. Zero retraining operations occur (no training_job enqueued, no training_run created,
   `auto_retrain_on_new_data: false`, `require_human_approval: true`, and workflow YAML
   does not invoke `retrain_orchestrator`).
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from backend.app.service import PetroTwinForecastService
from petrotwin.monitoring.forecast_log import ForecastLogStore
from petrotwin.monitoring.trigger_cli import main as trigger_cli_main

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_T35_PKG = REPO_ROOT / "artifacts" / "models" / "petrotwin-m4-v1"
TARGET_PRODUCTS = [
    "gasoline_e10_ron95_iii",
    "gasoline_e5_ron92_ii",
    "diesel_0001s_v",
    "diesel_005s_ii",
]


def _write_temp_env(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    brent_csv = tmp_path / "brent_crude_prices.csv"
    fx_csv = tmp_path / "usd_vnd_rates.csv"
    brent_csv.write_text(
        "observation_date,price_usd_per_barrel\n2026-01-05,75.00\n",
        encoding="utf-8",
    )
    fx_csv.write_text(
        "observation_date,rate_vnd_per_usd\n2026-01-05,25400.0\n",
        encoding="utf-8",
    )

    state_path = tmp_path / "trigger_state.json"
    db_path = tmp_path / "forecast_log.db"
    registry_path = tmp_path / "registry.json"

    cfg = {
        "schema_version": "petrotwin-mlops-v1",
        "package": {
            "registry_path": registry_path.as_posix(),
            "default_package_id": "petrotwin-m4-v1",
            "default_package_dir": REAL_T35_PKG.as_posix(),
            "package_config_path": (REPO_ROOT / "configs" / "model_package.yaml").as_posix(),
            "default_model_role": "primary",
            "fallback_model_role": "backup",
        },
        "data": {
            "processed_dir": (REPO_ROOT / "data" / "processed").as_posix(),
            "current_pointer": (REPO_ROOT / "data" / "processed" / "current.json").as_posix(),
            "raw_brent_path": brent_csv.as_posix(),
            "raw_fx_path": fx_csv.as_posix(),
            "raw_domestic_path": (REPO_ROOT / "data" / "raw" / "data_price_petro.csv").as_posix(),
            "raw_comeco_path": (REPO_ROOT / "data" / "raw" / "comeco_fuel_prices.csv").as_posix(),
        },
        "trigger": {
            "state_path": state_path.as_posix(),
            "lock_name": f"test_brent_fx_auto_{tmp_path.name}",
            "retry_max_attempts": 1,
            "retry_backoff_seconds": 0.0,
            "watched_sources": ["brent", "fx"],
            "skip_when_unchanged": True,
            "default_products": TARGET_PRODUCTS,
        },
        "retrain_policy": {
            "auto_retrain_on_new_data": False,
            "min_official_periods_between_retrains": 4,
            "mae_threshold_vnd": 450.0,
            "rmse_threshold_vnd": 600.0,
            "min_reconciled_records_for_error_trigger": 8,
            "require_human_approval": True,
        },
        "monitoring": {
            "db_path": db_path.as_posix(),
            "brent_max_age_days": 5,
            "fx_max_age_days": 5,
            "domestic_max_age_days": 14,
            "timezone": "Asia/Ho_Chi_Minh",
        },
        "logging": {
            "level": "INFO",
            "log_file": (tmp_path / "mlops.log").as_posix(),
            "structured_json": True,
        },
    }
    cfg_path = tmp_path / "mlops.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return cfg_path, brent_csv, fx_csv, state_path, db_path


def test_brent_and_fx_updates_generate_forecasts_with_active_model_dedup_and_no_retrain(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ensure local SQLite mode (never touch any external DB/cloud)
    for var in ("PETROTWIN_DB_HOST", "PETROTWIN_DB_USER", "PETROTWIN_DB_PASSWORD"):
        monkeypatch.delenv(var, raising=False)

    cfg_path, brent_csv, fx_csv, state_path, db_path = _write_temp_env(tmp_path)

    def _service_factory(path: str) -> PetroTwinForecastService:
        return PetroTwinForecastService(config_path=path, repo_root=REPO_ROOT, auto_load=True)

    with patch("petrotwin.monitoring.trigger_cli._create_forecast_service", side_effect=_service_factory):
        # 1. Initial Brent update -> generates 1 forecast batch (4 products) using active model
        rc1 = trigger_cli_main(["--config", str(cfg_path), "--changed-sources", "brent"])
        out1 = json.loads(capsys.readouterr().out)
        assert rc1 == 0
        assert out1["status"] == "success"
        assert out1["should_trigger"] is True
        assert out1["executed_forecasts"] == 4
        assert "training_job_id" not in out1

        store = ForecastLogStore(db_path)
        rows1 = store.list_forecasts(limit=100)
        assert len(rows1) == 4
        assert {r["product_id"] for r in rows1} == set(TARGET_PRODUCTS)
        assert all(r["package_id"] == "petrotwin-m4-v1" for r in rows1)
        assert all(r["package_version"] == "1.0.0" for r in rows1)
        assert all(r["model_role"] == "primary" for r in rows1)
        assert all(r["brent_usd_per_barrel"] == 75.0 for r in rows1)
        assert store.list_training_jobs() == []
        assert store.list_training_runs() == []

        # 2. No data change -> skipped cleanly, no duplicate forecast
        rc2 = trigger_cli_main(["--config", str(cfg_path)])
        out2 = json.loads(capsys.readouterr().out)
        assert rc2 == 0
        assert out2["status"] == "skipped"
        assert out2["should_trigger"] is False
        assert out2["executed_forecasts"] == 0
        assert len(store.list_forecasts(limit=100)) == 4

        # 3. Same fingerprint on ephemeral runner (trigger_state.json deleted) -> DB dedup skips
        state_path.unlink()
        rc3 = trigger_cli_main(["--config", str(cfg_path), "--changed-sources", "brent"])
        out3 = json.loads(capsys.readouterr().out)
        assert rc3 == 0
        assert out3["status"] == "skipped"
        assert out3["reason"] == "db_duplicate_fingerprint_skipped"
        assert out3["executed_forecasts"] == 0
        assert len(store.list_forecasts(limit=100)) == 4

        # 4. New Brent observation -> generates 1 new forecast batch (4 more rows -> 8 total)
        brent_csv.write_text(
            "observation_date,price_usd_per_barrel\n2026-01-05,75.00\n2026-01-06,77.25\n",
            encoding="utf-8",
        )
        rc4 = trigger_cli_main(["--config", str(cfg_path), "--changed-sources", "brent"])
        out4 = json.loads(capsys.readouterr().out)
        assert rc4 == 0
        assert out4["status"] == "success"
        assert out4["executed_forecasts"] == 4
        assert len(store.list_forecasts(limit=100)) == 8

        # 5. New USD/VND (FX) observation -> generates 1 new forecast batch (4 more rows -> 12 total)
        fx_csv.write_text(
            "observation_date,rate_vnd_per_usd\n2026-01-05,25400.0\n2026-01-06,25510.0\n",
            encoding="utf-8",
        )
        rc5 = trigger_cli_main(["--config", str(cfg_path), "--changed-sources", "fx"])
        out5 = json.loads(capsys.readouterr().out)
        assert rc5 == 0
        assert out5["status"] == "success"
        assert out5["executed_forecasts"] == 4
        rows_final = store.list_forecasts(limit=100)
        assert len(rows_final) == 12
        # Confirm zero retraining / zero training jobs / active package unchanged
        assert store.list_training_jobs() == []
        assert store.list_training_runs() == []
        assert all(r["package_id"] == "petrotwin-m4-v1" for r in rows_final)


def test_workflow_and_mlops_config_enforce_forecast_only_without_auto_retrain() -> None:
    cfg = yaml.safe_load((REPO_ROOT / "configs" / "mlops.yaml").read_text(encoding="utf-8"))
    rp = cfg["retrain_policy"]
    assert rp["auto_retrain_on_new_data"] is False
    assert rp.get("auto_train_challenger_on_new_dataset", False) is False
    assert rp["require_human_approval"] is True

    wf_text = (REPO_ROOT / ".github" / "workflows" / "petrotwin-update.yml").read_text(encoding="utf-8")
    assert "python -m petrotwin.monitoring.trigger_cli" in wf_text
    assert "retrain_orchestrator" not in wf_text


def test_enforce_gasoline_e5_below_e10_unit_cases() -> None:
    from backend.app.service import enforce_gasoline_e5_below_e10

    # 1. Already valid order (E5 < E10) -> untouched, diesel untouched
    valid_in = {
        "gasoline_e5_ron92_ii": 19500.0,
        "gasoline_e10_ron95_iii": 20200.0,
        "diesel_0001s_v": 18900.0,
        "diesel_005s_ii": 18400.0,
    }
    valid_out, changed = enforce_gasoline_e5_below_e10(valid_in)
    assert changed is False
    assert valid_out == valid_in

    # 2. Inverted order (E5 > E10) -> minimal symmetric adjustment, diesel untouched
    inv_in = {
        "gasoline_e5_ron92_ii": 20100.0,
        "gasoline_e10_ron95_iii": 19900.0,
        "diesel_0001s_v": 18900.0,
        "diesel_005s_ii": 18400.0,
    }
    inv_out, changed_inv = enforce_gasoline_e5_below_e10(inv_in)
    assert changed_inv is True
    assert inv_out["gasoline_e5_ron92_ii"] < inv_out["gasoline_e10_ron95_iii"]
    assert inv_out["gasoline_e5_ron92_ii"] == 19999.5
    assert inv_out["gasoline_e10_ron95_iii"] == 20000.5
    assert inv_out["diesel_0001s_v"] == 18900.0
    assert inv_out["diesel_005s_ii"] == 18400.0

    # 3. Equal prices (E5 == E10) -> minimal adjustment so strict E5 < E10 holds
    eq_out, changed_eq = enforce_gasoline_e5_below_e10(
        {"gasoline_e5_ron92_ii": 20000.0, "gasoline_e10_ron95_iii": 20000.0}
    )
    assert changed_eq is True
    assert eq_out["gasoline_e5_ron92_ii"] == 19999.5
    assert eq_out["gasoline_e10_ron95_iii"] == 20000.5

    # 4. Single product present -> unchanged, never fabricates the missing gasoline product
    only_e5, changed_e5 = enforce_gasoline_e5_below_e10({"gasoline_e5_ron92_ii": 20500.0})
    assert changed_e5 is False
    assert only_e5 == {"gasoline_e5_ron92_ii": 20500.0}
    assert "gasoline_e10_ron95_iii" not in only_e5

    only_e10, changed_e10 = enforce_gasoline_e5_below_e10({"gasoline_e10_ron95_iii": 18800.0})
    assert changed_e10 is False
    assert only_e10 == {"gasoline_e10_ron95_iii": 18800.0}
    assert "gasoline_e5_ron92_ii" not in only_e10


def test_service_run_forecast_enforces_e5_below_e10_in_api_and_persisted_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pandas as pd

    for var in ("PETROTWIN_DB_HOST", "PETROTWIN_DB_USER", "PETROTWIN_DB_PASSWORD"):
        monkeypatch.delenv(var, raising=False)

    cfg_path, _, _, _, db_path = _write_temp_env(tmp_path)
    svc = PetroTwinForecastService(config_path=cfg_path, repo_root=REPO_ROOT, auto_load=True)
    try:
        assert svc.inference is not None
        orig_predict = svc.inference.predict_price

        def inverted_predict(df: pd.DataFrame, *args, **kwargs) -> pd.DataFrame:
            out = orig_predict(df, *args, **kwargs).copy()
            overrides = {
                "gasoline_e5_ron92_ii": 21000.0,
                "gasoline_e10_ron95_iii": 20800.0,
                "diesel_0001s_v": 19500.0,
                "diesel_005s_ii": 19200.0,
            }
            for pid, val in overrides.items():
                out.loc[out["product_id"] == pid, "y_pred"] = val
            return out

        monkeypatch.setattr(svc.inference, "predict_price", inverted_predict)

        # Full 4-product batch -> API & persisted forecast_log both enforce E5 < E10
        res = svc.predict_unified(
            product_ids=TARGET_PRODUCTS,
            target_effective_at_local="2026-01-08T15:00:00+07:00",
            brent_usd_per_barrel=76.5,
            brent_observation_date="2026-01-06",
            usd_vnd_rate=25420.0,
            fx_observation_date="2026-01-06",
            persist_to_log=True,
        )
        api_by_pid = {f["product_id"]: f["scenario_no_bog"]["predicted_price"] for f in res["forecasts"]}
        assert api_by_pid["gasoline_e5_ron92_ii"] < api_by_pid["gasoline_e10_ron95_iii"]
        assert api_by_pid["gasoline_e5_ron92_ii"] == 20899.5
        assert api_by_pid["gasoline_e10_ron95_iii"] == 20900.5
        assert api_by_pid["diesel_0001s_v"] == 19500.0
        assert api_by_pid["diesel_005s_ii"] == 19200.0

        store = ForecastLogStore(db_path)
        db_by_pid = {r["product_id"]: r["scenario_no_bog"] for r in store.list_forecasts(limit=20)}
        assert db_by_pid == api_by_pid

        # Single-product batch -> does not alter E5 and does not create E10
        res_single = svc.predict_unified(
            product_ids=["gasoline_e5_ron92_ii"],
            target_effective_at_local="2026-01-08T15:00:00+07:00",
            brent_usd_per_barrel=76.5,
            brent_observation_date="2026-01-06",
            usd_vnd_rate=25420.0,
            fx_observation_date="2026-01-06",
            persist_to_log=False,
        )
        assert [f["product_id"] for f in res_single["forecasts"]] == ["gasoline_e5_ron92_ii"]
        assert res_single["forecasts"][0]["scenario_no_bog"]["predicted_price"] == 21000.0
    finally:
        svc.close()


def test_forecast_changes_when_brent_or_fx_input_changes_and_history_returns_all_points(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in ("PETROTWIN_DB_HOST", "PETROTWIN_DB_USER", "PETROTWIN_DB_PASSWORD"):
        monkeypatch.delenv(var, raising=False)

    cfg_path, _, _, _, _ = _write_temp_env(tmp_path)
    svc = PetroTwinForecastService(config_path=cfg_path, repo_root=REPO_ROOT, auto_load=True)
    try:
        base = svc.predict_unified(
            product_ids=["gasoline_e5_ron92_ii", "diesel_005s_ii"],
            target_effective_at_local="2026-01-08T15:00:00+07:00",
            brent_usd_per_barrel=70.0,
            brent_observation_date="2026-01-06",
            usd_vnd_rate=25000.0,
            fx_observation_date="2026-01-06",
            persist_to_log=True,
        )
        brent_shock = svc.predict_unified(
            product_ids=["gasoline_e5_ron92_ii", "diesel_005s_ii"],
            target_effective_at_local="2026-01-15T15:00:00+07:00",
            brent_usd_per_barrel=98.0,
            brent_observation_date="2026-01-13",
            usd_vnd_rate=25000.0,
            fx_observation_date="2026-01-13",
            persist_to_log=True,
        )
        fx_shock = svc.predict_unified(
            product_ids=["gasoline_e5_ron92_ii", "diesel_005s_ii"],
            target_effective_at_local="2026-01-22T15:00:00+07:00",
            brent_usd_per_barrel=70.0,
            brent_observation_date="2026-01-20",
            usd_vnd_rate=26900.0,
            fx_observation_date="2026-01-20",
            persist_to_log=True,
        )

        p_base = base["forecasts"][0]["scenario_no_bog"]["predicted_price"]
        p_brent = brent_shock["forecasts"][0]["scenario_no_bog"]["predicted_price"]
        p_fx = fx_shock["forecasts"][0]["scenario_no_bog"]["predicted_price"]
        assert p_brent != p_base
        assert p_fx != p_base

        # Full history API returns ALL 3 persisted forecasts for gasoline_e5_ron92_ii,
        # filtered strictly by product_id and sorted ascending by target timestamp.
        hist = svc.get_forecast_history(product_id="gasoline_e5_ron92_ii")
        assert hist["product_id"] == "gasoline_e5_ron92_ii"
        assert len(hist["official_actuals"]) > 40
        assert all(p["product_id"] == "gasoline_e5_ron92_ii" for p in hist["official_actuals"])
        cf = hist["continuous_forecasts"]
        assert len(cf) == 3
        assert all(r["product_id"] == "gasoline_e5_ron92_ii" for r in cf)
        targets = [r["target_effective_at_local"] for r in cf]
        assert targets == sorted(targets)
    finally:
        svc.close()
