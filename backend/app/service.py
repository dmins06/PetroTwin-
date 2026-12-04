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
from petrotwin.models.explainability.explanation_layer import build_automated_explanation
from petrotwin.models.packaging.inference import PackageInference
from petrotwin.models.packaging.loader import LoadedModelPackage, load_model_package
from petrotwin.models.packaging.verification import build_synthetic_bog_features
from petrotwin.monitoring.forecast_log import ForecastLogRecord, ForecastLogStore
from petrotwin.monitoring.mlops import (
    DEFAULT_MLOPS_CONFIG,
    MarketChangeTrigger,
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
    "based on historical data and modeling assumptions — not official MOIT prices. "
    "SHAP values explain model feature associations, not causal effects."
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
        self.trigger = MarketChangeTrigger(
            state_path=self._resolve(self.cfg["trigger"]["state_path"]),
            brent_csv=self._resolve(self.cfg["data"]["raw_brent_path"]),
            fx_csv=self._resolve(self.cfg["data"]["raw_fx_path"]),
        )

        self.package: LoadedModelPackage | None = None
        self.inference: PackageInference | None = None
        self._pkg_config: dict[str, Any] | None = None
        self._dev_history: pd.DataFrame | None = None
        self._stability_summary: dict[str, Any] = {}
        self._load_error: str | None = None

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

    def load_active_package(self) -> bool:
        """Load the active verified T35 model package into memory."""
        try:
            active = self.registry.get_active()
            if active is not None:
                pkg_dir = self._resolve(active["package_dir"])
            else:
                pkg_dir = self._resolve(self.cfg["package"]["default_package_dir"])

            if not (pkg_dir / "manifest.json").exists():
                self._load_error = (
                    f"Model package not found at {pkg_dir}. "
                    "Build it with: python -m petrotwin.models.packaging.builder"
                )
                logger.warning(self._load_error)
                return False

            self.package = load_model_package(pkg_dir, trusted=True)
            self.inference = PackageInference(self.package)
            if active is None:
                self.registry.register_and_promote(
                    pkg_dir, notes="Auto-registered default verified T35 package."
                )

            stab_path = self._resolve("reports/t33/fold_rank_stability.json")
            if stab_path.exists():
                self._stability_summary = json.loads(stab_path.read_text(encoding="utf-8"))

            self._load_error = None
            return True
        except Exception as exc:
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

    def get_health(self) -> dict[str, Any]:
        freshness = self.get_freshness()
        loaded = self.package is not None and self.inference is not None
        manifest = self.package.manifest if self.package else {}
        models_meta = manifest.get("models", {})
        dataset_run_id = self._resolve_dataset_run_id()
        return {
            "status": "ok" if loaded else "degraded",
            "service": "petrotwin-api",
            "checked_at_utc": datetime.now(UTC).isoformat(),
            "package_loaded": loaded,
            "package_id": self.package.package_id if self.package else None,
            "package_version": self.package.package_version if self.package else None,
            "primary_model_version": models_meta.get("primary", {}).get("model_version"),
            "backup_model_version": models_meta.get("backup", {}).get("model_version"),
            "dataset_run_id": dataset_run_id,
            "any_data_stale": bool(freshness["any_stale"]),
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

        ready = loaded and db_ok
        reason: str | None = None
        if not loaded:
            reason = self._load_error or "Model package not loaded."
        elif not db_ok:
            reason = db_error

        return {
            "ready": ready,
            "status": "ready" if ready else "not_ready",
            "service": "petrotwin-api",
            "checked_at_utc": datetime.now(UTC).isoformat(),
            "package_loaded": loaded,
            "package_id": self.package.package_id if self.package else None,
            "package_version": self.package.package_version if self.package else None,
            "reason": reason,
        }

    def get_freshness(self) -> dict[str, Any]:
        mon = self.cfg["monitoring"]
        if self._using_tidb():
            latest_domestic_dt = self._fetch_tidb_latest_domestic_effective_at()
            return compute_data_freshness(
                brent_csv=self._resolve(self.cfg["data"]["raw_brent_path"]),
                fx_csv=self._resolve(self.cfg["data"]["raw_fx_path"]),
                domestic_csv=self._resolve(self.cfg["data"]["raw_domestic_path"]),
                brent_max_age_days=int(mon.get("brent_max_age_days", 5)),
                fx_max_age_days=int(mon.get("fx_max_age_days", 5)),
                domestic_max_age_days=int(mon.get("domestic_max_age_days", 14)),
                domestic_latest_override=latest_domestic_dt,
                use_domestic_override=True,
            )
        return compute_data_freshness(
            brent_csv=self._resolve(self.cfg["data"]["raw_brent_path"]),
            fx_csv=self._resolve(self.cfg["data"]["raw_fx_path"]),
            domestic_csv=self._resolve(self.cfg["data"]["raw_domestic_path"]),
            brent_max_age_days=int(mon.get("brent_max_age_days", 5)),
            fx_max_age_days=int(mon.get("fx_max_age_days", 5)),
            domestic_max_age_days=int(mon.get("domestic_max_age_days", 14)),
        )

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
        snapshot = self.trigger.read_current_snapshot()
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
        """Run unified price + BOG probability + BOG scenario + TreeSHAP/XAI inference."""
        t0 = time.perf_counter()
        self.ensure_ready()
        assert self.package is not None and self.inference is not None

        if model_role not in {"primary", "backup"}:
            raise ValueError(f"Unsupported model_role: {model_role}")

        snapshot = self.trigger.read_current_snapshot()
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
        freshness = self.get_freshness()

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

        # 4. TreeSHAP explanation (NEVER rewrite 2026 timestamps; report explicit unavailable)
        local_expl: pd.DataFrame | None = None
        feat_expl: pd.DataFrame | None = None
        shap_available = False
        shap_unavailable_reason: str | None = None
        try:
            local_expl, feat_expl = self.inference.explain_price(prepared_event)
            shap_available = True
        except (RuntimeError, ValueError, KeyError, TypeError, LookupError, ArithmeticError, OSError) as exc:
            if "Final test is locked" in str(exc):
                shap_unavailable_reason = (
                    "TreeSHAP explanation is unavailable for >=2026 events while "
                    "T33/T35 development lock ('Final test is locked.') is active."
                )
            else:
                shap_unavailable_reason = f"TreeSHAP explanation unavailable: {exc}"
            logger.warning("TreeSHAP component unavailable: %s", shap_unavailable_reason)

        batch_id = f"batch-{uuid.uuid4().hex[:12]}"
        forecasted_at_utc = datetime.now(UTC).isoformat()
        dataset_run_id = self._resolve_dataset_run_id() or "unknown"
        model_version = str(self.package.manifest["models"][model_role]["model_version"])
        xgb_version = "xgboost-t31-tuned-v1"
        for rname in ("primary", "backup"):
            if self.package.manifest["models"][rname].get("model_family") == "xgboost":
                xgb_version = str(self.package.manifest["models"][rname]["model_version"])

        inputs_used = {
            "target_effective_at_local": target_ts,
            "brent_usd_per_barrel": float(brent_val),
            "brent_observation_date": str(brent_date),
            "usd_vnd_rate": float(fx_val),
            "fx_observation_date": str(fx_date),
        }

        execution_duration_ms = max(0, round((time.perf_counter() - t0) * 1000))
        record_create_params = set(inspect.signature(ForecastLogRecord.create).parameters)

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
            no_bog_price = round(float(p_row["y_pred"]), 2)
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

            # Build per-product TreeSHAP / XAI explanation without ever fabricating SHAP values
            l_row_shap = (
                local_expl[local_expl["product_id"] == pid].iloc[0]
                if shap_available
                and local_expl is not None
                and not local_expl[local_expl["product_id"] == pid].empty
                else None
            )
            f_rows = (
                feat_expl[feat_expl["product_id"] == pid].copy()
                if shap_available and feat_expl is not None
                else pd.DataFrame()
            )
            row_shap_available = (
                l_row_shap is not None
                and not f_rows.empty
                and str(l_row_shap.get("explanation_status", "explained")) == "explained"
            )
            row_shap_reason = shap_unavailable_reason
            if not row_shap_available and row_shap_reason is None:
                row_shap_reason = (
                    "TreeSHAP unavailable for this product (model used fallback or no feature attributions)."
                )

            local_row_for_expl = (
                l_row_shap
                if row_shap_available and l_row_shap is not None
                else pd.Series(
                    {
                        "product_id": pid,
                        "effective_at_local": str(p_row["effective_at_local"]),
                        "unit_code": unit_code,
                        "y_pred": no_bog_price,
                        "base_value": np.nan,
                    }
                )
            )
            reliability_ctx = {
                "used_fallback": used_fallback,
                "fallback_reason": fallback_reason,
                "data_freshness": freshness,
                "shap_available": row_shap_available,
                "shap_unavailable_reason": row_shap_reason,
                "scenario_with_bog_available": with_bog_available,
                "calibration_verified": False,
            }

            auto_expl = build_automated_explanation(
                local_row=local_row_for_expl,
                feature_rows=f_rows if row_shap_available else None,
                bog_row=b_row,
                scenario_row=s_row if with_bog_available else None,
                stability=self._stability_summary,
                reliability_context=reliability_ctx,
            )

            contribs = auto_expl["contributions_vnd"]
            if row_shap_available and contribs:
                top_group = max(contribs.items(), key=lambda kv: abs(kv[1]))
                top_driver = {
                    "group": top_group[0],
                    "contribution_vnd": round(float(top_group[1]), 2),
                }
                top_feats_df = (
                    f_rows.assign(_abs=f_rows["shap_value"].abs())
                    .sort_values("_abs", ascending=False)
                    .head(6)
                )
                top_features = [
                    {
                        "feature_name": str(r.feature_name),
                        "feature_group": str(r.feature_group),
                        "shap_value": round(float(r.shap_value), 2),
                    }
                    for r in top_feats_df.itertuples(index=False)
                ]
                base_value_out = (
                    round(float(l_row_shap["base_value"]), 2)
                    if l_row_shap is not None and pd.notna(l_row_shap.get("base_value"))
                    else None
                )
                y_pred_expl_out = (
                    round(float(l_row_shap["y_pred"]), 2)
                    if l_row_shap is not None and pd.notna(l_row_shap.get("y_pred"))
                    else None
                )
            else:
                top_driver = None
                top_features = []
                base_value_out = None
                y_pred_expl_out = None

            unified_answers = dict(auto_expl["answers"])
            if bog_features is not None and not bog_features[bog_features["product_id"] == pid].empty:
                bog_feat_row = bog_features[bog_features["product_id"] == pid].iloc[0]
                brent_pct = bog_feat_row.get("brent_pct_change_since_previous_event")
                fx_pct = bog_feat_row.get("fx_pct_change_since_previous_event")
                bog_spend_cnt = bog_feat_row.get("bog_spend_count_3")
                signal_parts: list[str] = []
                if pd.notna(brent_pct):
                    signal_parts.append(
                        f"biến động Brent so với kỳ trước = {float(brent_pct) * 100:+.2f}%"
                    )
                if pd.notna(fx_pct):
                    signal_parts.append(f"biến động USD/VND = {float(fx_pct) * 100:+.2f}%")
                if pd.notna(bog_spend_cnt):
                    signal_parts.append(f"số lần chi BOG trong 3 kỳ gần nhất = {int(bog_spend_cnt)}")
                if signal_parts:
                    unified_answers["q4_bog_usage_reason"] = (
                        unified_answers["q4_bog_usage_reason"]
                        + " Các tín hiệu đầu vào ghi nhận: "
                        + "; ".join(signal_parts)
                        + "."
                    )

            explanation_payload = {
                "status": "available" if row_shap_available else "unavailable",
                "unavailable_reason": None if row_shap_available else row_shap_reason,
                "causal_interpretation": False,
                "explainer_model": xgb_version,
                "base_value": base_value_out,
                "y_pred_explained": y_pred_expl_out,
                "top_driver": top_driver,
                "contributions_vnd": contribs,
                "top_features": top_features,
                "specification_status": auto_expl["specification_status"],
                "answers": unified_answers,
            }

            component_status = {
                "price": "available",
                "bog_probability": "available" if p_spend is not None else "unavailable",
                "bog_scenario": "available" if with_bog_available else "unavailable",
                "explanation": "available" if row_shap_available else "unavailable",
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
        limit: int = 100,
        official_tail: int = 40,
    ) -> dict[str, Any]:
        """Return continuous intra-period forecasts + official historical series for Dashboard charts."""
        logged = self.store.list_forecasts(product_id=product_id, limit=limit)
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
