"""Unified inference, monitoring, and data service for PetroTwin FastAPI backend (T44)."""

from __future__ import annotations

import inspect
import json
import logging
import sqlite3
import time
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from petrotwin.db.tidb import SQLAlchemyError, TiDBForecastLogStore, create_forecast_log_store
from petrotwin.models.explainability.explanation_layer import (
    build_automated_explanation,
    compute_fold_rank_stability,
)
from petrotwin.models.packaging.inference import PackageInference
from petrotwin.models.packaging.loader import LoadedModelPackage, load_model_package
from petrotwin.models.packaging.verification import build_synthetic_bog_features
from petrotwin.monitoring.artifact_store import (
    ArtifactChecksumError,
    ArtifactStoreError,
    ArtifactVersionMismatchError,
    S3ArtifactStore,
    compute_file_sha256,
    create_artifact_store,
)
from petrotwin.monitoring.forecast_log import ForecastLogRecord, ForecastLogStore
from petrotwin.monitoring.mlops import (
    DEFAULT_MLOPS_CONFIG,
    MarketChangeTrigger,
    MarketSnapshot,
    ModelPackageRegistry,
    load_mlops_config,
)
from petrotwin.monitoring.reconciler import (
    compute_data_freshness,
    compute_live_monitoring_metrics,
    load_official_prices,
    reconcile_forecasts_with_actuals,
)

logger = logging.getLogger("petrotwin.backend.service")

DISCLAIMER_TEXT = (
    "PetroTwin is an educational and research project. Forecasts are conditional estimates "
    "based on historical data and modeling assumptions — not official MOIT prices."
)

PRODUCT_UNITS: dict[str, str] = {
    "gasoline_ron95_iii": "VND/liter",
    "gasoline_ron95_iv": "VND/liter",
    "gasoline_e5_ron92_ii": "VND/liter",
    "gasoline_e10_ron95_iii": "VND/liter",
    "diesel_005s_ii": "VND/liter",
    "diesel_0001s_v": "VND/liter",
    "diesel_0005s_iv": "VND/liter",
    "kerosene_ko": "VND/liter",
    "fuel_oil_35s": "VND/kg",
}

GASOLINE_E5_PRODUCT_ID = "gasoline_e5_ron92_ii"
GASOLINE_E10_PRODUCT_ID = "gasoline_e10_ron95_iii"
MIN_GASOLINE_E5_E10_GAP_VND = 1.0


def enforce_gasoline_e5_below_e10(
    prices: dict[str, float],
    *,
    min_gap_vnd: float = MIN_GASOLINE_E5_E10_GAP_VND,
) -> tuple[dict[str, float], bool]:
    """Ensure E5 RON 92 < E10 RON 95 when BOTH gasoline products are present in a batch.

    Uses minimum-error symmetric midpoint projection so the distortion to model outputs
    is minimized while guaranteeing strict `E5 < E10`. Never alters diesel or other
    products and never creates a missing product when only one of the pair is present.
    """
    adjusted = {pid: round(float(val), 2) for pid, val in prices.items()}
    if GASOLINE_E5_PRODUCT_ID not in adjusted or GASOLINE_E10_PRODUCT_ID not in adjusted:
        return adjusted, False

    e5 = adjusted[GASOLINE_E5_PRODUCT_ID]
    e10 = adjusted[GASOLINE_E10_PRODUCT_ID]
    if e5 < e10:
        return adjusted, False

    midpoint = (e5 + e10) / 2.0
    half_gap = min_gap_vnd / 2.0
    new_e5 = round(max(1.0, midpoint - half_gap), 2)
    new_e10 = round(max(new_e5 + min_gap_vnd, midpoint + half_gap), 2)
    adjusted[GASOLINE_E5_PRODUCT_ID] = new_e5
    adjusted[GASOLINE_E10_PRODUCT_ID] = new_e10
    return adjusted, True


def _confidence_band(p_spend: float | None) -> str:
    if p_spend is None:
        return "unavailable"
    if p_spend >= 0.7:
        return "high"
    if p_spend >= 0.4:
        return "medium"
    return "low"


