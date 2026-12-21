export interface HealthResponse {
  status: "ok" | "degraded";
  service: string;
  checked_at_utc: string;
  package_loaded: boolean;
  package_id: string | null;
  package_version: string | null;
  primary_model_version: string | null;
  backup_model_version: string | null;
  dataset_run_id: string | null;
  any_data_stale: boolean;
}

export interface ReadyResponse {
  ready: boolean;
  status: "ready" | "not_ready";
  service: string;
  checked_at_utc: string;
  package_loaded: boolean;
  package_id: string | null;
  package_version: string | null;
  reason: string | null;
}

export interface ProductMeta {
  product_id: string;
  unit_code: string;
  latest_price: number | null;
  latest_effective_at_local: string | null;
}

export interface LatestMarketSnapshot {
  brent_usd_per_barrel: number | null;
  brent_observation_date: string | null;
  usd_vnd_rate: number | null;
  fx_observation_date: string | null;
}

export interface ProductsOverviewResponse {
  products: ProductMeta[];
  default_products: string[];
  latest_market: LatestMarketSnapshot;
}

export interface ScenarioNoBog {
  predicted_price: number;
  unit_code: string;
  model_version: string;
  model_role: string;
}

export interface ScenarioWithBog {
  available: boolean;
  predicted_price: number | null;
  assumed_bog_amount: number | null;
  scenario_delta: number | null;
  unit_code: string;
  assumption_note: string;
}

export interface BogProbabilityResult {
  p_spend: number | null;
  p_no_spend: number | null;
  threshold: number;
  predicted_label: string | null;
  confidence_band: string;
  calibration_verified: boolean;
  provisional_note: string;
}

export interface ShapFeatureContribution {
  feature_name: string;
  feature_group: string;
  shap_value: number;
  abs_shap_value: number;
  direction: string;
}

export interface ExplanationPayload {
  status: "available" | "unavailable";
  unavailable_reason: string | null;
  explainer_model: string | null;
  base_value: number | null;
  y_pred_explained: number | null;
  top_driver: string | null;
  contributions_vnd: Record<string, number>;
  top_features: ShapFeatureContribution[];
  specification_status: Record<string, unknown>;
  answers: Record<string, string>;
  causal_interpretation: boolean;
}

export interface ProductForecastItem {
  forecast_id: string;
  product_id: string;
  horizon: number;
  unit_code: string;
  target_effective_at_local: string;
  latest_domestic_price: number | null;
  used_fallback: boolean;
  fallback_reason: string | null;
  component_status: Record<string, string>;
  scenario_no_bog: ScenarioNoBog;
  scenario_with_bog: ScenarioWithBog;
  bog_probability: BogProbabilityResult;
  explanation?: ExplanationPayload | null;
}

export interface ForecastRequest {
  product_ids?: string[] | null;
  target_effective_at_local?: string | null;
  brent_usd_per_barrel?: number | null;
  brent_observation_date?: string | null;
  usd_vnd_rate?: number | null;
  fx_observation_date?: string | null;
  model_role?: "primary" | "backup";
  persist_to_log?: boolean;
  trigger_source?: string;
}

export interface ForecastResponse {
  batch_id: string;
  forecasted_at_utc: string;
  timezone: string;
  currency: string;
  package_id: string;
  package_version: string;
  model_role: string;
  model_version: string;
  dataset_run_id: string;
  execution_duration_ms?: number;
  disclaimer: string;
  inputs_used?: Record<string, unknown>;
  forecasts: ProductForecastItem[];
}

export interface LatestForecastsResponse {
  available: boolean;
  source: string;
  batch_id?: string;
  latest_forecasted_at_utc: string | null;
  forecasted_at_utc?: string;
  age_hours: number | null;
  timezone?: string;
  currency?: string;
  package_id?: string | null;
  package_version?: string | null;
  model_role: string | null;
  model_version?: string;
  dataset_run_id?: string | null;
  disclaimer: string;
  forecasts: ProductForecastItem[];
}

export interface OfficialPricePoint {
  effective_at_local: string;
  product_id: string;
  price_value: number;
  brent_usd_per_barrel: number | null;
  usd_vnd_rate: number | null;
}

export interface LoggedForecastRow {
  forecast_id: string;
  batch_id: string;
  forecasted_at_utc: string;
  target_effective_at_local: string;
  product_id: string;
  unit_code: string;
  horizon: number;
  package_id?: string;
  package_version?: string;
  model_version: string;
  model_role: string;
  trigger_source?: string;
  brent_usd_per_barrel?: number | null;
  usd_vnd_rate?: number | null;
  latest_domestic_price?: number | null;
  scenario_no_bog: number;
  scenario_with_bog: number | null;
  assumed_bog_amount: number | null;
  scenario_delta?: number | null;
  bog_probability: number | null;
  bog_predicted_label?: string | null;
  actual_price: number | null;
  abs_error: number | null;
  status: string;
  explanation?: ExplanationPayload | null;
}

export interface ForecastHistoryResponse {
  product_id: string | null;
  official_actuals: OfficialPricePoint[];
  continuous_forecasts: LoggedForecastRow[];
}

export interface ReconciliationRunItem {
  reconciliation_id: string;
  reconciled_at_utc: string;
  matched_count: number;
  total_reconciled_count: number;
  mae: number | null;
  rmse: number | null;
  mape: number | null;
  directional_accuracy: number | null;
  retrain_recommended: boolean;
  notes: string | null;
}

export interface ReconciliationHistoryResponse {
  count: number;
  runs: ReconciliationRunItem[];
}

export interface DataFreshnessSource {
  latest_date?: string | null;
  age_days?: number | null;
  max_age_days?: number;
  stale: boolean;
}

export interface DataFreshnessReport {
  checked_at_utc?: string;
  any_stale: boolean;
  sources: Record<string, DataFreshnessSource>;
}

export interface MonitoringMetricsResponse {
  live_monitoring?: {
    overall?: Record<string, number | null>;
    by_product?: Record<string, Record<string, number | null>>;
    by_horizon?: Record<string, Record<string, number | null>>;
    by_model_version?: Record<string, Record<string, number | null>>;
    counts?: Record<string, number>;
  };
  freshness?: DataFreshnessReport;
  independent_audit_t42?: {
    summary?: Record<string, unknown> | null;
    price_metrics?: Array<Record<string, unknown>>;
  } | null;
  disclaimer?: string;
}

export interface StatusResponse {
  health?: HealthResponse;
  freshness?: DataFreshnessReport;
  forecast_log_summary?: Record<string, number>;
  registry?: Record<string, unknown>;
  retrain_policy?: Record<string, unknown>;
  alerts?: Array<Record<string, unknown>>;
  load_error?: string | null;
}
