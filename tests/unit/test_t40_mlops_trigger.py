"""Dedicated T40 MLOps trigger, deduplication, locking, retry, and workflow tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from petrotwin.collectors.locks import file_lock
from petrotwin.monitoring import trigger_cli
from petrotwin.monitoring.mlops import (
    MarketChangeTrigger,
    ModelPackageRegistry,
    load_mlops_config,
)


def _write_mlops_cfg(
    tmp_path: Path,
    *,
    brent_csv: Path,
    fx_csv: Path,
    auto_retrain: bool = False,
    lock_name: str = "forecast_trigger",
    retry_max_attempts: int = 3,
    retry_backoff_seconds: float = 0.01,
) -> Path:
    cfg = {
        "schema_version": "petrotwin-mlops-v1",
        "package": {
            "registry_path": str(tmp_path / "registry.json"),
            "default_package_id": "petrotwin-m4-v1",
            "default_package_dir": str(tmp_path / "pkg"),
            "package_config_path": "configs/model_package.yaml",
            "default_model_role": "primary",
            "fallback_model_role": "backup",
        },
        "data": {
            "processed_dir": str(tmp_path / "processed"),
            "current_pointer": str(tmp_path / "processed" / "current.json"),
            "raw_brent_path": str(brent_csv),
            "raw_fx_path": str(fx_csv),
            "raw_domestic_path": str(tmp_path / "dom.csv"),
            "raw_comeco_path": str(tmp_path / "comeco.csv"),
        },
        "trigger": {
            "state_path": str(tmp_path / "trigger_state.json"),
            "lock_name": lock_name,
            "retry_max_attempts": retry_max_attempts,
            "retry_backoff_seconds": retry_backoff_seconds,
            "watched_sources": ["brent", "fx"],
            "skip_when_unchanged": True,
            "default_products": [
                "gasoline_e10_ron95_iii",
                "gasoline_e5_ron92_ii",
                "diesel_0001s_v",
                "diesel_005s_ii",
            ],
        },
        "retrain_policy": {
            "auto_retrain_on_new_data": auto_retrain,
            "min_official_periods_between_retrains": 4,
            "mae_threshold_vnd": 450.0,
            "rmse_threshold_vnd": 600.0,
            "min_reconciled_records_for_error_trigger": 8,
            "require_human_approval": True,
        },
        "monitoring": {
            "db_path": str(tmp_path / "forecast_log.db"),
            "brent_max_age_days": 5,
            "fx_max_age_days": 5,
            "domestic_max_age_days": 14,
            "timezone": "Asia/Ho_Chi_Minh",
        },
        "logging": {
            "level": "INFO",
            "log_file": str(tmp_path / "mlops.log"),
            "structured_json": True,
        },
    }
    cfg_path = tmp_path / "mlops.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return cfg_path


def _seed_market_csvs(tmp_path: Path) -> tuple[Path, Path]:
    brent_csv = tmp_path / "brent.csv"
    fx_csv = tmp_path / "fx.csv"
    brent_csv.write_text("date,value\n2026-01-01,75.0\n", encoding="utf-8")
    fx_csv.write_text("date,value\n2026-01-01,25400.0\n", encoding="utf-8")
    return brent_csv, fx_csv


def test_t40_trigger_fx_only_change(tmp_path: Path) -> None:
    brent_csv, fx_csv = _seed_market_csvs(tmp_path)
    trigger = MarketChangeTrigger(
        state_path=tmp_path / "trigger_state.json",
        brent_csv=brent_csv,
        fx_csv=fx_csv,
    )

    first = trigger.evaluate()
    assert first.should_trigger is True
    trigger.record_triggered(first.snapshot, forecast_batch_id="batch-init")

    # Update FX only -> triggers once with ["fx"]
    fx_csv.write_text("date,value\n2026-01-01,25400.0\n2026-01-02,25510.0\n", encoding="utf-8")
    second = trigger.evaluate()
    assert second.should_trigger is True
    assert second.changed_sources == ["fx"]
    assert second.reason == "market_data_changed_fx"
    assert second.snapshot.trigger_fingerprint != first.snapshot.trigger_fingerprint


def test_t40_trigger_brent_and_fx_combined_single_batch(tmp_path: Path) -> None:
    brent_csv, fx_csv = _seed_market_csvs(tmp_path)
    trigger = MarketChangeTrigger(
        state_path=tmp_path / "trigger_state.json",
        brent_csv=brent_csv,
        fx_csv=fx_csv,
    )
    first = trigger.evaluate()
    trigger.record_triggered(first.snapshot, forecast_batch_id="batch-1")

    # Update both Brent and FX in one cycle -> single trigger decision covering both
    brent_csv.write_text("date,value\n2026-01-01,75.0\n2026-01-02,78.2\n", encoding="utf-8")
    fx_csv.write_text("date,value\n2026-01-01,25400.0\n2026-01-02,25600.0\n", encoding="utf-8")

    decision = trigger.evaluate()
    assert decision.should_trigger is True
    assert decision.changed_sources == ["brent", "fx"]
    assert decision.reason == "market_data_changed_brent_and_fx"

    trigger.record_triggered(decision.snapshot, forecast_batch_id="batch-2")
    # Re-evaluating immediately skips -> guarantees 1 batch, not 2
    after = trigger.evaluate()
    assert after.should_trigger is False
    assert after.reason == "unchanged_brent_and_fx_skipped"


def test_t40_explicit_changed_sources_deduplicates_by_fingerprint(tmp_path: Path) -> None:
    brent_csv, fx_csv = _seed_market_csvs(tmp_path)
    trigger = MarketChangeTrigger(
        state_path=tmp_path / "trigger_state.json",
        brent_csv=brent_csv,
        fx_csv=fx_csv,
    )

    # First explicit dispatch triggers (no prior state)
    d1 = trigger.evaluate(explicit_changed_sources=["brent"])
    assert d1.should_trigger is True
    assert d1.changed_sources == ["brent"]
    assert d1.reason == "t14_event_changed_brent"
    trigger.record_triggered(d1.snapshot, forecast_batch_id="batch-explicit-1")

    # Verify trigger_fingerprint was persisted in trigger_state.json
    saved_state = json.loads((tmp_path / "trigger_state.json").read_text(encoding="utf-8"))
    assert saved_state["trigger_fingerprint"] == d1.snapshot.trigger_fingerprint

    # Duplicate explicit dispatch with identical snapshot MUST skip
    d_dup = trigger.evaluate(explicit_changed_sources=["brent"])
    assert d_dup.should_trigger is False
    assert d_dup.changed_sources == []
    assert d_dup.reason == "t14_event_duplicate_snapshot_skipped"

    # Explicit domestic_fuel only MUST skip
    d_dom = trigger.evaluate(explicit_changed_sources=["domestic_fuel"])
    assert d_dom.should_trigger is False
    assert d_dom.reason == "t14_event_no_brent_or_fx_change"


def test_t40_explicit_changed_sources_filters_to_actually_changed(tmp_path: Path) -> None:
    brent_csv, fx_csv = _seed_market_csvs(tmp_path)
    trigger = MarketChangeTrigger(
        state_path=tmp_path / "trigger_state.json",
        brent_csv=brent_csv,
        fx_csv=fx_csv,
    )
    d1 = trigger.evaluate()
    trigger.record_triggered(d1.snapshot, forecast_batch_id="batch-1")

    # Only FX changes in CSV, even though event lists both brent and fx
    fx_csv.write_text("date,value\n2026-01-01,25400.0\n2026-01-03,25550.0\n", encoding="utf-8")
    d2 = trigger.evaluate(explicit_changed_sources=["brent", "fx"])
    assert d2.should_trigger is True
    assert d2.changed_sources == ["fx"]
    assert d2.reason == "t14_event_changed_fx"


def test_t40_trigger_cli_lock_contention_skips_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brent_csv, fx_csv = _seed_market_csvs(tmp_path)
    cfg_path = _write_mlops_cfg(
        tmp_path, brent_csv=brent_csv, fx_csv=fx_csv, lock_name="test_t40_lock"
    )
    monkeypatch.setenv("PETROTWIN_LOCK_DIR", str(tmp_path / "locks"))

    called = False

    def _should_not_run(_cfg_path: str) -> Any:
        nonlocal called
        called = True
        raise AssertionError("Forecast service must not run when lock is busy")

    monkeypatch.setattr(trigger_cli, "_create_forecast_service", _should_not_run)

    with file_lock("test_t40_lock", non_blocking=True) as held:
        assert held is True
        rc = trigger_cli.main(["--config", str(cfg_path)])

    assert rc == 0
    assert called is False
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "skipped_lock_busy"
    assert payload["should_trigger"] is False
    assert payload["executed_forecasts"] == 0
    assert not (tmp_path / "trigger_state.json").exists()


def test_t40_trigger_cli_transient_failure_retries_and_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brent_csv, fx_csv = _seed_market_csvs(tmp_path)
    cfg_path = _write_mlops_cfg(
        tmp_path,
        brent_csv=brent_csv,
        fx_csv=fx_csv,
        lock_name="test_t40_retry",
        retry_max_attempts=3,
        retry_backoff_seconds=0.5,
    )
    monkeypatch.setenv("PETROTWIN_LOCK_DIR", str(tmp_path / "locks"))

    attempts = {"count": 0}
    recorded_fingerprints: list[str | None] = []
    slept: list[float] = []

    class _FlakyService:
        def run_triggered_batch(
            self,
            *,
            trigger_source: str,
            brent_usd_per_barrel: float | None,
            brent_observation_date: str | None,
            usd_vnd_rate: float | None,
            fx_observation_date: str | None,
            trigger_fingerprint: str | None = None,
        ) -> dict[str, Any]:
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise RuntimeError(f"transient failure #{attempts['count']}")
            recorded_fingerprints.append(trigger_fingerprint)
            return {
                "batch_id": "batch-recovered-1",
                "forecasts": [{"product_id": "gasoline_e10_ron95_iii"}],
            }

    monkeypatch.setattr(trigger_cli, "_create_forecast_service", lambda _p: _FlakyService())

    rc = trigger_cli.main(["--config", str(cfg_path)], sleep_fn=slept.append)

    assert rc == 0
    assert attempts["count"] == 3
    assert slept == [0.5, 1.0]
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "success"
    assert payload["batch_id"] == "batch-recovered-1"
    assert payload["executed_forecasts"] == 1
    assert payload["retry_count"] == 2
    assert recorded_fingerprints == [payload["trigger_fingerprint"]]

    # Trigger state MUST be persisted only after success
    state = json.loads((tmp_path / "trigger_state.json").read_text(encoding="utf-8"))
    assert state["last_forecast_batch_id"] == "batch-recovered-1"
    assert state["trigger_fingerprint"] == payload["trigger_fingerprint"]


def test_t40_trigger_cli_permanent_failure_no_retry_preserves_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brent_csv, fx_csv = _seed_market_csvs(tmp_path)
    cfg_path = _write_mlops_cfg(
        tmp_path,
        brent_csv=brent_csv,
        fx_csv=fx_csv,
        lock_name="test_t40_perm",
        retry_max_attempts=3,
    )
    monkeypatch.setenv("PETROTWIN_LOCK_DIR", str(tmp_path / "locks"))

    attempts = {"count": 0}
    slept: list[float] = []

    class _PermanentFailService:
        def run_triggered_batch(self, **_kwargs: Any) -> dict[str, Any]:
            attempts["count"] += 1
            raise ValueError("invalid model schema")

    monkeypatch.setattr(trigger_cli, "_create_forecast_service", lambda _p: _PermanentFailService())

    rc = trigger_cli.main(["--config", str(cfg_path)], sleep_fn=slept.append)

    assert rc == 1
    assert attempts["count"] == 1  # No retries on permanent error
    assert slept == []
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "failed"
    assert payload["retry_count"] == 0
    assert "invalid model schema" in payload["error"]
    # Trigger state MUST NOT be mutated on failure
    assert not (tmp_path / "trigger_state.json").exists()

    # Structured JSON log file must exist and contain valid JSON lines
    log_lines = [
        line for line in (tmp_path / "mlops.log").read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(log_lines) >= 1
    parsed = [json.loads(line) for line in log_lines]
    assert any(entry.get("event") == "forecast_permanent_error" for entry in parsed)


def test_t40_trigger_cli_exhausted_retries_preserves_state_for_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brent_csv, fx_csv = _seed_market_csvs(tmp_path)
    cfg_path = _write_mlops_cfg(
        tmp_path,
        brent_csv=brent_csv,
        fx_csv=fx_csv,
        lock_name="test_t40_exhaust",
        retry_max_attempts=3,
        retry_backoff_seconds=0.1,
    )
    monkeypatch.setenv("PETROTWIN_LOCK_DIR", str(tmp_path / "locks"))

    slept: list[float] = []

    class _AlwaysTransientFail:
        def run_triggered_batch(self, **_kwargs: Any) -> dict[str, Any]:
            raise TimeoutError("backend timed out")

    monkeypatch.setattr(trigger_cli, "_create_forecast_service", lambda _p: _AlwaysTransientFail())
    rc1 = trigger_cli.main(["--config", str(cfg_path)], sleep_fn=slept.append)
    out1 = json.loads(capsys.readouterr().out)

    assert rc1 == 1
    assert out1["status"] == "failed"
    assert out1["retry_count"] == 2
    assert len(slept) == 2
    assert not (tmp_path / "trigger_state.json").exists()

    # Subsequent run recovers cleanly because state was not mutated
    class _HealthyService:
        def run_triggered_batch(self, **_kwargs: Any) -> dict[str, Any]:
            return {
                "batch_id": "batch-after-recovery",
                "forecasts": [{"product_id": "gasoline_e10_ron95_iii"}],
            }

    monkeypatch.setattr(trigger_cli, "_create_forecast_service", lambda _p: _HealthyService())
    rc2 = trigger_cli.main(["--config", str(cfg_path)], sleep_fn=slept.append)
    out2 = json.loads(capsys.readouterr().out)

    assert rc2 == 0
    assert out2["status"] == "success"
    assert out2["batch_id"] == "batch-after-recovery"
    assert (tmp_path / "trigger_state.json").exists()


def test_t40_manifest_sha256_crlf_normalized(tmp_path: Path) -> None:
    lf_dir = tmp_path / "pkg_lf"
    crlf_dir = tmp_path / "pkg_crlf"
    lf_dir.mkdir()
    crlf_dir.mkdir()

    manifest_text = json.dumps(
        {"package_id": "petrotwin-m4-v1", "package_version": "1.0.0", "roundtrip_verified": True},
        indent=2,
    ) + "\n"
    (lf_dir / "manifest.json").write_bytes(manifest_text.encode("utf-8"))
    (crlf_dir / "manifest.json").write_bytes(manifest_text.replace("\n", "\r\n").encode("utf-8"))

    _, digest_lf = ModelPackageRegistry.compute_manifest_sha256(lf_dir)
    _, digest_crlf = ModelPackageRegistry.compute_manifest_sha256(crlf_dir)
    assert digest_lf == digest_crlf


def test_t40_auto_retrain_policy_violation_blocks_trigger_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    brent_csv, fx_csv = _seed_market_csvs(tmp_path)
    bad_cfg = _write_mlops_cfg(tmp_path, brent_csv=brent_csv, fx_csv=fx_csv, auto_retrain=True)
    monkeypatch.setenv("PETROTWIN_LOCK_DIR", str(tmp_path / "locks"))

    with pytest.raises(ValueError, match="Policy violation"):
        load_mlops_config(bad_cfg)

    rc = trigger_cli.main(["--config", str(bad_cfg)])
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "failed"
    assert "Policy violation" in payload["error"]


def test_t40_workflow_yaml_wires_trigger_cli_and_mlops_config_defaults() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    workflow_path = repo_root / ".github" / "workflows" / "petrotwin-update.yml"
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))

    steps = workflow["jobs"]["update-data"]["steps"]
    step_names = [s.get("name", "") for s in steps]
    runner_idx = step_names.index("Run T14 collection and database publishing")
    trigger_idx = step_names.index("Run T40 forecast trigger and T41 reconciliation")
    confirm_idx = step_names.index("Confirm published dispatch state")

    assert runner_idx < trigger_idx < confirm_idx

    setup_py = next(s for s in steps if s.get("name") == "Set up Python")
    py_ver = str(setup_py["with"]["python-version"])
    assert py_ver == "3.13" or py_ver.startswith("3.13.")
    assert "Verify Python 3.13 runtime alignment" in step_names

    install_step = next(s for s in steps if s.get("name") == "Install dependencies")
    assert ".[collectors,mysql,models]" in install_step["run"]

    trigger_step = steps[trigger_idx]
    assert "python -m petrotwin.monitoring.trigger_cli" in trigger_step["run"]
    assert "--reconcile" in trigger_step["run"]
    assert "--changed-sources" in trigger_step["run"]

    cfg = load_mlops_config(repo_root / "configs" / "mlops.yaml")
    assert cfg["retrain_policy"]["auto_retrain_on_new_data"] is False
    assert cfg["trigger"]["lock_name"] == "forecast_trigger"
    assert cfg["trigger"]["retry_max_attempts"] == 3
    assert cfg["trigger"]["default_products"] == [
        "gasoline_e10_ron95_iii",
        "gasoline_e5_ron92_ii",
        "diesel_0001s_v",
        "diesel_005s_ii",
    ]