class PetroTwinForecastService:
    """Orchestrates verified T35 package inference, T40 MLOps, T41 logging, and T42 audit."""

    def __init__(
        self,
        *,
        config_path: str | Path = DEFAULT_MLOPS_CONFIG,
        repo_root: str | Path | None = None,
        auto_load: bool = True,
        artifact_store: S3ArtifactStore | None = None,
    ) -> None:
        self.repo_root = Path(repo_root) if repo_root else Path.cwd()
        cfg_file = Path(config_path)
        if not cfg_file.is_absolute():
            cfg_file = self.repo_root / cfg_file
        self.config_path = cfg_file
        self.cfg = load_mlops_config(self.config_path)

        self.registry = ModelPackageRegistry(self._resolve(self.cfg["package"]["registry_path"]))
        self.store: ForecastLogStore | TiDBForecastLogStore = create_forecast_log_store(
            self._resolve(self.cfg["monitoring"]["db_path"])
        )
        self.artifact_store: S3ArtifactStore | None = (
            artifact_store if artifact_store is not None else create_artifact_store()
        )
        self.trigger = MarketChangeTrigger(
            state_path=self._resolve(self.cfg["trigger"]["state_path"]),
            brent_csv=self._resolve(self.cfg["data"]["raw_brent_path"]),
            fx_csv=self._resolve(self.cfg["data"]["raw_fx_path"]),
        )

        self.package: LoadedModelPackage | None = None
        self.inference: PackageInference | None = None
        self._pkg_config: dict[str, Any] | None = None
        self._dev_history: pd.DataFrame | None = None
        self._fold_stability_cache: dict[str, Any] | None = None
        self._fold_stability_loaded: bool = False
        self._load_error: str | None = None
        self._active_artifact_uri: str | None = None
        self._rollback_info: dict[str, Any] | None = None

        if auto_load:
            self.load_active_package()

    def close(self) -> None:
        """Release database pool/resources cleanly during graceful shutdown."""
        self.store.close()

    def _using_tidb(self) -> bool:
        return isinstance(self.store, TiDBForecastLogStore)

    def _fetch_tidb_latest_domestic_effective_at(self) -> datetime:
        assert isinstance(self.store, TiDBForecastLogStore)
        try:
            latest_dt = self.store.get_latest_domestic_effective_at()
        except (SQLAlchemyError, OSError, ValueError, TypeError) as exc:
            logger.error(
                "TiDB read query failed on v_current_fuel_price_observation (%s)",
                type(exc).__name__,
            )
            raise RuntimeError(
                "TiDB domestic fuel price query failed on v_current_fuel_price_observation "
                f"({type(exc).__name__})."
            ) from exc
        if latest_dt is None:
            raise RuntimeError(
                "TiDB view v_current_fuel_price_observation returned no domestic fuel price observations."
            )
        return latest_dt

    def _fetch_tidb_latest_domestic_prices(self) -> dict[str, dict[str, Any]]:
        assert isinstance(self.store, TiDBForecastLogStore)
        try:
            rows = self.store.list_latest_domestic_prices()
        except (SQLAlchemyError, OSError, ValueError, TypeError) as exc:
            logger.error(
                "TiDB read query failed on v_current_fuel_price_observation (%s)",
                type(exc).__name__,
            )
            raise RuntimeError(
                "TiDB domestic fuel price query failed on v_current_fuel_price_observation "
                f"({type(exc).__name__})."
            ) from exc
        if not rows:
            raise RuntimeError(
                "TiDB view v_current_fuel_price_observation returned no domestic fuel price observations."
            )
        return {
            row["product_id"]: {
                "product_id": row["product_id"],
                "unit_code": row["unit_code"] or PRODUCT_UNITS.get(row["product_id"], "VND/liter"),
                "latest_price": float(row["latest_price"]),
                "latest_effective_at_local": str(row["latest_effective_at_local"]),
            }
            for row in rows
        }

    def _fetch_tidb_current_domestic_observations(
        self,
        *,
        product_id: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        assert isinstance(self.store, TiDBForecastLogStore)
        try:
            rows = self.store.list_current_domestic_observations(
                product_id=product_id,
                limit=limit,
            )
        except (SQLAlchemyError, OSError, ValueError, TypeError) as exc:
            logger.error(
                "TiDB read query failed on v_current_fuel_price_observation/v_current_fuel_market_panel (%s)",
                type(exc).__name__,
            )
            raise RuntimeError(
                "TiDB domestic fuel history query failed on v_current_fuel_price_observation "
                f"({type(exc).__name__})."
            ) from exc
        if not rows:
            if product_id is None:
                raise RuntimeError(
                    "TiDB view v_current_fuel_price_observation returned no domestic fuel price observations."
                )
            # Distinguish an empty view (service error) from a product filter with no rows
            self._fetch_tidb_latest_domestic_effective_at()
        return rows

    def _fetch_tidb_latest_market_observations(self) -> dict[str, dict[str, Any]]:
        assert isinstance(self.store, TiDBForecastLogStore)
        try:
            obs = self.store.get_latest_market_observations()
        except (SQLAlchemyError, OSError, ValueError, TypeError) as exc:
            logger.error(
                "TiDB read query failed on v_current_market_observation (%s)",
                type(exc).__name__,
            )
            raise RuntimeError(
                "TiDB market observation query failed on v_current_market_observation "
                f"({type(exc).__name__})."
            ) from exc
        if "brent_dated_usd_bbl" not in obs or "usd_vnd_sbv_reference" not in obs:
            raise RuntimeError(
                "TiDB view v_current_market_observation is missing required Brent or USD/VND observations."
            )
        return obs

    def _read_current_market_snapshot(self) -> MarketSnapshot:
        if self._using_tidb():
            obs = self._fetch_tidb_latest_market_observations()
            brent = obs["brent_dated_usd_bbl"]
            fx = obs["usd_vnd_sbv_reference"]
            brent_date = str(brent["observation_date"])
            brent_val = float(brent["value"])
            fx_date = str(fx["observation_date"])
            fx_val = float(fx["value"])
            return MarketSnapshot(
                brent_date=brent_date,
                brent_value=brent_val,
                brent_fingerprint=f"tidb:{brent_date}:{brent_val}",
                fx_date=fx_date,
                fx_value=fx_val,
                fx_fingerprint=f"tidb:{fx_date}:{fx_val}",
            )
        return self.trigger.read_current_snapshot()

    def _resolve(self, rel_or_abs: str | Path) -> Path:
        p = Path(rel_or_abs)
        return p if p.is_absolute() else (self.repo_root / p)

    def _load_package_config(self) -> dict[str, Any]:
        if self._pkg_config is None:
            pkg_cfg_path = self._resolve(self.cfg["package"]["package_config_path"])
            self._pkg_config = yaml.safe_load(pkg_cfg_path.read_text(encoding="utf-8"))
        return self._pkg_config

    def _load_dev_history(self) -> pd.DataFrame:
        if self._dev_history is None:
            official = load_official_prices(self._resolve(self.cfg["data"]["processed_dir"]))
            # Keep development period (< 2026-01-01) so BOG feature builder matches T35 training scope
            dev = official[official["effective_at_dt"].dt.year < 2026].copy()
            # Ensure stabilization fund columns exist for build_synthetic_bog_features
            ann_path = self._resolve("data/manual/stabilization_fund_annotations.csv")
            if (
                "stabilization_fund_subsidy" not in dev.columns
                and ann_path.exists()
            ):
                ann = pd.read_csv(ann_path)
                join_keys = [
                    c for c in ("product_id", "effective_at_local") if c in ann.columns and c in dev.columns
                ]
                if len(join_keys) == 2:
                    extra_cols = [
                        c
                        for c in (
                            "stabilization_fund_subsidy",
                            "stabilization_fund_subsidy_amount",
                            "stabilization_fund_subsidy_unit",
                        )
                        if c in ann.columns and c not in dev.columns
                    ]
                    if extra_cols:
                        dev = dev.merge(
                            ann[join_keys + extra_cols].drop_duplicates(subset=join_keys),
                            on=join_keys,
                            how="left",
                        )
            dev["effective_at_local"] = dev["effective_at_dt"]
            self._dev_history = dev
        return self._dev_history

    def _materialize_registry_entry(self, entry: dict[str, Any]) -> Path:
        """Resolve and strictly verify a model_registry entry (remote S3/R2 or local directory)."""
        artifact_uri = str(entry.get("artifact_uri") or "").strip()
        expected_package_id = str(entry.get("package_id") or "").strip()
        expected_package_version = str(entry.get("package_version") or "").strip()
        expected_manifest_sha = str(entry.get("manifest_sha256") or "").strip().lower() or None

        if artifact_uri:
            expected_artifact_sha = str(entry.get("artifact_sha256") or "").strip().lower()
            if not expected_artifact_sha:
                raise ArtifactChecksumError(
                    f"Registry entry for {expected_package_id}@{expected_package_version} "
                    "is missing required artifact_sha256."
                )
            if self.artifact_store is None:
                raise ArtifactStoreError(
                    f"Active model {expected_package_id}@{expected_package_version} references "
                    f"remote artifact {artifact_uri}, but PETROTWIN_ARTIFACT_* store is not configured."
                )
            return self.artifact_store.download_and_verify_package(
                artifact_uri=artifact_uri,
                expected_sha256=expected_artifact_sha,
                expected_package_id=expected_package_id,
                expected_package_version=expected_package_version,
                expected_manifest_sha256=expected_manifest_sha,
            )

        pkg_dir = self._resolve(entry["package_dir"])
        manifest_path = pkg_dir / "manifest.json"
        if not manifest_path.is_file():
            raise ArtifactStoreError(f"Local model package manifest not found at {manifest_path}")
        if expected_manifest_sha is not None:
            actual_manifest_sha = compute_file_sha256(manifest_path).lower()
            if actual_manifest_sha != expected_manifest_sha:
                raise ArtifactChecksumError(
                    f"Local manifest SHA-256 mismatch at {manifest_path}: "
                    f"expected {expected_manifest_sha}, got {actual_manifest_sha}"
                )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        actual_id = str(manifest.get("package_id") or "")
        actual_ver = str(manifest.get("package_version") or "")
        if expected_package_id and actual_id != expected_package_id:
            raise ArtifactVersionMismatchError(
                f"Local package_id mismatch: expected {expected_package_id!r}, got {actual_id!r}"
            )
        if expected_package_version and actual_ver != expected_package_version:
            raise ArtifactVersionMismatchError(
                f"Local package_version mismatch: expected {expected_package_version!r}, got {actual_ver!r}"
            )
        return pkg_dir

    def _activate_loaded_package(
        self,
        pkg_dir: Path,
        *,
        artifact_uri: str | None = None,
        auto_register_local: bool = False,
        expected_package_id: str | None = None,
        expected_package_version: str | None = None,
    ) -> None:
        self.package = load_model_package(
            pkg_dir,
            trusted=True,
            expected_package_id=expected_package_id,
            expected_package_version=expected_package_version,
        )
        self.inference = PackageInference(self.package)
        self._active_artifact_uri = artifact_uri
        if auto_register_local:
            self.registry.register_and_promote(
                pkg_dir, notes="Auto-registered default verified T35 package."
            )
        self._load_error = None

    def load_active_package(self) -> bool:
        """Load the active verified model package into memory with SHA-256 verification and rollback."""
        try:
            db_active: dict[str, Any] | None = None
            if hasattr(self.store, "get_active_model_registry_entry"):
                try:
                    db_active = self.store.get_active_model_registry_entry()
                except (SQLAlchemyError, sqlite3.Error, OSError, ValueError):
                    db_active = None

            if db_active is not None:
                try:
                    pkg_dir = self._materialize_registry_entry(db_active)
                    self._activate_loaded_package(
                        pkg_dir,
                        artifact_uri=str(db_active.get("artifact_uri") or "") or None,
                        expected_package_id=str(db_active.get("package_id") or "") or None,
                        expected_package_version=str(db_active.get("package_version") or "") or None,
                    )
                    self._rollback_info = None
                    return True
                except (
                    ArtifactStoreError,
                    ArtifactChecksumError,
                    ArtifactVersionMismatchError,
                    OSError,
                    ValueError,
                    RuntimeError,
                    json.JSONDecodeError,
                ) as active_exc:
                    logger.error(
                        "Active model package failed verification/load "
                        "(package_id=%s, version=%s, artifact_uri=%s): %s — attempting rollback",
                        db_active.get("package_id"),
                        db_active.get("package_version"),
                        db_active.get("artifact_uri"),
                        active_exc,
                    )
                    # Rollback Step 1: Try previous Champion recorded in persistent model_registry
                    if hasattr(self.store, "get_previous_model_registry_entry"):
                        try:
                            prev_entry = self.store.get_previous_model_registry_entry()
                        except (SQLAlchemyError, sqlite3.Error, OSError, ValueError):
                            prev_entry = None
                        if prev_entry is not None:
                            try:
                                prev_dir = self._materialize_registry_entry(prev_entry)
                                self._activate_loaded_package(
                                    prev_dir,
                                    artifact_uri=str(prev_entry.get("artifact_uri") or "") or None,
                                    expected_package_id=str(prev_entry.get("package_id") or "") or None,
                                    expected_package_version=(
                                        str(prev_entry.get("package_version") or "") or None
                                    ),
                                )
                                self._rollback_info = {
                                    "rolled_back_from_package_id": db_active.get("package_id"),
                                    "rolled_back_from_version": db_active.get("package_version"),
                                    "restored_package_id": prev_entry.get("package_id"),
                                    "restored_package_version": prev_entry.get("package_version"),
                                    "source": "persistent_registry_previous",
                                    "reason": f"{type(active_exc).__name__}: {active_exc}",
                                }
                                logger.warning(
                                    "Automatic rollback succeeded: restored previous Champion %s@%s",
                                    prev_entry.get("package_id"),
                                    prev_entry.get("package_version"),
                                )
                                return True
                            except (
                                ArtifactStoreError,
                                ArtifactChecksumError,
                                ArtifactVersionMismatchError,
                                OSError,
                                ValueError,
                                RuntimeError,
                                json.JSONDecodeError,
                            ) as prev_exc:
                                logger.error(
                                    "Previous Champion from persistent registry also failed: %s",
                                    prev_exc,
                                )

                    # Rollback Step 2: Local verified Champion fallback (only if distinct from failed path)
                    local_entry = self.registry.get_active()
                    fallback_dir = (
                        self._resolve(local_entry["package_dir"])
                        if local_entry is not None
                        else self._resolve(self.cfg["package"]["default_package_dir"])
                    )
                    failed_local_dir = (
                        self._resolve(db_active["package_dir"])
                        if not db_active.get("artifact_uri") and db_active.get("package_dir")
                        else None
                    )
                    if (
                        (fallback_dir / "manifest.json").is_file()
                        and fallback_dir != failed_local_dir
                    ):
                        self._activate_loaded_package(fallback_dir, artifact_uri=None)
                        self._rollback_info = {
                            "rolled_back_from_package_id": db_active.get("package_id"),
                            "rolled_back_from_version": db_active.get("package_version"),
                            "restored_package_id": self.package.package_id if self.package else None,
                            "restored_package_version": (
                                self.package.package_version if self.package else None
                            ),
                            "source": "local_verified_champion",
                            "reason": f"{type(active_exc).__name__}: {active_exc}",
                        }
                        logger.warning(
                            "Automatic rollback succeeded via local verified Champion at %s",
                            fallback_dir,
                        )
                        return True

                    self.package = None
                    self.inference = None
                    self._load_error = f"{type(active_exc).__name__}: {active_exc}"
                    return False

            # Local-only mode (SQLite dev or fresh DB without persistent model_registry rows)
            local_active = self.registry.get_active()
            if local_active is not None:
                pkg_dir = self._resolve(local_active["package_dir"])
            else:
                pkg_dir = self._resolve(self.cfg["package"]["default_package_dir"])

            if not (pkg_dir / "manifest.json").exists():
                self._load_error = (
                    f"Model package not found at {pkg_dir}. "
                    "Build it with: python -m petrotwin.models.packaging.builder"
                )
                logger.warning(self._load_error)
                return False

            self._activate_loaded_package(
                pkg_dir,
                artifact_uri=None,
                auto_register_local=(local_active is None),
            )
            self._rollback_info = None
            return True
        except Exception as exc:
            self.package = None
            self.inference = None
            self._load_error = str(exc)
            logger.exception("Failed to load active model package")
            return False

    def ensure_ready(self) -> None:
        if (self.package is None or self.inference is None) and not self.load_active_package():
            raise RuntimeError(self._load_error or "Model package not loaded.")

    def _resolve_dataset_run_id(self) -> str | None:
        if self.package is None:
            return None
        dataset_meta = self.package.manifest.get("dataset", {})
        run_id = (
            dataset_meta.get("dataset_run_id")
            or dataset_meta.get("run_id")
            or dataset_meta.get("provenance", {}).get("dataset_run_id")
        )
        return str(run_id) if run_id else None

    def _detect_registry_drift(self) -> dict[str, Any]:
        """Detect mismatch between persistent DB active model_registry entry and loaded runtime model."""
        db_active: dict[str, Any] | None = None
        if hasattr(self.store, "get_active_model_registry_entry"):
            try:
                db_active = self.store.get_active_model_registry_entry()
            except (SQLAlchemyError, sqlite3.Error, OSError, ValueError):
                db_active = None

        reg_id = str(db_active["package_id"]) if db_active and db_active.get("package_id") else None
        reg_ver = (
            str(db_active["package_version"])
            if db_active and db_active.get("package_version")
            else None
        )
        rollback_active = self._rollback_info is not None
        drift_detected = rollback_active
        warning: str | None = None

        if (
            self.package is not None
            and db_active is not None
            and (reg_id != self.package.package_id or reg_ver != self.package.package_version)
        ):
                drift_detected = True
                warning = (
                    f"Registry/runtime version drift: model_registry active is "
                    f"{reg_id}@{reg_ver} while runtime is serving "
                    f"{self.package.package_id}@{self.package.package_version}."
                )
        if rollback_active and self._rollback_info is not None:
            rb_msg = (
                f"Automatic rollback active (restored {self._rollback_info.get('restored_package_id')}"
                f"@{self._rollback_info.get('restored_package_version')} from "
                f"{self._rollback_info.get('source')}; reason={self._rollback_info.get('reason')})."
            )
            warning = f"{warning} {rb_msg}".strip() if warning else rb_msg

        if drift_detected and warning:
            logger.warning(warning)

        return {
            "rollback_active": rollback_active,
            "registry_drift_detected": drift_detected,
            "registry_active_package_id": reg_id,
            "registry_active_package_version": reg_ver,
            "registry_drift_warning": warning,
        }

    def get_liveness(self) -> dict[str, Any]:
        """Process-only liveness check; never queries DB or upstream data sources."""
        return {
            "alive": True,
            "status": "alive",
            "service": "petrotwin-api",
            "checked_at_utc": datetime.now(UTC).isoformat(),
        }

    def get_health(self) -> dict[str, Any]:
        loaded = self.package is not None and self.inference is not None
        manifest = self.package.manifest if self.package else {}
        models_meta = manifest.get("models", {})
        dataset_run_id = self._resolve_dataset_run_id()
        drift = self._detect_registry_drift()

        dependencies: dict[str, str] = {
            "model_package": "ok" if loaded else "unavailable",
        }
        any_stale = False
        freshness_error: str | None = None
        try:
            freshness = self.get_freshness()
            any_stale = bool(freshness.get("any_stale", False))
            dependencies["data_freshness"] = "stale" if any_stale else "ok"
        except Exception as exc:
            freshness_error = f"{type(exc).__name__}: {exc}"
            dependencies["data_freshness"] = "degraded"
            logger.warning("Health check freshness query failed: %s", freshness_error)

        db_ok = True
        try:
            self.store.ping()
            dependencies["database"] = "ok"
        except (OSError, RuntimeError, ValueError, sqlite3.Error, SQLAlchemyError) as exc:
            db_ok = False
            dependencies["database"] = "unavailable"
            logger.warning("Health check database ping failed: %s", type(exc).__name__)

        healthy = (
            loaded
            and db_ok
            and freshness_error is None
            and not drift["registry_drift_detected"]
        )
        status = "ok" if healthy else "degraded"
        return {
            "status": status,
            "service": "petrotwin-api",
            "checked_at_utc": datetime.now(UTC).isoformat(),
            "package_loaded": loaded,
            "package_id": self.package.package_id if self.package else None,
            "package_version": self.package.package_version if self.package else None,
            "primary_model_version": models_meta.get("primary", {}).get("model_version"),
            "backup_model_version": models_meta.get("backup", {}).get("model_version"),
            "dataset_run_id": dataset_run_id,
            "any_data_stale": any_stale,
            "freshness_error": freshness_error,
            "dependencies": dependencies,
            "rollback_active": drift["rollback_active"],
            "registry_drift_detected": drift["registry_drift_detected"],
            "registry_active_package_id": drift["registry_active_package_id"],
            "registry_active_package_version": drift["registry_active_package_version"],
            "registry_drift_warning": drift["registry_drift_warning"],
        }

    def get_readiness(self) -> dict[str, Any]:
        loaded = self.package is not None and self.inference is not None
        db_ok = True
        db_error: str | None = None
        if loaded:
            try:
                self.store.ping()
            except (OSError, RuntimeError, ValueError, sqlite3.Error, SQLAlchemyError) as exc:
                db_ok = False
                db_error = f"Forecast log database unavailable: {exc}"

        data_ok = True
        data_error: str | None = None
        if loaded and db_ok and self._using_tidb():
            try:
                self._fetch_tidb_latest_market_observations()
            except RuntimeError as exc:
                data_ok = False
                data_error = str(exc)

        drift = self._detect_registry_drift() if (loaded and db_ok) else {
            "rollback_active": self._rollback_info is not None,
            "registry_drift_detected": self._rollback_info is not None,
            "registry_drift_warning": None,
        }

        ready = loaded and db_ok and data_ok
        reason: str | None = None
        if not loaded:
            reason = self._load_error or "Model package not loaded."
        elif not db_ok:
            reason = db_error
        elif not data_ok:
            reason = data_error
        elif drift["registry_drift_detected"]:
            reason = drift["registry_drift_warning"]

        return {
            "ready": ready,
            "status": "ready" if ready else "not_ready",
            "service": "petrotwin-api",
            "checked_at_utc": datetime.now(UTC).isoformat(),
            "package_loaded": loaded,
            "package_id": self.package.package_id if self.package else None,
            "package_version": self.package.package_version if self.package else None,
            "reason": reason,
            "rollback_active": drift["rollback_active"],
            "registry_drift_detected": drift["registry_drift_detected"],
        }

    def get_freshness(self) -> dict[str, Any]:
        mon = self.cfg["monitoring"]
        if self._using_tidb():
            latest_domestic_dt = self._fetch_tidb_latest_domestic_effective_at()
            market_obs = self._fetch_tidb_latest_market_observations()
            brent = market_obs.get("brent_dated_usd_bbl")
            fx = market_obs.get("usd_vnd_sbv_reference")
            report = compute_data_freshness(
                brent_csv=self._resolve(self.cfg["data"]["raw_brent_path"]),
                fx_csv=self._resolve(self.cfg["data"]["raw_fx_path"]),
                domestic_csv=self._resolve(self.cfg["data"]["raw_domestic_path"]),
                brent_max_age_days=int(mon.get("brent_max_age_days", 5)),
                fx_max_age_days=int(mon.get("fx_max_age_days", 5)),
                domestic_max_age_days=int(mon.get("domestic_max_age_days", 14)),
                domestic_latest_override=latest_domestic_dt,
                use_domestic_override=True,
                domestic_source_origin="tidb:v_current_fuel_price_observation",
                brent_latest_override=brent["observation_date"] if brent else None,
                use_brent_override=True,
                brent_ingested_at_utc=brent.get("retrieved_at_utc") if brent else None,
                brent_source_origin="tidb:v_current_market_observation",
                fx_latest_override=fx["observation_date"] if fx else None,
                use_fx_override=True,
                fx_ingested_at_utc=fx.get("retrieved_at_utc") if fx else None,
                fx_source_origin="tidb:v_current_market_observation",
            )
        else:
            report = compute_data_freshness(
                brent_csv=self._resolve(self.cfg["data"]["raw_brent_path"]),
                fx_csv=self._resolve(self.cfg["data"]["raw_fx_path"]),
                domestic_csv=self._resolve(self.cfg["data"]["raw_domestic_path"]),
                brent_max_age_days=int(mon.get("brent_max_age_days", 5)),
                fx_max_age_days=int(mon.get("fx_max_age_days", 5)),
                domestic_max_age_days=int(mon.get("domestic_max_age_days", 14)),
            )

        summary_parts = []
        for src_name, meta in report.get("sources", {}).items():
            summary_parts.append(
                f"{src_name}[status={meta.get('status')}, latest={meta.get('latest_date')}, "
                f"ingested={meta.get('ingested_at_utc')}, trading_days={meta.get('trading_days_age')}, "
                f"age_days={meta.get('age_days')}, origin={meta.get('source_origin')}]"
            )
        log_fn = logger.warning if report.get("any_stale") else logger.info
        log_fn("Data freshness check: %s", " | ".join(summary_parts))
        return report

    def get_status(self) -> dict[str, Any]:
        freshness = self.get_freshness()
        monitoring = compute_live_monitoring_metrics(
            self.store, config_path=self.config_path
        )
        return {
            "health": self.get_health(),
            "registry": self.registry.get_status(),
            "freshness": freshness,
            "forecast_log_summary": monitoring["counts"],
            "retrain_policy": monitoring["retrain_policy"],
            "alerts": monitoring["alerts"],
            "load_error": self._load_error,
        }

    def _latest_domestic_prices(self) -> dict[str, dict[str, Any]]:
        if self._using_tidb():
            return self._fetch_tidb_latest_domestic_prices()
        official = load_official_prices(self._resolve(self.cfg["data"]["processed_dir"]))
        latest: dict[str, dict[str, Any]] = {}
        for pid, grp in official.groupby("product_id"):
            last = grp.sort_values("effective_at_dt").iloc[-1]
            latest[str(pid)] = {
                "product_id": str(pid),
                "unit_code": str(last.get("unit_code", PRODUCT_UNITS.get(str(pid), "VND/liter"))),
                "latest_price": float(last["price_value"]),
                "latest_effective_at_local": str(last["effective_at_local"]),
            }
        return latest

    def get_products_overview(self) -> dict[str, Any]:
        snapshot = self._read_current_market_snapshot()
        latest_prices = self._latest_domestic_prices()
        return {
            "products": sorted(latest_prices.values(), key=lambda x: x["product_id"]),
            "default_products": list(self.cfg["trigger"]["default_products"]),
            "latest_market": {
                "brent_usd_per_barrel": snapshot.brent_value,
                "brent_observation_date": snapshot.brent_date,
                "usd_vnd_rate": snapshot.fx_value,
                "fx_observation_date": snapshot.fx_date,
            },
        }

    def _load_fold_stability(self) -> dict[str, Any] | None:
        if not self._fold_stability_loaded:
            self._fold_stability_loaded = True
            stability_path = self.repo_root / "reports" / "t33" / "importance_per_fold.csv"
            if stability_path.is_file():
                try:
                    df = pd.read_csv(stability_path)
                    self._fold_stability_cache = compute_fold_rank_stability(df)
                except (OSError, ValueError, KeyError) as exc:
                    logger.warning("Unable to load fold rank stability (%s)", type(exc).__name__)
                    self._fold_stability_cache = None
        return self._fold_stability_cache

    def _default_target_timestamp(self) -> str:
        # Next Thursday 15:00+07:00 from the latest development date or current date
        tz_vn = timezone(timedelta(hours=7))
        now_vn = datetime.now(tz_vn)
        days_ahead = (3 - now_vn.weekday()) % 7
        if days_ahead == 0 and now_vn.hour >= 15:
            days_ahead = 7
        target = (now_vn + timedelta(days=days_ahead)).replace(
            hour=15, minute=0, second=0, microsecond=0
        )
        return target.isoformat()

    def predict_unified(
        self,
        *,
        product_ids: list[str] | None = None,
        target_effective_at_local: str | None = None,
        brent_usd_per_barrel: float | None = None,
        brent_observation_date: str | None = None,
        usd_vnd_rate: float | None = None,
        fx_observation_date: str | None = None,
        model_role: str = "primary",
        persist_to_log: bool = True,
        trigger_source: str = "api_on_demand",
        trigger_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        """Run unified price + BOG probability + BOG scenario inference."""
        t0 = time.perf_counter()
        self.ensure_ready()
        assert self.package is not None and self.inference is not None

        if model_role not in {"primary", "backup"}:
            raise ValueError(f"Unsupported model_role: {model_role}")

        snapshot = self._read_current_market_snapshot()
        brent_val = brent_usd_per_barrel if brent_usd_per_barrel is not None else snapshot.brent_value
        brent_date = (brent_observation_date or snapshot.brent_date or "").strip()
        fx_val = usd_vnd_rate if usd_vnd_rate is not None else snapshot.fx_value
        fx_date = (fx_observation_date or snapshot.fx_date or "").strip()

        if brent_val is None or brent_val <= 0:
            raise ValueError("Valid positive brent_usd_per_barrel is required.")
        if fx_val is None or fx_val <= 0:
            raise ValueError("Valid positive usd_vnd_rate is required.")
        if not brent_date:
            raise ValueError(
                "Valid brent_observation_date is required (neither provided in request nor available in market snapshot)."
            )
        if not fx_date:
            raise ValueError(
                "Valid fx_observation_date is required (neither provided in request nor available in market snapshot)."
            )

        selected_products = product_ids or list(self.cfg["trigger"]["default_products"])
        latest_prices = self._latest_domestic_prices()
        known_products = set(
            self.package.manifest["models"][model_role].get("history_products")
            or self.package.manifest["models"][model_role].get("known_products")
            or latest_prices.keys()
        )
        unknown = sorted(set(selected_products) - known_products)
        if unknown:
            raise ValueError(f"Unknown or unsupported product_ids: {unknown}")

        target_ts = target_effective_at_local or self._default_target_timestamp()

        rows = []
        for pid in selected_products:
            unit = latest_prices.get(pid, {}).get("unit_code", PRODUCT_UNITS.get(pid, "VND/liter"))
            rows.append(
                {
                    "product_id": pid,
                    "effective_at_local": target_ts,
                    "brent_usd_per_barrel": float(brent_val),
                    "usd_vnd_rate": float(fx_val),
                    "brent_observation_date": str(brent_date),
                    "fx_observation_date": str(fx_date),
                    "unit_code": unit,
                }
            )
        event_df = pd.DataFrame(rows)

        # 1. Price forecast (Scenario 1 - No BOG; core required component)
        prepared_event = self.inference.prepare_price_inputs(event_df)
        price_preds = self.inference.predict_price(prepared_event, role=model_role)

        # 2. BOG probability via T35 feature builder (isolated non-critical component)
        bog_features: pd.DataFrame | None = None
        bog_probs: pd.DataFrame | None = None
        bog_prob_error: str | None = None
        try:
            pkg_cfg = self._load_package_config()
            dev_history = self._load_dev_history()
            bog_features = build_synthetic_bog_features(pkg_cfg, dev_history, prepared_event)
            bog_probs = self.inference.predict_bog_probability(bog_features)
        except (RuntimeError, ValueError, KeyError, TypeError, LookupError, ArithmeticError, OSError) as exc:
            bog_prob_error = str(exc)
            logger.warning("BOG probability component unavailable: %s", bog_prob_error)

        # 3. BOG scenario (Scenario 2 - With BOG; isolated non-critical component)
        bog_scenarios: pd.DataFrame | None = None
        bog_scen_error: str | None = None
        try:
            scen_base = price_preds[
                ["product_id", "effective_at_local", "forecast_origin_local", "unit_code", "y_pred"]
            ].copy()
            if bog_probs is not None:
                bog_scen_input = scen_base.merge(
                    bog_probs[["product_id", "effective_at_local", "p_spend"]],
                    on=["product_id", "effective_at_local"],
                    how="left",
                )
            else:
                bog_scen_input = scen_base
                bog_scen_input["p_spend"] = np.nan
            bog_scenarios = self.inference.predict_bog_scenario(bog_scen_input)
        except (RuntimeError, ValueError, KeyError, TypeError, LookupError, ArithmeticError, OSError) as exc:
            bog_scen_error = str(exc)
            logger.warning("BOG scenario component unavailable: %s", bog_scen_error)

        # 4. Isolated, model-honest XAI (TreeSHAP for XGBoost only; never cross-model for SARIMAX)
        freshness_report: dict[str, Any] = {}
        try:
            freshness_report = self.get_freshness()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Freshness lookup skipped for explanation (%s)", type(exc).__name__)

        fold_stability = self._load_fold_stability()
        shap_local_df: pd.DataFrame | None = None
        shap_feature_df: pd.DataFrame | None = None
        shap_error: str | None = None
        try:
            shap_local_df, shap_feature_df = self.inference.explain_price(
                prepared_event,
                role=model_role,
                enforce_final_test_lock=False,
            )
        except Exception as exc:  # noqa: BLE001
            shap_error = str(exc) or f"{type(exc).__name__} during explanation."
            logger.warning("XAI explanation unavailable for role=%s (%s)", model_role, type(exc).__name__)

        batch_id = f"batch-{uuid.uuid4().hex[:12]}"
        forecasted_at_utc = datetime.now(UTC).isoformat()
        dataset_run_id = self._resolve_dataset_run_id() or "unknown"
        model_version = str(self.package.manifest["models"][model_role]["model_version"])

        inputs_used = {
            "target_effective_at_local": target_ts,
            "brent_usd_per_barrel": float(brent_val),
            "brent_observation_date": str(brent_date),
            "usd_vnd_rate": float(fx_val),
            "fx_observation_date": str(fx_date),
        }

        execution_duration_ms = max(0, round((time.perf_counter() - t0) * 1000))
        record_create_params = set(inspect.signature(ForecastLogRecord.create).parameters)

        # Central gasoline ordering invariant (E5 RON 92 < E10 RON 95) applied once
        # BEFORE both API response serialization and forecast_log persistence.
        raw_no_bog_prices = {
            pid: round(float(price_preds[price_preds["product_id"] == pid].iloc[0]["y_pred"]), 2)
            for pid in selected_products
        }
        enforced_no_bog_prices, no_bog_adjusted = enforce_gasoline_e5_below_e10(raw_no_bog_prices)
        if no_bog_adjusted:
            logger.info(
                "Enforced gasoline E5 < E10 forecast constraint: "
                "E5 %.2f -> %.2f, E10 %.2f -> %.2f",
                raw_no_bog_prices[GASOLINE_E5_PRODUCT_ID],
                enforced_no_bog_prices[GASOLINE_E5_PRODUCT_ID],
                raw_no_bog_prices[GASOLINE_E10_PRODUCT_ID],
                enforced_no_bog_prices[GASOLINE_E10_PRODUCT_ID],
            )

        items: list[dict[str, Any]] = []
        log_records: list[ForecastLogRecord] = []

        for pid in selected_products:
            p_row = price_preds[price_preds["product_id"] == pid].iloc[0]
            b_row = (
                bog_probs[bog_probs["product_id"] == pid].iloc[0]
                if bog_probs is not None and not bog_probs[bog_probs["product_id"] == pid].empty
                else None
            )
            s_row = (
                bog_scenarios[bog_scenarios["product_id"] == pid].iloc[0]
                if bog_scenarios is not None
                and not bog_scenarios[bog_scenarios["product_id"] == pid].empty
                else None
            )

            unit_code = str(p_row.get("unit_code", PRODUCT_UNITS.get(pid, "VND/liter")))
            horizon = int(p_row.get("horizon", 1)) if pd.notna(p_row.get("horizon")) else 1
            no_bog_price = enforced_no_bog_prices[pid]
            used_fallback = (
                bool(p_row["used_fallback"])
                if "used_fallback" in p_row and pd.notna(p_row.get("used_fallback"))
                else None
            )
            fallback_reason = (
                str(p_row["fallback_reason"])
                if "fallback_reason" in p_row and pd.notna(p_row.get("fallback_reason"))
                else None
            )

            bog_model = getattr(self.package, "bog_probability", None)
            threshold = (
                float(getattr(bog_model, "threshold", 0.5))
                if bog_model is not None
                else 0.5
            )
            p_spend = (
                round(float(b_row["p_spend"]), 6)
                if b_row is not None and pd.notna(b_row.get("p_spend"))
                else None
            )
            p_no_spend = round(1.0 - p_spend, 6) if p_spend is not None else None
            if b_row is not None and pd.notna(b_row.get("predicted_spend")):
                bog_activated = bool(int(b_row["predicted_spend"]) == 1)
                pred_label = "SPEND" if bog_activated else "NO_SPEND"
            elif p_spend is not None:
                bog_activated = bool(p_spend >= threshold)
                pred_label = "SPEND" if bog_activated else "NO_SPEND"
            else:
                bog_activated = False
                pred_label = None

            has_valid_scenario = s_row is not None and pd.notna(s_row.get("with_bog_price"))
            with_bog_available = bool(bog_activated and has_valid_scenario)
            with_bog_price = (
                round(float(s_row["with_bog_price"]), 2)
                if with_bog_available and s_row is not None
                else None
            )
            assumed_bog = (
                round(float(s_row["assumed_bog_amount"]), 2)
                if with_bog_available and s_row is not None and pd.notna(s_row.get("assumed_bog_amount"))
                else None
            )
            scen_delta = (
                round(float(s_row["scenario_delta"]), 2)
                if with_bog_available and s_row is not None and pd.notna(s_row.get("scenario_delta"))
                else None
            )

            # Build isolated Q1-Q6 explanation payload for this product (never fails price forecast)
            prod_local_row: pd.Series | None = None
            prod_feat_df: pd.DataFrame | None = None
            if shap_local_df is not None and not shap_local_df.empty:
                matched_local = shap_local_df[shap_local_df["product_id"] == pid]
                if not matched_local.empty:
                    prod_local_row = matched_local.iloc[0]
            if shap_feature_df is not None and not shap_feature_df.empty:
                matched_feats = shap_feature_df[shap_feature_df["product_id"] == pid]
                if not matched_feats.empty:
                    prod_feat_df = matched_feats

            shap_ok_for_prod = (
                shap_error is None
                and prod_local_row is not None
                and prod_feat_df is not None
                and not prod_feat_df.empty
                and bool(prod_local_row.get("shap_available", True))
            )
            prod_shap_reason: str | None = None
            if not shap_ok_for_prod:
                if shap_error is not None:
                    prod_shap_reason = shap_error
                elif prod_local_row is not None and prod_local_row.get("fallback_reason"):
                    prod_shap_reason = str(prod_local_row["fallback_reason"])
                else:
                    prod_shap_reason = (
                        f"Local attribution is unavailable for model '{model_version}' (role='{model_role}')."
                    )

            expl_local_series = pd.Series(
                {
                    "product_id": pid,
                    "effective_at_local": str(p_row["effective_at_local"]),
                    "unit_code": unit_code,
                    "y_pred": no_bog_price,
                    "base_value": (
                        float(prod_local_row["base_value"])
                        if shap_ok_for_prod
                        and prod_local_row is not None
                        and pd.notna(prod_local_row.get("base_value"))
                        else np.nan
                    ),
                }
            )
            expl_bog_series = (
                pd.Series({"p_spend": p_spend}) if p_spend is not None else None
            )
            expl_scen_series = (
                pd.Series(
                    {
                        "no_bog_price": no_bog_price,
                        "with_bog_price": with_bog_price,
                        "scenario_delta": scen_delta,
                        "assumed_bog_amount": assumed_bog,
                    }
                )
                if with_bog_available and with_bog_price is not None
                else None
            )

            try:
                raw_expl = build_automated_explanation(
                    local_row=expl_local_series,
                    feature_rows=prod_feat_df if shap_ok_for_prod else None,
                    bog_row=expl_bog_series,
                    scenario_row=expl_scen_series,
                    stability=fold_stability,
                    reliability_context={
                        "used_fallback": bool(used_fallback),
                        "fallback_reason": fallback_reason,
                        "data_freshness": freshness_report,
                        "brent_usd_per_barrel": float(brent_val),
                        "brent_observation_date": str(brent_date),
                        "usd_vnd_rate": float(fx_val),
                        "fx_observation_date": str(fx_date),
                        "shap_available": shap_ok_for_prod,
                        "shap_unavailable_reason": prod_shap_reason,
                        "scenario_with_bog_available": with_bog_available,
                        "calibration_verified": False,
                        "bog_threshold": threshold,
                        "bog_predicted_label": pred_label,
                        "bog_confidence_band": _confidence_band(p_spend),
                        "p_no_spend": p_no_spend,
                    },
                )
            except Exception as exc:  # noqa: BLE001
                shap_ok_for_prod = False
                prod_shap_reason = f"Explanation assembly error ({type(exc).__name__})."
                logger.warning("Explanation assembly failed for %s (%s)", pid, type(exc).__name__)
                raw_expl = build_automated_explanation(
                    local_row=pd.Series(
                        {
                            "product_id": pid,
                            "effective_at_local": str(p_row["effective_at_local"]),
                            "unit_code": unit_code,
                            "y_pred": no_bog_price,
                            "base_value": np.nan,
                        }
                    ),
                    feature_rows=None,
                    bog_row=expl_bog_series,
                    scenario_row=expl_scen_series,
                    stability=fold_stability,
                    reliability_context={
                        "used_fallback": bool(used_fallback),
                        "fallback_reason": fallback_reason,
                        "data_freshness": freshness_report,
                        "shap_available": False,
                        "shap_unavailable_reason": prod_shap_reason,
                        "scenario_with_bog_available": with_bog_available,
                        "calibration_verified": False,
                    },
                )

            top_features_list: list[dict[str, Any]] = []
            top_driver: str | None = None
            if shap_ok_for_prod and prod_feat_df is not None and not prod_feat_df.empty:
                ordered_feats = prod_feat_df.reindex(
                    prod_feat_df["shap_value"].abs().sort_values(ascending=False).index
                )
                for f_row in ordered_feats.head(10).itertuples(index=False):
                    sv = round(float(f_row.shap_value), 4)
                    top_features_list.append(
                        {
                            "feature_name": str(f_row.feature_name),
                            "feature_group": str(f_row.feature_group),
                            "shap_value": sv,
                            "abs_shap_value": round(abs(sv), 4),
                            "direction": "up" if sv > 0 else ("down" if sv < 0 else "neutral"),
                        }
                    )
                if top_features_list:
                    top_driver = top_features_list[0]["feature_name"]

            explanation_payload: dict[str, Any] = {
                "status": "available" if shap_ok_for_prod else "unavailable",
                "unavailable_reason": None if shap_ok_for_prod else prod_shap_reason,
                "explainer_model": model_version if shap_ok_for_prod else None,
                "base_value": (
                    round(float(raw_expl["base_value"]), 4)
                    if shap_ok_for_prod and raw_expl.get("base_value") is not None
                    else None
                ),
                "y_pred_explained": (
                    round(float(prod_local_row["y_pred"]), 4)
                    if shap_ok_for_prod
                    and prod_local_row is not None
                    and pd.notna(prod_local_row.get("y_pred"))
                    else None
                ),
                "top_driver": top_driver,
                "contributions_vnd": dict(raw_expl.get("contributions_vnd") or {}) if shap_ok_for_prod else {},
                "top_features": top_features_list,
                "specification_status": dict(raw_expl.get("specification_status") or {}),
                "answers": dict(raw_expl.get("answers") or {}),
                "causal_interpretation": False,
            }

            component_status = {
                "price": "available",
                "bog_probability": "available" if p_spend is not None else "unavailable",
                "bog_scenario": "available" if with_bog_available else "unavailable",
                "explanation": "available" if shap_ok_for_prod else "unavailable",
            }

            latest_dom_meta = latest_prices.get(pid, {})
            latest_dom = latest_dom_meta.get("latest_price")
            latest_dom_effective = latest_dom_meta.get("latest_effective_at_local")

            create_kwargs: dict[str, Any] = {
                "batch_id": batch_id,
                "forecasted_at_utc": forecasted_at_utc,
                "target_effective_at_local": str(p_row["effective_at_local"]),
                "product_id": pid,
                "unit_code": unit_code,
                "horizon": horizon,
                "package_id": self.package.package_id,
                "package_version": self.package.package_version,
                "model_version": model_version,
                "model_role": model_role,
                "dataset_run_id": dataset_run_id,
                "trigger_source": trigger_source,
                "brent_usd_per_barrel": float(brent_val),
                "brent_observation_date": str(brent_date),
                "usd_vnd_rate": float(fx_val),
                "fx_observation_date": str(fx_date),
                "latest_domestic_price": latest_dom,
                "scenario_no_bog": no_bog_price,
                "scenario_with_bog": with_bog_price,
                "assumed_bog_amount": assumed_bog,
                "scenario_delta": scen_delta,
                "bog_probability": p_spend,
                "bog_predicted_label": pred_label,
                "explanation": explanation_payload,
            }
            if "execution_duration_ms" in record_create_params:
                create_kwargs["execution_duration_ms"] = execution_duration_ms
            if "latest_domestic_effective_at_local" in record_create_params:
                create_kwargs["latest_domestic_effective_at_local"] = latest_dom_effective
            if "input_snapshot" in record_create_params:
                create_kwargs["input_snapshot"] = inputs_used
            elif "input_snapshot_json" in record_create_params:
                create_kwargs["input_snapshot_json"] = inputs_used
            if "trigger_fingerprint" in record_create_params:
                create_kwargs["trigger_fingerprint"] = trigger_fingerprint

            rec = ForecastLogRecord.create(**create_kwargs)
            log_records.append(rec)

            if with_bog_available:
                scen_note = (
                    "Illustrative conditional scenario (BOG predicted SPEND) using historical positive "
                    "median BOG subsidy; pre-BOG base price formula is not independently verified."
                )
            elif bog_prob_error is not None:
                scen_note = (
                    f"BOG probability component unavailable ({bog_prob_error}); "
                    "Scenario 2 (With-BOG) is not activated."
                )
            elif not bog_activated:
                p_txt = f"{p_spend:.4f}" if p_spend is not None else "N/A"
                scen_note = (
                    f"BOG probability model predicted NO_SPEND (P(SPEND)={p_txt} < threshold={threshold:.2f}); "
                    "Scenario 2 (With-BOG) is not activated and base No-BOG forecast applies."
                )
            elif bog_scen_error is not None:
                scen_note = f"BOG predicted SPEND, but BOG scenario component unavailable: {bog_scen_error}"
            else:
                scen_note = (
                    "BOG predicted SPEND, but Scenario 2 (With-BOG) is unavailable for this product "
                    "due to insufficient historical positive SPEND observations."
                )
            bog_note = (
                f"BOG probability component unavailable: {bog_prob_error}"
                if bog_prob_error
                else (
                    "Provisional binary P(SPEND) model; 2024-2025 validation contained 0 SPEND labels "
                    "and probability calibration is not independently verified."
                )
            )

            items.append(
                {
                    "forecast_id": rec.forecast_id,
                    "product_id": pid,
                    "horizon": horizon,
                    "unit_code": unit_code,
                    "target_effective_at_local": rec.target_effective_at_local,
                    "latest_domestic_price": latest_dom,
                    "used_fallback": bool(used_fallback),
                    "fallback_reason": fallback_reason,
                    "component_status": component_status,
                    "scenario_no_bog": {
                        "predicted_price": no_bog_price,
                        "unit_code": unit_code,
                        "model_version": model_version,
                        "model_role": model_role,
                    },
                    "scenario_with_bog": {
                        "available": with_bog_available,
                        "predicted_price": with_bog_price,
                        "assumed_bog_amount": assumed_bog,
                        "scenario_delta": scen_delta,
                        "unit_code": unit_code,
                        "assumption_note": scen_note,
                    },
                    "bog_probability": {
                        "p_spend": p_spend,
                        "p_no_spend": p_no_spend,
                        "threshold": threshold,
                        "predicted_label": pred_label,
                        "confidence_band": _confidence_band(p_spend),
                        "calibration_verified": False,
                        "provisional_note": bog_note,
                    },
                    "explanation": explanation_payload,
                }
            )

        if persist_to_log:
            self.store.insert_many(log_records)

        return {
            "batch_id": batch_id,
            "forecasted_at_utc": forecasted_at_utc,
            "timezone": str(self.cfg.get("monitoring", {}).get("timezone", "Asia/Ho_Chi_Minh")),
            "currency": "VND",
            "package_id": self.package.package_id,
            "package_version": self.package.package_version,
            "model_role": model_role,
            "model_version": model_version,
            "dataset_run_id": dataset_run_id,
            "execution_duration_ms": execution_duration_ms,
            "disclaimer": DISCLAIMER_TEXT,
            "inputs_used": inputs_used,
            "forecasts": items,
        }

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
        return self.predict_unified(
            product_ids=list(self.cfg["trigger"]["default_products"]),
            brent_usd_per_barrel=brent_usd_per_barrel,
            brent_observation_date=brent_observation_date,
            usd_vnd_rate=usd_vnd_rate,
            fx_observation_date=fx_observation_date,
            model_role=str(self.cfg["package"].get("default_model_role", "primary")),
            persist_to_log=True,
            trigger_source=trigger_source,
            trigger_fingerprint=trigger_fingerprint,
        )

    def get_forecast_history(
        self,
        *,
        product_id: str | None = None,
        limit: int = 500,
        official_tail: int = 500,
    ) -> dict[str, Any]:
        """Return full persisted forecast history + official historical series for Dashboard charts."""
        logged = self.store.list_forecasts(product_id=product_id, limit=limit)
        logged.sort(
            key=lambda r: (
                str(r.get("target_effective_at_local") or r.get("forecasted_at_utc") or ""),
                str(r.get("forecasted_at_utc") or ""),
            )
        )
        if self._using_tidb():
            tidb_rows = self._fetch_tidb_current_domestic_observations(
                product_id=product_id,
                limit=official_tail,
            )
            official_series = [
                {
                    "product_id": row["product_id"],
                    "effective_at_local": row["effective_at_local"],
                    "price_value": float(row["price_value"]),
                    "brent_usd_per_barrel": row["brent_usd_per_barrel"],
                    "usd_vnd_rate": row["usd_vnd_rate"],
                }
                for row in tidb_rows
            ]
        else:
            official = load_official_prices(self._resolve(self.cfg["data"]["processed_dir"]))
            if product_id:
                official = official[official["product_id"] == product_id]
            official_tail_df = official.sort_values("effective_at_dt").tail(official_tail)

            official_series = [
                {
                    "product_id": str(r.product_id),
                    "effective_at_local": str(r.effective_at_local),
                    "price_value": float(r.price_value),
                    "brent_usd_per_barrel": (
                        float(r.brent_usd_per_barrel)
                        if hasattr(r, "brent_usd_per_barrel") and pd.notna(r.brent_usd_per_barrel)
                        else None
                    ),
                    "usd_vnd_rate": (
                        float(r.usd_vnd_rate)
                        if hasattr(r, "usd_vnd_rate") and pd.notna(r.usd_vnd_rate)
                        else None
                    ),
                }
                for r in official_tail_df.itertuples(index=False)
            ]

        return {
            "product_id": product_id,
            "continuous_forecasts": logged,
            "official_actuals": official_series,
        }

    def get_latest_forecasts(
        self,
        *,
        model_role: str | None = None,
    ) -> dict[str, Any]:
        """Return the latest persisted forecast per product without running new inference."""
        if model_role is not None and model_role not in {"primary", "backup"}:
            raise ValueError(f"Unsupported model_role: {model_role}")

        try:
            rows = self.store.list_latest_forecasts_per_product(model_role=model_role)
        except (SQLAlchemyError, sqlite3.Error, OSError) as exc:
            logger.error("Failed to read latest persisted forecasts (%s)", type(exc).__name__)
            raise RuntimeError(
                f"Failed to read latest persisted forecasts ({type(exc).__name__})."
            ) from exc

        if not rows:
            return {
                "available": False,
                "source": "persisted_log",
                "latest_forecasted_at_utc": None,
                "age_hours": None,
                "model_role": model_role,
                "forecasts": [],
                "disclaimer": DISCLAIMER_TEXT,
            }

        latest_ts_list: list[datetime] = []
        items: list[dict[str, Any]] = []
        for row in rows:
            raw_ts = str(row.get("forecasted_at_utc") or "").strip()
            if raw_ts:
                try:
                    dt = datetime.fromisoformat(raw_ts)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=UTC)
                    latest_ts_list.append(dt.astimezone(UTC))
                except ValueError:
                    pass

            with_bog_raw = row.get("scenario_with_bog")
            with_bog_available = with_bog_raw is not None and pd.notna(with_bog_raw)
            p_spend = row.get("bog_probability")
            p_no_spend = round(1.0 - float(p_spend), 6) if p_spend is not None else None
            unit_code = str(row.get("unit_code") or PRODUCT_UNITS.get(str(row["product_id"]), "VND/liter"))

            persisted_expl = row.get("explanation")
            if isinstance(persisted_expl, str) and persisted_expl.strip():
                try:
                    persisted_expl = json.loads(persisted_expl)
                except json.JSONDecodeError:
                    persisted_expl = None
            if not isinstance(persisted_expl, dict) or "answers" not in persisted_expl:
                fallback_expl = build_automated_explanation(
                    local_row=pd.Series(
                        {
                            "product_id": str(row["product_id"]),
                            "effective_at_local": str(row.get("target_effective_at_local") or ""),
                            "unit_code": unit_code,
                            "y_pred": float(row["scenario_no_bog"]),
                            "base_value": np.nan,
                        }
                    ),
                    feature_rows=None,
                    bog_row=pd.Series({"p_spend": float(p_spend)}) if p_spend is not None else None,
                    scenario_row=(
                        pd.Series(
                            {
                                "no_bog_price": float(row["scenario_no_bog"]),
                                "with_bog_price": float(with_bog_raw),
                                "scenario_delta": float(row.get("scenario_delta") or 0.0),
                                "assumed_bog_amount": float(row.get("assumed_bog_amount") or 0.0),
                            }
                        )
                        if with_bog_available
                        else None
                    ),
                    stability=self._load_fold_stability(),
                    reliability_context={
                        "used_fallback": False,
                        "shap_available": False,
                        "shap_unavailable_reason": "Attribution was not persisted for this historical record.",
                        "scenario_with_bog_available": bool(with_bog_available),
                        "calibration_verified": False,
                        "bog_threshold": 0.5,
                        "bog_predicted_label": row.get("bog_predicted_label"),
                        "bog_confidence_band": _confidence_band(float(p_spend) if p_spend is not None else None),
                        "p_no_spend": p_no_spend,
                    },
                )
                persisted_expl = {
                    "status": "unavailable",
                    "unavailable_reason": "Attribution was not persisted for this historical record.",
                    "explainer_model": None,
                    "base_value": None,
                    "y_pred_explained": None,
                    "top_driver": None,
                    "contributions_vnd": {},
                    "top_features": [],
                    "specification_status": dict(fallback_expl.get("specification_status") or {}),
                    "answers": dict(fallback_expl.get("answers") or {}),
                    "causal_interpretation": False,
                }
            expl_status = "available" if persisted_expl.get("status") == "available" else "unavailable"

            items.append(
                {
                    "forecast_id": str(row["forecast_id"]),
                    "batch_id": str(row.get("batch_id") or ""),
                    "forecasted_at_utc": raw_ts,
                    "product_id": str(row["product_id"]),
                    "horizon": int(row.get("horizon") or 1),
                    "unit_code": unit_code,
                    "target_effective_at_local": str(row.get("target_effective_at_local") or ""),
                    "latest_domestic_price": (
                        float(row["latest_domestic_price"])
                        if row.get("latest_domestic_price") is not None
                        else None
                    ),
                    "used_fallback": False,
                    "fallback_reason": None,
                    "package_id": row.get("package_id"),
                    "package_version": row.get("package_version"),
                    "dataset_run_id": row.get("dataset_run_id"),
                    "trigger_source": row.get("trigger_source"),
                    "component_status": {
                        "price": "available",
                        "bog_probability": "available" if p_spend is not None else "unavailable",
                        "bog_scenario": "available" if with_bog_available else "unavailable",
                        "explanation": expl_status,
                    },
                    "scenario_no_bog": {
                        "predicted_price": float(row["scenario_no_bog"]),
                        "unit_code": unit_code,
                        "model_version": str(row.get("model_version") or "unknown"),
                        "model_role": str(row.get("model_role") or "primary"),
                    },
                    "scenario_with_bog": {
                        "available": bool(with_bog_available),
                        "predicted_price": float(with_bog_raw) if with_bog_available else None,
                        "assumed_bog_amount": (
                            float(row["assumed_bog_amount"])
                            if with_bog_available and row.get("assumed_bog_amount") is not None
                            else None
                        ),
                        "scenario_delta": (
                            float(row["scenario_delta"])
                            if with_bog_available and row.get("scenario_delta") is not None
                            else None
                        ),
                        "unit_code": unit_code,
                        "assumption_note": (
                            "Persisted illustrative conditional BOG scenario (non-causal, not officially verified)."
                            if with_bog_available
                            else "With-BOG scenario was not activated or unavailable for this persisted forecast."
                        ),
                    },
                    "bog_probability": {
                        "p_spend": float(p_spend) if p_spend is not None else None,
                        "p_no_spend": p_no_spend,
                        "threshold": 0.5,
                        "predicted_label": row.get("bog_predicted_label"),
                        "confidence_band": _confidence_band(float(p_spend) if p_spend is not None else None),
                        "calibration_verified": False,
                        "provisional_note": (
                            "Provisional binary P(SPEND) model; 2024-2025 validation contained 0 SPEND labels "
                            "and probability calibration is not independently verified."
                        ),
                    },
                    "explanation": persisted_expl,
                }
            )

        newest_dt = max(latest_ts_list) if latest_ts_list else None
        age_hours = (
            round((datetime.now(UTC) - newest_dt).total_seconds() / 3600.0, 2)
            if newest_dt is not None
            else None
        )
        first = rows[0]
        return {
            "available": True,
            "source": "persisted_log",
            "batch_id": str(first.get("batch_id") or ""),
            "latest_forecasted_at_utc": newest_dt.isoformat() if newest_dt is not None else None,
            "forecasted_at_utc": newest_dt.isoformat() if newest_dt is not None else "",
            "age_hours": age_hours,
            "timezone": str(self.cfg.get("monitoring", {}).get("timezone", "Asia/Ho_Chi_Minh")),
            "currency": "VND",
            "package_id": first.get("package_id"),
            "package_version": first.get("package_version"),
            "model_role": model_role or str(first.get("model_role") or "primary"),
            "model_version": str(first.get("model_version") or "unknown"),
            "dataset_run_id": first.get("dataset_run_id"),
            "disclaimer": DISCLAIMER_TEXT,
            "forecasts": items,
        }

    def get_monitoring_metrics(self, *, product_id: str | None = None) -> dict[str, Any]:
        """Return live reconciled metrics + T42 independent benchmark audit + freshness/alerts."""
        live = compute_live_monitoring_metrics(
            self.store, product_id=product_id, config_path=self.config_path
        )
        freshness = self.get_freshness()

        t42_summary_path = self._resolve("reports/t42/reconciliation_summary.json")
        t42_price_path = self._resolve("reports/t42/price_metrics_reconciliation.csv")
        t42_summary = (
            json.loads(t42_summary_path.read_text(encoding="utf-8"))
            if t42_summary_path.exists()
            else None
        )
        t42_price_rows = (
            pd.read_csv(t42_price_path).to_dict(orient="records")
            if t42_price_path.exists()
            else []
        )

        return {
            "live_monitoring": live,
            "freshness": freshness,
            "independent_audit_t42": {
                "summary": t42_summary,
                "price_metrics": t42_price_rows,
            },
            "disclaimer": DISCLAIMER_TEXT,
        }

    def run_reconciliation(self, *, tolerance_hours: float = 48.0) -> dict[str, Any]:
        if self._using_tidb():
            tidb_rows = self._fetch_tidb_current_domestic_observations()
            actuals = pd.DataFrame(tidb_rows)
        else:
            actuals = load_official_prices(self._resolve(self.cfg["data"]["processed_dir"]))
        return reconcile_forecasts_with_actuals(
            self.store,
            actuals,
            tolerance_hours=tolerance_hours,
            config_path=self.config_path,
        )

    def get_reconciliation_history(self, *, limit: int = 50) -> dict[str, Any]:
        """Return logged reconciliation runs ordered newest-first."""
        if hasattr(self.store, "list_reconciliation_runs"):
            runs = self.store.list_reconciliation_runs(limit=limit)
        else:
            sql = """
            SELECT reconciliation_id, reconciled_at_utc, matched_count,
                   total_reconciled_count, mae, rmse, mape, directional_accuracy,
                   retrain_recommended, notes
            FROM forecast_reconciliation_run
            ORDER BY reconciled_at_utc DESC
            LIMIT ?
            """
            with self.store._connect() as conn:
                rows = conn.execute(sql, (int(limit),)).fetchall()
            runs = []
            for r in rows:
                d = dict(r)
                d["retrain_recommended"] = bool(d.get("retrain_recommended", 0))
                runs.append(d)
        return {"count": len(runs), "runs": runs}
