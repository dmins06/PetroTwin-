"""T40 MLOps workflow: model registry, rollback, event-driven trigger, and controlled retrain policy."""

from __future__ import annotations

import hashlib
import json
import logging
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

logger = logging.getLogger("petrotwin.monitoring.mlops")

DEFAULT_MLOPS_CONFIG = Path("configs/mlops.yaml")


class JsonLogFormatter(logging.Formatter):
    """Format log records as single-line structured JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts_utc": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        event = getattr(record, "event", None)
        if event is not None:
            payload["event"] = event
        run_id = getattr(record, "run_id", None)
        if run_id is not None:
            payload["run_id"] = run_id
        details = getattr(record, "details", None)
        if isinstance(details, dict) and details:
            payload["details"] = details
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_mlops_logging(cfg: dict[str, Any]) -> logging.Logger:
    """Configure structured JSON logging to file and stderr (keeping stdout clean)."""
    log_cfg = cfg.get("logging", {})
    level_name = str(log_cfg.get("level", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)
    structured_json = bool(log_cfg.get("structured_json", True))
    log_file = log_cfg.get("log_file")

    mon_logger = logging.getLogger("petrotwin.monitoring")
    mon_logger.setLevel(level)
    mon_logger.propagate = False

    # Close and replace any previously attached handlers to avoid duplicate lines across runs/tests
    for existing in list(mon_logger.handlers):
        mon_logger.removeHandler(existing)
        try:
            existing.close()
        except OSError:
            continue

    formatter: logging.Formatter = (
        JsonLogFormatter()
        if structured_json
        else logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(level)
    stderr_handler.setFormatter(formatter)
    mon_logger.addHandler(stderr_handler)

    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        mon_logger.addHandler(file_handler)

    return mon_logger


def load_mlops_config(config_path: str | Path = DEFAULT_MLOPS_CONFIG) -> dict[str, Any]:
    """Load and validate MLOps configuration from YAML."""
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"MLOps config not found: {path}")
    with path.open(encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    if not isinstance(cfg, dict) or cfg.get("schema_version") != "petrotwin-mlops-v1":
        raise ValueError(f"Invalid MLOps config schema in {path}")
    # Enforce non-auto-retrain invariant immediately at config load time
    RetrainPolicyEvaluator.from_config(cfg)
    return cfg


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(path)


@dataclass(frozen=True)
class RegistryEntry:
    package_id: str
    package_version: str
    package_dir: str
    dataset_run_id: str
    manifest_sha256: str
    promoted_at_utc: str
    notes: str = ""


class ModelPackageRegistry:
    """File-backed registry managing active model package version and safe rollback."""

    def __init__(self, registry_path: str | Path) -> None:
        self.registry_path = Path(registry_path)

    def _read_state(self) -> dict[str, Any]:
        if not self.registry_path.exists():
            return {
                "schema_version": "petrotwin-model-registry-v1",
                "active": None,
                "previous": None,
                "history": [],
            }
        return json.loads(self.registry_path.read_text(encoding="utf-8"))

    @staticmethod
    def compute_manifest_sha256(package_dir: str | Path) -> tuple[dict[str, Any], str]:
        manifest_path = Path(package_dir) / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Package manifest not found: {manifest_path}")
        raw_text = manifest_path.read_bytes().decode("utf-8").replace("\r\n", "\n")
        manifest = json.loads(raw_text)
        digest = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        return manifest, digest

    def _to_portable_package_dir(self, pkg_path: Path) -> str:
        """Store repository-relative POSIX paths when inside the workspace; preserve external paths."""
        if not pkg_path.is_absolute():
            return pkg_path.as_posix()
        resolved_pkg = pkg_path.resolve()
        candidates = [Path.cwd().resolve()]
        if len(self.registry_path.resolve().parents) >= 3:
            candidates.append(self.registry_path.resolve().parents[2])
        for base in candidates:
            try:
                rel = resolved_pkg.relative_to(base)
                return rel.as_posix()
            except ValueError:
                continue
        return pkg_path.as_posix()

    def _resolve_package_dir(self, package_dir: str | Path) -> Path:
        """Resolve a stored package_dir relative to workspace root or registry root."""
        p = Path(package_dir)
        if p.is_absolute():
            return p
        cwd_candidate = Path.cwd() / p
        if (cwd_candidate / "manifest.json").exists():
            return cwd_candidate
        if len(self.registry_path.resolve().parents) >= 3:
            repo_candidate = self.registry_path.resolve().parents[2] / p
            if (repo_candidate / "manifest.json").exists():
                return repo_candidate
        return cwd_candidate

    def register_and_promote(
        self,
        package_dir: str | Path,
        *,
        notes: str = "",
    ) -> RegistryEntry:
        """Verify manifest integrity and promote package as active, preserving previous for rollback."""
        pkg_path = Path(package_dir)
        manifest, digest = self.compute_manifest_sha256(pkg_path)

        is_verified = bool(
            manifest.get("roundtrip_verified", False)
            or manifest.get("verification", {}).get("roundtrip_verified", False)
        )
        if not is_verified:
            raise ValueError(
                f"Refusing to promote unverified package at {pkg_path} "
                "(roundtrip_verified is not True)."
            )

        dataset_meta = manifest.get("dataset", {})
        dataset_run_id = str(
            dataset_meta.get("dataset_run_id")
            or dataset_meta.get("provenance", {}).get("dataset_run_id")
            or "unknown"
        )

        entry = RegistryEntry(
            package_id=str(manifest["package_id"]),
            package_version=str(manifest["package_version"]),
            package_dir=self._to_portable_package_dir(pkg_path),
            dataset_run_id=dataset_run_id,
            manifest_sha256=digest,
            promoted_at_utc=_utc_now_iso(),
            notes=notes,
        )

        state = self._read_state()
        current_active = state.get("active")
        if current_active is not None:
            state["previous"] = current_active
        state["active"] = asdict(entry)
        state.setdefault("history", []).append(
            {"action": "promote", "timestamp_utc": entry.promoted_at_utc, "entry": asdict(entry)}
        )
        _atomic_write_json(self.registry_path, state)
        logger.info("Promoted model package %s (%s)", entry.package_id, entry.package_version)
        return entry

    def get_active(self) -> dict[str, Any] | None:
        return self._read_state().get("active")

    def get_previous(self) -> dict[str, Any] | None:
        return self._read_state().get("previous")

    def get_status(self) -> dict[str, Any]:
        state = self._read_state()
        return {
            "registry_path": self.registry_path.as_posix(),
            "active": state.get("active"),
            "previous": state.get("previous"),
            "history_count": len(state.get("history", [])),
        }

    def rollback(self, *, reason: str = "manual_rollback") -> dict[str, Any]:
        """Atomically revert active pointer to the previous verified package."""
        state = self._read_state()
        previous = state.get("previous")
        if previous is None:
            raise RuntimeError("No previous model package available for rollback.")

        prev_dir = self._resolve_package_dir(previous["package_dir"])
        if not (prev_dir / "manifest.json").exists():
            raise FileNotFoundError(
                f"Previous package directory missing manifest.json: {prev_dir}"
            )

        current_active = state.get("active")
        state["active"] = previous
        state["previous"] = current_active
        state.setdefault("history", []).append(
            {
                "action": "rollback",
                "timestamp_utc": _utc_now_iso(),
                "reason": reason,
                "restored_package_id": previous["package_id"],
                "restored_package_version": previous["package_version"],
            }
        )
        _atomic_write_json(self.registry_path, state)
        logger.warning(
            "Rolled back active model package to %s (%s). Reason: %s",
            previous["package_id"],
            previous["package_version"],
            reason,
        )
        return previous


def compute_trigger_fingerprint(
    brent_fingerprint: str,
    fx_fingerprint: str,
    domestic_fingerprint: str = "",
) -> str:
    """Compute a deterministic combined fingerprint for a (Brent, FX[, COMECO]) snapshot."""
    raw = (
        f"{brent_fingerprint}|{fx_fingerprint}|{domestic_fingerprint}"
        if domestic_fingerprint
        else f"{brent_fingerprint}|{fx_fingerprint}"
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class MarketSnapshot:
    brent_date: str | None
    brent_value: float | None
    brent_fingerprint: str
    fx_date: str | None
    fx_value: float | None
    fx_fingerprint: str
    trigger_fingerprint: str = ""
    captured_at_utc: str = field(default_factory=_utc_now_iso)
    domestic_date: str | None = None
    domestic_fingerprint: str = ""

    def __post_init__(self) -> None:
        if not self.trigger_fingerprint:
            object.__setattr__(
                self,
                "trigger_fingerprint",
                compute_trigger_fingerprint(
                    self.brent_fingerprint,
                    self.fx_fingerprint,
                    self.domestic_fingerprint,
                ),
            )


@dataclass(frozen=True)
class TriggerDecision:
    should_trigger: bool
    changed_sources: list[str]
    reason: str
    snapshot: MarketSnapshot


def _latest_market_row_from_csv(path: Path, series_hint: str) -> tuple[str | None, float | None, str]:
    """Extract latest non-null observation (date, value, fingerprint) from a raw or processed CSV."""
    if not path.exists():
        return None, None, "missing"

    df = pd.read_csv(path)
    if df.empty:
        return None, None, "empty"

    date_col = next(
        (c for c in ("observation_date", "date", "Date", "Ngay", "timestamp") if c in df.columns),
        df.columns[0],
    )
    value_col = next(
        (
            c
            for c in (
                "value",
                "price_usd_per_barrel",
                "rate_vnd_per_usd",
                "brent_usd_per_barrel",
                "usd_vnd_rate",
                "Close",
                "Price",
                "price",
                "rate",
                "sell",
                "transfer",
            )
            if c in df.columns
        ),
        df.columns[-1],
    )

    work = df[[date_col, value_col]].copy()
    work["_parsed_date"] = pd.to_datetime(work[date_col], errors="coerce")
    work["_parsed_val"] = pd.to_numeric(work[value_col], errors="coerce")
    work = work.dropna(subset=["_parsed_date", "_parsed_val"]).sort_values("_parsed_date")
    if work.empty:
        return None, None, "no_valid_rows"

    last = work.iloc[-1]
    latest_date = last["_parsed_date"].strftime("%Y-%m-%d")
    latest_val = round(float(last["_parsed_val"]), 6)
    raw_sig = f"{series_hint}|{latest_date}|{latest_val:.6f}|{len(work)}"
    fingerprint = hashlib.sha256(raw_sig.encode("utf-8")).hexdigest()[:16]
    return latest_date, latest_val, fingerprint


def _latest_domestic_signature_from_csv(path: Path) -> tuple[str | None, str]:
    """Extract latest valid COMECO domestic fuel effective date and deterministic fingerprint."""
    if not path.exists():
        return None, ""
    df = pd.read_csv(path)
    if df.empty or "effective_date" not in df.columns or "price_vnd_per_liter" not in df.columns:
        return None, ""
    work = df.copy()
    work["_eff"] = pd.to_datetime(work["effective_date"], errors="coerce")
    work["_price"] = pd.to_numeric(work["price_vnd_per_liter"], errors="coerce")
    work = work.dropna(subset=["_eff", "_price"])
    work = work[work["_price"] > 0]
    if work.empty:
        return None, ""
    latest_eff = work["_eff"].max()
    latest_date = latest_eff.strftime("%Y-%m-%d")
    latest_rows = work[work["_eff"] == latest_eff].sort_values(
        [c for c in ("product_name", "effective_time") if c in work.columns]
    )
    sig_parts = [
        f"{r.get('product_name', '')}={float(r['_price']):.2f}"
        for _, r in latest_rows.iterrows()
    ]
    raw_sig = f"domestic_fuel|{latest_date}|{'|'.join(sig_parts)}|{len(work)}"
    return latest_date, hashlib.sha256(raw_sig.encode("utf-8")).hexdigest()[:16]


class MarketChangeTrigger:
    """Detect whether Brent, USD/VND, or COMECO domestic fuel changed since the last run.

    Coalesces multiple changed sources arriving in the same batch into a single trigger decision
    and skips unchanged/duplicate snapshots.
    """

    def __init__(
        self,
        *,
        state_path: str | Path,
        brent_csv: str | Path,
        fx_csv: str | Path,
        domestic_csv: str | Path | None = None,
    ) -> None:
        self.state_path = Path(state_path)
        self.brent_csv = Path(brent_csv)
        self.fx_csv = Path(fx_csv)
        self.domestic_csv = Path(domestic_csv) if domestic_csv is not None else None

    def read_current_snapshot(self) -> MarketSnapshot:
        brent_date, brent_val, brent_fp = _latest_market_row_from_csv(self.brent_csv, "brent")
        fx_date, fx_val, fx_fp = _latest_market_row_from_csv(self.fx_csv, "fx")
        dom_date, dom_fp = (
            _latest_domestic_signature_from_csv(self.domestic_csv)
            if self.domestic_csv is not None
            else (None, "")
        )
        return MarketSnapshot(
            brent_date=brent_date,
            brent_value=brent_val,
            brent_fingerprint=brent_fp,
            fx_date=fx_date,
            fx_value=fx_val,
            fx_fingerprint=fx_fp,
            domestic_date=dom_date,
            domestic_fingerprint=dom_fp,
        )

    def read_last_state(self) -> dict[str, Any] | None:
        if not self.state_path.exists():
            return None
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def evaluate(
        self,
        *,
        explicit_changed_sources: list[str] | None = None,
        force: bool = False,
    ) -> TriggerDecision:
        """Decide whether a new forecast / retrain event should be executed."""
        snapshot = self.read_current_snapshot()
        watched = ["brent", "fx"] + (["domestic_fuel"] if self.domestic_csv is not None else [])

        if force:
            return TriggerDecision(
                should_trigger=True,
                changed_sources=watched,
                reason="forced_manual_trigger",
                snapshot=snapshot,
            )

        last_state = self.read_last_state()
        if last_state is None:
            snapshot_changed = list(watched)
        else:
            snapshot_changed = []
            if last_state.get("brent_fingerprint") != snapshot.brent_fingerprint:
                snapshot_changed.append("brent")
            if last_state.get("fx_fingerprint") != snapshot.fx_fingerprint:
                snapshot_changed.append("fx")
            if (
                self.domestic_csv is not None
                and snapshot.domestic_fingerprint
                and last_state.get("domestic_fingerprint") != snapshot.domestic_fingerprint
            ):
                snapshot_changed.append("domestic_fuel")

        if explicit_changed_sources is not None:
            relevant = sorted(set(explicit_changed_sources).intersection(watched))
            if not relevant:
                return TriggerDecision(
                    should_trigger=False,
                    changed_sources=[],
                    reason="t14_event_no_brent_or_fx_change",
                    snapshot=snapshot,
                )

            effective_changed = (
                relevant
                if last_state is None
                else sorted(set(relevant).intersection(snapshot_changed))
            )
            if not effective_changed:
                return TriggerDecision(
                    should_trigger=False,
                    changed_sources=[],
                    reason="t14_event_duplicate_snapshot_skipped",
                    snapshot=snapshot,
                )
            return TriggerDecision(
                should_trigger=True,
                changed_sources=effective_changed,
                reason=f"t14_event_changed_{'_and_'.join(effective_changed)}",
                snapshot=snapshot,
            )

        if last_state is None:
            return TriggerDecision(
                should_trigger=True,
                changed_sources=list(watched),
                reason="initial_forecast_run_no_prior_state",
                snapshot=snapshot,
            )

        if snapshot_changed:
            return TriggerDecision(
                should_trigger=True,
                changed_sources=snapshot_changed,
                reason=f"market_data_changed_{'_and_'.join(snapshot_changed)}",
                snapshot=snapshot,
            )

        return TriggerDecision(
            should_trigger=False,
            changed_sources=[],
            reason="unchanged_brent_and_fx_skipped",
            snapshot=snapshot,
        )

    def record_triggered(self, snapshot: MarketSnapshot, *, forecast_batch_id: str) -> None:
        """Persist snapshot fingerprint after a forecast batch succeeds."""
        payload = asdict(snapshot)
        payload["last_forecast_batch_id"] = forecast_batch_id
        payload["recorded_at_utc"] = _utc_now_iso()
        _atomic_write_json(self.state_path, payload)


@dataclass(frozen=True)
class RetrainDecision:
    retrain_recommended: bool
    auto_retrain_allowed: bool
    requires_human_approval: bool
    reasons: list[str]
    official_periods_since_train: int
    current_mae: float | None
    current_rmse: float | None
    reconciled_count: int


class RetrainPolicyEvaluator:
    """Controlled retraining gate.

    Policy invariants:
    1. NEVER auto-retrain on raw market data arrival (`auto_retrain_allowed` is always False).
    2. Recommend controlled retraining ONLY when:
       - At least `N` official domestic price adjustment periods have elapsed since last training, OR
       - Reconciled live MAE/RMSE exceeds configured thresholds with sufficient reconciled samples.
    3. Human review & approval is required before promoting any retrained package.
    """

    def __init__(
        self,
        *,
        min_official_periods: int = 4,
        mae_threshold_vnd: float = 450.0,
        rmse_threshold_vnd: float = 600.0,
        min_reconciled_records: int = 8,
        require_human_approval: bool = True,
    ) -> None:
        if min_official_periods < 1:
            raise ValueError("min_official_periods must be >= 1")
        self.min_official_periods = min_official_periods
        self.mae_threshold_vnd = mae_threshold_vnd
        self.rmse_threshold_vnd = rmse_threshold_vnd
        self.min_reconciled_records = min_reconciled_records
        self.require_human_approval = require_human_approval

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> RetrainPolicyEvaluator:
        rp = cfg.get("retrain_policy", {})
        if rp.get("auto_retrain_on_new_data", False):
            raise ValueError(
                "Policy violation: auto_retrain_on_new_data MUST be false in PetroTwin MLOps."
            )
        return cls(
            min_official_periods=int(rp.get("min_official_periods_between_retrains", 4)),
            mae_threshold_vnd=float(rp.get("mae_threshold_vnd", 450.0)),
            rmse_threshold_vnd=float(rp.get("rmse_threshold_vnd", 600.0)),
            min_reconciled_records=int(rp.get("min_reconciled_records_for_error_trigger", 8)),
            require_human_approval=bool(rp.get("require_human_approval", True)),
        )

    def evaluate(
        self,
        *,
        official_periods_since_train: int,
        current_mae: float | None = None,
        current_rmse: float | None = None,
        reconciled_count: int = 0,
    ) -> RetrainDecision:
        reasons: list[str] = []

        if official_periods_since_train >= self.min_official_periods:
            reasons.append(
                f"scheduled_cadence_reached: {official_periods_since_train} official periods "
                f">= threshold {self.min_official_periods}"
            )

        if reconciled_count >= self.min_reconciled_records:
            if current_mae is not None and current_mae > self.mae_threshold_vnd:
                reasons.append(
                    f"mae_threshold_breached: {current_mae:.2f} > {self.mae_threshold_vnd:.2f} VND/liter"
                )
            if current_rmse is not None and current_rmse > self.rmse_threshold_vnd:
                reasons.append(
                    f"rmse_threshold_breached: {current_rmse:.2f} > {self.rmse_threshold_vnd:.2f} VND/liter"
                )

        if not reasons:
            reasons.append("within_policy_bounds_no_retrain_needed")

        return RetrainDecision(
            retrain_recommended=bool(
                official_periods_since_train >= self.min_official_periods
                or (
                    reconciled_count >= self.min_reconciled_records
                    and (
                        (current_mae is not None and current_mae > self.mae_threshold_vnd)
                        or (current_rmse is not None and current_rmse > self.rmse_threshold_vnd)
                    )
                )
            ),
            auto_retrain_allowed=False,
            requires_human_approval=self.require_human_approval,
            reasons=reasons,
            official_periods_since_train=official_periods_since_train,
            current_mae=current_mae,
            current_rmse=current_rmse,
            reconciled_count=reconciled_count,
        )
