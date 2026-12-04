"use client";

import Image from "next/image";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { petroTwinApi, PetroTwinApiError } from "@/lib/api";
import {
  formatDelta,
  formatPct,
  formatShortTime,
  formatVnd,
  PRODUCT_LABELS,
  TARGET_PRODUCTS,
} from "@/lib/format";
import { getProductLabel, UI_TEXT, type Locale, type ThemeMode } from "@/lib/i18n";
import type {
  ForecastHistoryResponse,
  ForecastRequest,
  ForecastResponse,
  HealthResponse,
  LoggedForecastRow,
  MonitoringMetricsResponse,
  ProductForecastItem,
  ProductsOverviewResponse,
  ReadyResponse,
  ReconciliationHistoryResponse,
  StatusResponse,
} from "@/lib/types";
import { MarketCharts } from "./MarketCharts";
import { MetricCard } from "./MetricCard";
import {
  MLOpsMonitoringView,
  ModelPerformanceView,
  SystemHealthView,
} from "./MonitoringTables";
import { PriceChart } from "./PriceChart";
import {
  EmptyPanel,
  ErrorPanel,
  FallbackBanner,
  LoadingPanel,
  StaleDataBanner,
} from "./StatePanels";
import { NAV_ITEMS, type SectionId, TradingSidebar } from "./TradingSidebar";
import { XaiPanel } from "./XaiPanel";

function loggedRowToForecastItem(row: LoggedForecastRow): ProductForecastItem {
  const withBogAvailable = row.scenario_with_bog !== null && Number.isFinite(row.scenario_with_bog);
  return {
    forecast_id: row.forecast_id,
    product_id: row.product_id,
    horizon: row.horizon ?? 1,
    unit_code: row.unit_code || "VND/liter",
    target_effective_at_local: row.target_effective_at_local,
    latest_domestic_price: row.latest_domestic_price ?? null,
    used_fallback: false,
    fallback_reason: null,
    component_status: {
      price: "available",
      bog_probability: row.bog_probability !== null ? "available" : "unavailable",
      bog_scenario: withBogAvailable ? "available" : "unavailable",
      explanation: row.explanation?.status ?? "unavailable",
    },
    scenario_no_bog: {
      predicted_price: row.scenario_no_bog,
      unit_code: row.unit_code || "VND/liter",
      model_version: row.model_version,
      model_role: row.model_role,
    },
    scenario_with_bog: {
      available: withBogAvailable,
      predicted_price: row.scenario_with_bog,
      assumed_bog_amount: row.assumed_bog_amount,
      scenario_delta: row.scenario_delta ?? null,
      unit_code: row.unit_code || "VND/liter",
      assumption_note: withBogAvailable
        ? "Logged illustrative conditional BOG scenario (non-causal, not officially verified)."
        : "With-BOG scenario was not activated or unavailable for this logged forecast.",
    },
    bog_probability: {
      p_spend: row.bog_probability,
      p_no_spend: row.bog_probability !== null ? 1 - row.bog_probability : null,
      threshold: 0.5,
      predicted_label: row.bog_predicted_label ?? null,
      confidence_band: "logged",
      calibration_verified: false,
      provisional_note: "Logged provisional binary P(SPEND) record (calibration_verified=false).",
    },
    explanation: row.explanation ?? {
      status: "unavailable",
      unavailable_reason: "No explanation payload persisted on this historical forecast record.",
      causal_interpretation: false,
      explainer_model: "xgboost-t31-tuned-v1",
      base_value: null,
      y_pred_explained: null,
      top_driver: null,
      contributions_vnd: {},
      top_features: [],
      specification_status: {
        original_verified_questions: [],
        supplementary_questions: [],
        verified_questions: [],
        unresolved_questions: [],
        verified_count: 0,
        unresolved_count: 0,
        q6_spec_source: "supplementary_specification",
        q6_spec_doc: "docs/T33_Q6_Specification.md",
        t33_completion_status: "DONE_WITH_SUPPLEMENTARY_Q6",
      },
      answers: {},
    },
  };
}

export function PetroTwinWorkspace() {
  const [locale, setLocale] = useState<Locale>("vi");
  const [theme, setTheme] = useState<ThemeMode>("dark");
  const [section, setSection] = useState<SectionId>("overview");
  const [selectedProduct, setSelectedProduct] = useState<string>(TARGET_PRODUCTS[1]);
  const [modelRole, setModelRole] = useState<"primary" | "backup">("primary");
  const [brentOverride, setBrentOverride] = useState<string>("");
  const [fxOverride, setFxOverride] = useState<string>("");
  const [persistToLog, setPersistToLog] = useState<boolean>(false);
  const autoForecastedRef = useRef(false);

  const t = UI_TEXT[locale];
  const numberLocale = locale === "en" ? "en-US" : "vi-VN";

  useEffect(() => {
    try {
      const savedLocale = window.localStorage.getItem("petrotwin_locale");
      if (savedLocale === "vi" || savedLocale === "en") setLocale(savedLocale);
      const savedTheme = window.localStorage.getItem("petrotwin_theme");
      if (savedTheme === "dark" || savedTheme === "light") setTheme(savedTheme);
    } catch {
      // Ignore storage access errors in restricted environments
    }
  }, []);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    try {
      window.localStorage.setItem("petrotwin_theme", theme);
    } catch {
      // ignore
    }
  }, [theme]);

  useEffect(() => {
    document.documentElement.lang = locale;
    try {
      window.localStorage.setItem("petrotwin_locale", locale);
    } catch {
      // ignore
    }
  }, [locale]);

  const [loading, setLoading] = useState(true);
  const [forecasting, setForecasting] = useState(false);
  const [reconciling, setReconciling] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [readyInfo, setReadyInfo] = useState<{
    ok: boolean;
    status: number;
    body: ReadyResponse;
  } | null>(null);
  const [statusData, setStatusData] = useState<StatusResponse | null>(null);
  const [productsData, setProductsData] = useState<ProductsOverviewResponse | null>(null);
  const [forecastBatch, setForecastBatch] = useState<ForecastResponse | null>(null);
  const [selectedLoggedRow, setSelectedLoggedRow] = useState<LoggedForecastRow | null>(null);
  const [historyData, setHistoryData] = useState<ForecastHistoryResponse | null>(null);
  const [metricsData, setMetricsData] = useState<MonitoringMetricsResponse | null>(null);
  const [reconcileHistory, setReconcileHistory] = useState<ReconciliationHistoryResponse | null>(
    null
  );

  const loadCoreData = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [h, r, s, p, m, rh] = await Promise.all([
        petroTwinApi.getHealth(),
        petroTwinApi.getReady(),
        petroTwinApi.getStatus(),
        petroTwinApi.getProducts(),
        petroTwinApi.getMonitoringMetrics(),
        petroTwinApi.getReconciliationHistory(50),
      ]);
      setHealth(h);
      setReadyInfo(r);
      setStatusData(s);
      setProductsData(p);
      setMetricsData(m);
      setReconcileHistory(rh);
      setLastUpdated(new Date().toISOString());
    } catch (err) {
      setErrorMsg(
        err instanceof PetroTwinApiError
          ? `${err.code} (${err.statusCode}): ${err.message}`
          : "Unable to connect to PetroTwin FastAPI backend."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  const loadProductHistory = useCallback(async (pid: string) => {
    try {
      const hist = await petroTwinApi.getForecastHistory(pid, 100, 40);
      setHistoryData(hist);
    } catch {
      setHistoryData(null);
    }
  }, []);

  const runLiveForecast = useCallback(async () => {
    setForecasting(true);
    setErrorMsg(null);
    try {
      const payload: ForecastRequest = {
        product_ids: [...TARGET_PRODUCTS],
        model_role: modelRole,
        persist_to_log: persistToLog,
        trigger_source: "nextjs_terminal_manual",
      };
      const brentNum = brentOverride.trim() ? Number(brentOverride.trim()) : null;
      const fxNum = fxOverride.trim() ? Number(fxOverride.trim()) : null;
      if (brentNum !== null && Number.isFinite(brentNum) && brentNum > 0) {
        payload.brent_usd_per_barrel = brentNum;
        payload.brent_observation_date =
          productsData?.latest_market.brent_observation_date ?? undefined;
      }
      if (fxNum !== null && Number.isFinite(fxNum) && fxNum > 0) {
        payload.usd_vnd_rate = fxNum;
        payload.fx_observation_date =
          productsData?.latest_market.fx_observation_date ?? undefined;
      }
      const res = await petroTwinApi.createForecast(payload);
      setForecastBatch(res);
      setSelectedLoggedRow(null);
      setLastUpdated(res.forecasted_at_utc);
      if (persistToLog) {
        await loadProductHistory(selectedProduct);
      }
    } catch (err) {
      setErrorMsg(
        err instanceof PetroTwinApiError
          ? `Forecast error (${err.statusCode}): ${err.message}`
          : "Forecast request failed."
      );
    } finally {
      setForecasting(false);
    }
  }, [
    modelRole,
    persistToLog,
    brentOverride,
    fxOverride,
    productsData,
    selectedProduct,
    loadProductHistory,
  ]);

  const triggerReconciliation = useCallback(async () => {
    setReconciling(true);
    setErrorMsg(null);
    try {
      await petroTwinApi.runReconciliation(48.0);
      const [m, rh] = await Promise.all([
        petroTwinApi.getMonitoringMetrics(),
        petroTwinApi.getReconciliationHistory(50),
      ]);
      setMetricsData(m);
      setReconcileHistory(rh);
      setLastUpdated(new Date().toISOString());
    } catch (err) {
      setErrorMsg(
        err instanceof PetroTwinApiError
          ? `Reconciliation error (${err.statusCode}): ${err.message}`
          : "Failed to run actual-vs-forecast reconciliation."
      );
    } finally {
      setReconciling(false);
    }
  }, []);

  useEffect(() => {
    void loadCoreData();
  }, [loadCoreData]);

  useEffect(() => {
    if (!loading && !errorMsg) {
      setSelectedLoggedRow(null);
      void loadProductHistory(selectedProduct);
    }
  }, [selectedProduct, loading, errorMsg, loadProductHistory]);

  // Auto-generate an initial non-persisted live forecast once core data is ready so
  // users immediately see BOTH the Actual Price line and Forecast line on the chart.
  useEffect(() => {
    if (!loading && !errorMsg && productsData && !autoForecastedRef.current) {
      autoForecastedRef.current = true;
      void petroTwinApi
        .createForecast({
          product_ids: [...TARGET_PRODUCTS],
          model_role: modelRole,
          persist_to_log: false,
          trigger_source: "nextjs_auto_preview",
        })
        .then((res) => {
          setForecastBatch(res);
          setLastUpdated(res.forecasted_at_utc);
        })
        .catch(() => {
          // Non-fatal: user can still trigger forecast manually
        });
    }
  }, [loading, errorMsg, productsData, modelRole]);

  const activeForecast: ProductForecastItem | null = useMemo(() => {
    if (selectedLoggedRow && selectedLoggedRow.product_id === selectedProduct) {
      return loggedRowToForecastItem(selectedLoggedRow);
    }
    if (!forecastBatch) return null;
    return (
      forecastBatch.forecasts.find((f) => f.product_id === selectedProduct) ??
      forecastBatch.forecasts[0] ??
      null
    );
  }, [forecastBatch, selectedLoggedRow, selectedProduct]);

  const targetProductsMeta = useMemo(() => {
    if (!productsData) return [];
    const byId = new Map(productsData.products.map((p) => [p.product_id, p]));
    return TARGET_PRODUCTS.map((pid) => byId.get(pid)).filter(Boolean);
  }, [productsData]);

  const selectedUnit =
    productsData?.products.find((p) => p.product_id === selectedProduct)?.unit_code ?? "VND/liter";
  const selectedProductMeta =
    productsData?.products.find((p) => p.product_id === selectedProduct) ?? null;
  const freshnessSources = metricsData?.freshness?.sources ?? statusData?.freshness?.sources ?? {};
  const anyStale = Boolean(metricsData?.freshness?.any_stale ?? health?.any_data_stale);

  const forecastDeltaNoBog =
    activeForecast &&
    selectedProductMeta?.latest_price !== null &&
    selectedProductMeta?.latest_price !== undefined
      ? activeForecast.scenario_no_bog.predicted_price - selectedProductMeta.latest_price
      : null;

  const currentNavLabel =
    NAV_ITEMS.find((n) => n.id === section)?.key
      ? t.nav[NAV_ITEMS.find((n) => n.id === section)!.key]
      : t.nav.overview;

  return (
    <div className="min-h-screen bg-[#f4f6f9] text-slate-900 transition-colors dark:bg-[#07080a] dark:text-zinc-100 lg:flex">
      <TradingSidebar
        section={section}
        onSelect={setSection}
        readyOk={readyInfo ? readyInfo.ok : null}
        readyStatus={readyInfo?.status}
        packageId={health?.package_id ?? null}
        locale={locale}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Clean Top Header Bar with Language (VI/EN) & Theme (Light/Dark) Switchers */}
        <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur dark:border-white/[0.07] dark:bg-[#07080a]/95">
          <div className="mx-auto flex w-full max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 lg:px-6">
            <div className="flex items-center gap-3">
              <div className="overflow-hidden rounded-md bg-white px-1.5 py-0.5 dark:bg-black lg:hidden">
                <Image
                  src="/petrotwin-logo.jpg"
                  alt="PetroTwin"
                  width={90}
                  height={60}
                  priority
                  className="h-8 w-auto object-contain invert dark:invert-0"
                />
              </div>
              <div>
                <h1 className="text-base font-semibold tracking-tight text-slate-900 dark:text-white sm:text-lg">
                  {currentNavLabel}
                </h1>
                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs text-slate-500 dark:text-zinc-400">
                  <span className="inline-flex items-center gap-1.5">
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        readyInfo?.ok ? "bg-emerald-500" : "bg-red-500"
                      }`}
                    />
                    {readyInfo
                      ? readyInfo.ok
                        ? t.apiReady
                        : `${t.errorPrefix} ${readyInfo.status}`
                      : t.apiConnecting}
                  </span>
                  <span className="text-slate-300 dark:text-zinc-600">·</span>
                  <span
                    className={
                      anyStale
                        ? "text-amber-600 dark:text-amber-400"
                        : "text-emerald-600 dark:text-emerald-400"
                    }
                  >
                    {anyStale ? t.staleWarning : t.freshData}
                  </span>
                  {lastUpdated && (
                    <>
                      <span className="hidden text-slate-300 dark:text-zinc-600 sm:inline">·</span>
                      <span className="hidden tabular-nums sm:inline">
                        {t.updatedAt} {formatShortTime(lastUpdated)} UTC
                      </span>
                    </>
                  )}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label={t.selectProductAria}
                value={selectedProduct}
                onChange={(e) => setSelectedProduct(e.target.value)}
                className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-800 transition hover:border-slate-400 focus:border-sky-600 focus:outline-none dark:border-white/[0.1] dark:bg-[#0e1014] dark:text-zinc-100 dark:hover:border-white/25 dark:focus:border-white sm:text-sm"
              >
                {TARGET_PRODUCTS.map((pid) => (
                  <option key={pid} value={pid}>
                    {getProductLabel(pid, locale)}
                  </option>
                ))}
              </select>

              <select
                aria-label={t.selectModelAria}
                value={modelRole}
                onChange={(e) => setModelRole(e.target.value as "primary" | "backup")}
                className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-800 transition hover:border-slate-400 focus:border-sky-600 focus:outline-none dark:border-white/[0.1] dark:bg-[#0e1014] dark:text-zinc-100 dark:hover:border-white/25 dark:focus:border-white sm:text-sm"
              >
                <option value="primary">{t.modelPrimary}</option>
                <option value="backup">{t.modelBackup}</option>
              </select>

              {/* Language Switcher (VI | EN) */}
              <div
                role="group"
                aria-label={t.switchLangAria}
                className="inline-flex items-center rounded-lg border border-slate-300 bg-slate-100 p-0.5 text-xs font-semibold dark:border-white/[0.1] dark:bg-[#0e1014]"
              >
                <button
                  type="button"
                  onClick={() => setLocale("vi")}
                  aria-pressed={locale === "vi"}
                  className={`rounded-md px-2 py-1.5 transition ${
                    locale === "vi"
                      ? "bg-slate-900 text-white dark:bg-white dark:text-zinc-950"
                      : "text-slate-600 hover:text-slate-900 dark:text-zinc-400 dark:hover:text-white"
                  }`}
                >
                  VI
                </button>
                <button
                  type="button"
                  onClick={() => setLocale("en")}
                  aria-pressed={locale === "en"}
                  className={`rounded-md px-2 py-1.5 transition ${
                    locale === "en"
                      ? "bg-slate-900 text-white dark:bg-white dark:text-zinc-950"
                      : "text-slate-600 hover:text-slate-900 dark:text-zinc-400 dark:hover:text-white"
                  }`}
                >
                  EN
                </button>
              </div>

              {/* Dark / Light Mode Toggle */}
              <button
                type="button"
                onClick={() => setTheme((prev) => (prev === "dark" ? "light" : "dark"))}
                aria-label={t.switchThemeAria}
                title={t.switchThemeAria}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-white/[0.1] dark:bg-[#0e1014] dark:text-zinc-200 dark:hover:bg-white/[0.06]"
              >
                <span aria-hidden="true">{theme === "dark" ? "☀️" : "🌙"}</span>
                <span className="hidden sm:inline">
                  {theme === "dark" ? t.themeLight : t.themeDark}
                </span>
              </button>

              <button
                type="button"
                disabled={forecasting || loading}
                onClick={() => void runLiveForecast()}
                className="rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-sky-700 disabled:opacity-50 dark:bg-white dark:text-zinc-950 dark:hover:bg-zinc-200 sm:text-sm"
              >
                {forecasting ? t.running : t.runForecast}
              </button>
            </div>
          </div>

          {/* Mobile Quick Navigation Pills */}
          <div className="flex gap-1.5 overflow-x-auto border-t border-slate-200/80 px-4 py-2 dark:border-white/[0.06] lg:hidden">
            {NAV_ITEMS.map((item) => {
              const active = section === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setSection(item.id)}
                  className={`shrink-0 rounded-full px-3 py-1 text-xs font-medium transition ${
                    active
                      ? "bg-slate-900 text-white dark:bg-white dark:text-zinc-950"
                      : "bg-slate-100 text-slate-600 dark:bg-white/[0.05] dark:text-zinc-300"
                  }`}
                >
                  {t.nav[item.key]}
                </button>
              );
            })}
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 space-y-5 p-4 lg:p-6">
          <StaleDataBanner sources={freshnessSources} locale={locale} />
          {errorMsg && (
            <ErrorPanel
              title={t.connectionErrorTitle}
              message={errorMsg}
              onRetry={() => void loadCoreData()}
              retryLabel={t.retry}
              locale={locale}
            />
          )}

          {loading ? (
            <LoadingPanel label={t.loadingApi} />
          ) : (
            <>
              {/* OVERVIEW — Chart-First Intuitive Layout */}
              {section === "overview" && (
                <section className="space-y-4">
                  {/* Compact Secondary Context Bar: Market inputs + Model + Status */}
                  <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-xs shadow-sm dark:border-white/[0.06] dark:bg-[#0e1014] dark:shadow-none sm:text-sm">
                    <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
                      <div className="flex items-baseline gap-2">
                        <span className="text-slate-500 dark:text-zinc-400">Brent</span>
                        <span className="font-semibold tabular-nums text-slate-900 dark:text-white">
                          {productsData?.latest_market.brent_usd_per_barrel !== null &&
                          productsData?.latest_market.brent_usd_per_barrel !== undefined
                            ? `${productsData.latest_market.brent_usd_per_barrel} USD/bbl`
                            : t.noData}
                        </span>
                        {productsData?.latest_market.brent_observation_date && (
                          <span className="text-xs text-slate-400 dark:text-zinc-500">
                            ({productsData.latest_market.brent_observation_date})
                          </span>
                        )}
                      </div>

                      <div className="flex items-baseline gap-2">
                        <span className="text-slate-500 dark:text-zinc-400">USD/VND</span>
                        <span className="font-semibold tabular-nums text-slate-900 dark:text-white">
                          {productsData?.latest_market.usd_vnd_rate !== null &&
                          productsData?.latest_market.usd_vnd_rate !== undefined
                            ? `${productsData.latest_market.usd_vnd_rate.toLocaleString(numberLocale)} VND`
                            : t.noData}
                        </span>
                        {productsData?.latest_market.fx_observation_date && (
                          <span className="text-xs text-slate-400 dark:text-zinc-500">
                            ({productsData.latest_market.fx_observation_date})
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500 dark:text-zinc-400">
                      <span>
                        {t.modelLabel}:{" "}
                        <strong className="font-medium text-slate-800 dark:text-zinc-200">
                          {modelRole === "primary"
                            ? (health?.primary_model_version ?? "SARIMAX")
                            : (health?.backup_model_version ?? "XGBoost")}
                        </strong>
                      </span>
                      <span>
                        {t.packageLabel}:{" "}
                        <strong className="font-medium text-slate-800 dark:text-zinc-200">
                          {health?.package_id ?? "—"}
                        </strong>
                      </span>
                    </div>
                  </div>

                  {/* Product Selector Strip */}
                  <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
                    {targetProductsMeta.map((p) => {
                      if (!p) return null;
                      const isActive = p.product_id === selectedProduct;
                      return (
                        <button
                          key={p.product_id}
                          type="button"
                          onClick={() => setSelectedProduct(p.product_id)}
                          aria-pressed={isActive}
                          className={`rounded-xl px-4 py-3 text-left transition ${
                            isActive
                              ? "border-2 border-sky-600 bg-sky-50/70 shadow-sm dark:border-sky-400/70 dark:bg-sky-500/10"
                              : "border border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50 dark:border-white/[0.06] dark:bg-[#0e1014] dark:hover:border-white/15 dark:hover:bg-white/[0.04]"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-xs font-semibold text-slate-700 dark:text-zinc-200">
                              {getProductLabel(p.product_id, locale)}
                            </span>
                            {isActive && (
                              <span className="h-2 w-2 shrink-0 rounded-full bg-sky-600 dark:bg-sky-400" />
                            )}
                          </div>
                          <div className="mt-1.5 text-base font-bold tabular-nums text-slate-900 dark:text-white sm:text-lg">
                            {formatVnd(p.latest_price, "")}
                            <span className="ml-1 text-xs font-normal text-slate-500 dark:text-zinc-400">
                              {p.unit_code}
                            </span>
                          </div>
                          <div className="mt-0.5 text-xs text-slate-500 dark:text-zinc-500">
                            {t.effectiveLabel}: {formatShortTime(p.latest_effective_at_local).slice(0, 10)}
                          </div>
                        </button>
                      );
                    })}
                  </div>

                  {/* HERO: Combined Actual vs Forecast Price Chart */}
                  <PriceChart
                    official={historyData?.official_actuals ?? []}
                    forecasts={historyData?.continuous_forecasts ?? []}
                    liveForecast={activeForecast}
                    unitCode={selectedUnit}
                    productLabel={getProductLabel(selectedProduct, locale)}
                    locale={locale}
                    theme={theme}
                  />

                  {/* Forecast & BOG Snapshot + What-If Simulator */}
                  <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-white/[0.07] dark:bg-[#0e1014] dark:shadow-none sm:p-5">
                    {activeForecast ? (
                      <>
                        <div className="grid gap-4 sm:grid-cols-3">
                          <div className="rounded-xl bg-slate-50 p-3.5 dark:bg-white/[0.03]">
                            <div className="text-xs font-medium text-slate-500 dark:text-zinc-400">
                              {t.forecastNoBog}
                            </div>
                            <div className="mt-1 flex items-baseline gap-2">
                              <span className="text-xl font-bold tabular-nums text-sky-700 dark:text-sky-300">
                                {formatVnd(
                                  activeForecast.scenario_no_bog.predicted_price,
                                  activeForecast.unit_code
                                )}
                              </span>
                              {forecastDeltaNoBog !== null && (
                                <span
                                  className={`text-xs font-semibold tabular-nums ${
                                    forecastDeltaNoBog > 0
                                      ? "text-emerald-600 dark:text-emerald-400"
                                      : forecastDeltaNoBog < 0
                                        ? "text-red-600 dark:text-red-400"
                                        : "text-slate-500 dark:text-zinc-400"
                                  }`}
                                >
                                  {forecastDeltaNoBog > 0 ? "+" : ""}
                                  {Math.round(forecastDeltaNoBog).toLocaleString(numberLocale)}
                                </span>
                              )}
                            </div>
                            <div className="mt-1 text-xs text-slate-500 dark:text-zinc-500">
                              {t.targetPeriod}: {formatShortTime(activeForecast.target_effective_at_local)}
                            </div>
                          </div>

                          <div className="rounded-xl bg-slate-50 p-3.5 dark:bg-white/[0.03]">
                            <div className="text-xs font-medium text-slate-500 dark:text-zinc-400">
                              {t.forecastWithBog}
                            </div>
                            <div className="mt-1 text-xl font-bold tabular-nums text-amber-700 dark:text-amber-300">
                              {activeForecast.scenario_with_bog.available &&
                              activeForecast.scenario_with_bog.predicted_price !== null
                                ? formatVnd(
                                    activeForecast.scenario_with_bog.predicted_price,
                                    activeForecast.unit_code
                                  )
                                : t.noData}
                            </div>
                            <div className="mt-1 text-xs text-slate-500 dark:text-zinc-500">
                              {activeForecast.scenario_with_bog.available
                                ? `${t.scenarioDiff}: ${formatDelta(activeForecast.scenario_with_bog.scenario_delta, activeForecast.unit_code)}`
                                : t.bogNotActivated}
                            </div>
                          </div>

                          <div className="rounded-xl bg-slate-50 p-3.5 dark:bg-white/[0.03]">
                            <div className="text-xs font-medium text-slate-500 dark:text-zinc-400">
                              {t.bogProbability}
                            </div>
                            <div className="mt-1 flex items-baseline gap-2">
                              <span className="text-xl font-bold tabular-nums text-slate-900 dark:text-white">
                                {formatPct(activeForecast.bog_probability.p_spend)}
                              </span>
                              <span className="rounded bg-slate-200 px-2 py-0.5 text-xs font-medium text-slate-700 dark:bg-white/[0.08] dark:text-zinc-200">
                                {activeForecast.bog_probability.predicted_label ?? "N/A"}
                              </span>
                            </div>
                            {/* Visual BOG probability bar */}
                            <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-white/10">
                              <div
                                className="h-full rounded-full bg-amber-500 transition-all"
                                style={{
                                  width: `${Math.min(
                                    100,
                                    Math.max(
                                      0,
                                      Math.round((activeForecast.bog_probability.p_spend ?? 0) * 100)
                                    )
                                  )}%`,
                                }}
                              />
                            </div>
                            <div className="mt-1 text-xs text-slate-500 dark:text-zinc-500">
                              {t.decisionThreshold}: {activeForecast.bog_probability.threshold.toFixed(2)}
                            </div>
                          </div>
                        </div>

                        {/* Quick Jump Actions to XAI & History */}
                        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200/80 pt-3 dark:border-white/[0.06]">
                          <p className="text-xs text-slate-500 dark:text-zinc-400">{t.quickGuide}</p>
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={() => setSection("xai")}
                              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-white/15 dark:bg-white/[0.04] dark:text-zinc-200 dark:hover:bg-white/[0.09]"
                            >
                              {t.quickTabs.viewXai}
                            </button>
                            <button
                              type="button"
                              onClick={() => setSection("history")}
                              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-white/15 dark:bg-white/[0.04] dark:text-zinc-200 dark:hover:bg-white/[0.09]"
                            >
                              {t.quickTabs.viewHistory}
                            </button>
                          </div>
                        </div>
                      </>
                    ) : (
                      <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-slate-600 dark:text-zinc-400">
                        <span>
                          {t.runPromptPrefix}{" "}
                          <strong className="font-semibold text-slate-900 dark:text-white">
                            {t.runForecast}
                          </strong>{" "}
                          {t.runPromptSuffix}
                        </span>
                      </div>
                    )}

                    <details className="mt-4 border-t border-slate-200/80 pt-3 dark:border-white/[0.06]">
                      <summary className="cursor-pointer select-none text-xs font-semibold text-sky-700 hover:text-sky-900 dark:text-sky-300 dark:hover:text-sky-200">
                        {t.whatIfSummary}
                      </summary>
                      <div className="mt-3 grid gap-3 sm:grid-cols-4">
                        <div>
                          <label
                            htmlFor="overview-brent-override"
                            className="block text-xs text-slate-600 dark:text-zinc-400"
                          >
                            {t.customBrent}
                          </label>
                          <input
                            id="overview-brent-override"
                            type="number"
                            step="0.1"
                            placeholder={String(
                              productsData?.latest_market.brent_usd_per_barrel ?? ""
                            )}
                            value={brentOverride}
                            onChange={(e) => setBrentOverride(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-sky-600 focus:outline-none dark:border-white/[0.1] dark:bg-[#07080a] dark:text-white dark:focus:border-white"
                          />
                        </div>
                        <div>
                          <label
                            htmlFor="overview-fx-override"
                            className="block text-xs text-slate-600 dark:text-zinc-400"
                          >
                            {t.customFx}
                          </label>
                          <input
                            id="overview-fx-override"
                            type="number"
                            step="1"
                            placeholder={String(productsData?.latest_market.usd_vnd_rate ?? "")}
                            value={fxOverride}
                            onChange={(e) => setFxOverride(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-sky-600 focus:outline-none dark:border-white/[0.1] dark:bg-[#07080a] dark:text-white dark:focus:border-white"
                          />
                        </div>
                        <div className="flex items-end pb-1">
                          <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-700 dark:text-zinc-300">
                            <input
                              type="checkbox"
                              checked={persistToLog}
                              onChange={(e) => setPersistToLog(e.target.checked)}
                              className="h-4 w-4 accent-sky-600 dark:accent-white"
                            />
                            {t.persistLog}
                          </label>
                        </div>
                        <div className="flex items-end gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              setBrentOverride("");
                              setFxOverride("");
                            }}
                            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-600 transition hover:bg-slate-100 dark:border-white/15 dark:text-zinc-300 dark:hover:bg-white/[0.06]"
                          >
                            {t.resetInputs}
                          </button>
                          <button
                            type="button"
                            disabled={forecasting}
                            onClick={() => void runLiveForecast()}
                            className="flex-1 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-sky-700 disabled:opacity-50 dark:bg-white dark:text-zinc-950 dark:hover:bg-zinc-200"
                          >
                            {forecasting ? t.running : t.runForecast}
                          </button>
                        </div>
                      </div>
                    </details>
                  </div>
                </section>
              )}

              <div className="pt-legacy-dark">
              {/* 02 · MARKET ANALYSIS */}
              {section === "market" && (
                <section className="space-y-4">
                  <MarketCharts
                    official={historyData?.official_actuals ?? []}
                    forecasts={historyData?.continuous_forecasts ?? []}
                  />
                  {forecastBatch ? (
                    <div className="overflow-x-auto border border-[#262626] bg-[#101010]">
                      <div className="border-b border-[#262626] px-4 py-2.5 font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
                        4-PRODUCT LIVE FORECAST COMPARISON MATRIX
                      </div>
                      <table className="min-w-full divide-y divide-[#262626] text-left text-xs">
                        <thead className="bg-[#080808] font-mono text-[10px] uppercase text-[#71717A]">
                          <tr>
                            <th className="px-4 py-2.5">Product</th>
                            <th className="px-4 py-2.5 text-right">Prev Official</th>
                            <th className="px-4 py-2.5 text-right">Base No-BOG</th>
                            <th className="px-4 py-2.5 text-right">With-BOG</th>
                            <th className="px-4 py-2.5 text-right">P(SPEND)</th>
                            <th className="px-4 py-2.5">BOG Decision</th>
                            <th className="px-4 py-2.5">Model Mode</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#1a1a1a] font-mono text-[11px] tabular-nums">
                          {forecastBatch.forecasts.map((f) => (
                            <tr key={f.product_id} className="hover:bg-[#151515]">
                              <td className="px-4 py-2.5 font-sans text-xs font-medium text-white">
                                {PRODUCT_LABELS[f.product_id] ?? f.product_id}
                              </td>
                              <td className="px-4 py-2.5 text-right text-[#A1A1AA]">
                                {formatVnd(f.latest_domestic_price, "")}
                              </td>
                              <td className="px-4 py-2.5 text-right font-semibold text-white">
                                {formatVnd(f.scenario_no_bog.predicted_price, "")}
                              </td>
                              <td className="px-4 py-2.5 text-right text-emerald-400">
                                {f.scenario_with_bog.available
                                  ? formatVnd(f.scenario_with_bog.predicted_price, "")
                                  : "Not Activated"}
                              </td>
                              <td className="px-4 py-2.5 text-right text-[#A1A1AA]">
                                {formatPct(f.bog_probability.p_spend)}
                              </td>
                              <td className="px-4 py-2.5">
                                <span className="border border-[#262626] bg-[#080808] px-1.5 py-0.5 text-[10px]">
                                  {f.bog_probability.predicted_label ?? "N/A"}
                                </span>
                              </td>
                              <td className="px-4 py-2.5">
                                {f.used_fallback ? (
                                  <span className="text-amber-400">
                                    fallback ({f.fallback_reason})
                                  </span>
                                ) : (
                                  <span className="text-emerald-400">direct</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <EmptyPanel message="Click RUN FORECAST in the top bar to generate a 4-product comparison matrix." />
                  )}
                </section>
              )}

              {/* 03 · PRICE FORECAST */}
              {section === "forecast" && (
                <section className="pt-legacy-dark space-y-4">
                  {/* Execution Parameters (Optional Brent/FX Overrides + persist_to_log) */}
                  <div className="border border-[#262626] bg-[#101010] p-4">
                    <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
                      FORECAST EXECUTION PARAMETERS (POST /api/v1/forecast)
                    </div>
                    <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                      <div>
                        <label
                          htmlFor="brent-override"
                          className="block font-mono text-[10px] uppercase text-[#A1A1AA]"
                        >
                          Brent Override (USD/bbl, optional)
                        </label>
                        <input
                          id="brent-override"
                          type="number"
                          step="0.1"
                          placeholder={String(
                            productsData?.latest_market.brent_usd_per_barrel ?? ""
                          )}
                          value={brentOverride}
                          onChange={(e) => setBrentOverride(e.target.value)}
                          className="mt-1 w-full border border-[#262626] bg-[#050505] px-2.5 py-1.5 font-mono text-xs text-white focus:border-white focus:outline-none"
                        />
                      </div>
                      <div>
                        <label
                          htmlFor="fx-override"
                          className="block font-mono text-[10px] uppercase text-[#A1A1AA]"
                        >
                          USD/VND Override (optional)
                        </label>
                        <input
                          id="fx-override"
                          type="number"
                          step="1"
                          placeholder={String(productsData?.latest_market.usd_vnd_rate ?? "")}
                          value={fxOverride}
                          onChange={(e) => setFxOverride(e.target.value)}
                          className="mt-1 w-full border border-[#262626] bg-[#050505] px-2.5 py-1.5 font-mono text-xs text-white focus:border-white focus:outline-none"
                        />
                      </div>
                      <div className="flex items-end pb-1.5">
                        <label className="flex cursor-pointer items-center gap-2 font-mono text-xs text-[#D4D4D8]">
                          <input
                            type="checkbox"
                            checked={persistToLog}
                            onChange={(e) => setPersistToLog(e.target.checked)}
                            className="h-3.5 w-3.5 accent-white"
                          />
                          persist_to_log
                        </label>
                      </div>
                      <div className="flex items-end">
                        <button
                          type="button"
                          disabled={forecasting}
                          onClick={() => void runLiveForecast()}
                          className="w-full border border-white bg-white px-3 py-1.5 font-mono text-xs font-semibold uppercase tracking-wider text-black hover:bg-[#d4d4d8] disabled:opacity-50"
                        >
                          {forecasting ? "EXECUTING..." : "EXECUTE FORECAST"}
                        </button>
                      </div>
                    </div>
                  </div>

                  {!activeForecast ? (
                    <EmptyPanel message="Execute a forecast above or select a historical record in Historical Prices." />
                  ) : (
                    <div className="space-y-4">
                      {selectedLoggedRow && (
                        <div className="flex items-center justify-between border border-[#262626] bg-[#151515] px-3.5 py-2 font-mono text-[11px] text-[#A1A1AA]">
                          <span>
                            INSPECTING LOGGED RECORD: {selectedLoggedRow.forecast_id} (
                            {formatShortTime(selectedLoggedRow.forecasted_at_utc)})
                          </span>
                          <button
                            type="button"
                            onClick={() => setSelectedLoggedRow(null)}
                            className="text-white underline"
                          >
                            Return to live batch
                          </button>
                        </div>
                      )}

                      <div className="grid gap-3 md:grid-cols-3">
                        <div className="border border-[#262626] bg-[#101010] p-4">
                          <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
                            SCENARIO 1 · BASE NO-BOG FORECAST
                          </div>
                          <div className="mt-2 font-mono text-2xl font-bold tabular-nums text-white">
                            {formatVnd(
                              activeForecast.scenario_no_bog.predicted_price,
                              activeForecast.unit_code
                            )}
                          </div>
                          <div className="mt-1 font-mono text-[11px] text-[#A1A1AA]">
                            {activeForecast.scenario_no_bog.model_version} (
                            {activeForecast.scenario_no_bog.model_role}) · h={activeForecast.horizon}
                          </div>
                          {activeForecast.used_fallback && (
                            <FallbackBanner reason={activeForecast.fallback_reason} />
                          )}
                        </div>

                        <div className="border border-[#262626] bg-[#101010] p-4">
                          <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
                            SCENARIO 2 · WITH-BOG (CONDITIONAL)
                          </div>
                          <div className="mt-2 font-mono text-2xl font-bold tabular-nums text-white">
                            {activeForecast.scenario_with_bog.available
                              ? formatVnd(
                                  activeForecast.scenario_with_bog.predicted_price,
                                  activeForecast.unit_code
                                )
                              : "Not Activated"}
                          </div>
                          <p className="mt-1.5 text-[11px] text-[#A1A1AA]">
                            {activeForecast.scenario_with_bog.assumption_note}
                          </p>
                        </div>

                        <div className="border border-[#262626] bg-[#101010] p-4">
                          <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
                            BOG PROBABILITY · P(SPEND)
                          </div>
                          <div className="mt-2 font-mono text-2xl font-bold tabular-nums text-white">
                            {formatPct(activeForecast.bog_probability.p_spend)}
                          </div>
                          <div className="mt-1 font-mono text-[11px] text-[#A1A1AA]">
                            DECISION: {activeForecast.bog_probability.predicted_label ?? "N/A"} ·
                            THRESHOLD: {activeForecast.bog_probability.threshold.toFixed(2)}
                          </div>
                          <p className="mt-1.5 text-[11px] text-amber-300/90">
                            {activeForecast.bog_probability.provisional_note}
                          </p>
                        </div>
                      </div>
                    </div>
                  )}
                </section>
              )}

              {/* 04 · HISTORICAL PRICES & FORECAST LOG INSPECTOR */}
              {section === "history" && (
                <section className="space-y-4">
                  <PriceChart
                    official={historyData?.official_actuals ?? []}
                    forecasts={historyData?.continuous_forecasts ?? []}
                    liveForecast={activeForecast}
                    unitCode={selectedUnit}
                    productLabel={getProductLabel(selectedProduct, locale)}
                    locale={locale}
                    theme={theme}
                  />
                  <div className="border border-[#262626] bg-[#101010] p-4">
                    <div className="flex items-center justify-between border-b border-[#262626] pb-2.5">
                      <span className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
                        FORECAST_LOG RECORDS ({historyData?.continuous_forecasts?.length ?? 0}) — CLICK TO INSPECT BOG & XAI
                      </span>
                    </div>
                    {!historyData?.continuous_forecasts?.length ? (
                      <div className="mt-3">
                        <EmptyPanel message="No logged forecast records found for this product. Run a forecast with persist_to_log enabled to log entries." />
                      </div>
                    ) : (
                      <div className="mt-2 overflow-x-auto">
                        <table className="min-w-full divide-y divide-[#262626] text-left text-xs">
                          <thead className="font-mono text-[10px] uppercase text-[#71717A]">
                            <tr>
                              <th className="py-2 pr-3">Forecast ID</th>
                              <th className="py-2 pr-3">Created (UTC)</th>
                              <th className="py-2 pr-3">Target</th>
                              <th className="py-2 pr-3 text-right">No-BOG</th>
                              <th className="py-2 pr-3 text-right">With-BOG</th>
                              <th className="py-2 pr-3 text-right">Actual</th>
                              <th className="py-2 pr-3">Status</th>
                              <th className="py-2 text-right">Inspect</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#1a1a1a] font-mono text-[11px] tabular-nums">
                            {historyData.continuous_forecasts.slice(0, 30).map((row) => (
                              <tr key={row.forecast_id} className="hover:bg-[#151515]">
                                <td className="py-2 pr-3 text-white">{row.forecast_id}</td>
                                <td className="py-2 pr-3 text-[#A1A1AA]">
                                  {formatShortTime(row.forecasted_at_utc)}
                                </td>
                                <td className="py-2 pr-3 text-[#A1A1AA]">
                                  {formatShortTime(row.target_effective_at_local)}
                                </td>
                                <td className="py-2 pr-3 text-right text-white">
                                  {formatVnd(row.scenario_no_bog, "")}
                                </td>
                                <td className="py-2 pr-3 text-right text-[#A1A1AA]">
                                  {row.scenario_with_bog !== null
                                    ? formatVnd(row.scenario_with_bog, "")
                                    : "—"}
                                </td>
                                <td className="py-2 pr-3 text-right text-[#A1A1AA]">
                                  {row.actual_price !== null ? formatVnd(row.actual_price, "") : "—"}
                                </td>
                                <td className="py-2 pr-3 text-[#A1A1AA]">{row.status}</td>
                                <td className="py-2 text-right">
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setSelectedLoggedRow(row);
                                      setSection("forecast");
                                    }}
                                    className="border border-[#262626] bg-[#080808] px-2 py-0.5 text-[10px] text-white hover:border-white"
                                  >
                                    LOAD
                                  </button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </section>
              )}

              {/* 05 · BOG ANALYSIS */}
              {section === "bog" && (
                <section className="space-y-4">
                  <div className="border border-amber-800/70 bg-[#151108] px-4 py-3 text-xs text-amber-200">
                    <span className="font-mono font-semibold uppercase tracking-wider text-amber-400">
                      BOG GOVERNANCE NOTICE:
                    </span>{" "}
                    With-BOG scenarios are activated strictly when the BOG probability model
                    predicts <code>SPEND</code> (<code>P(SPEND) &gt;= threshold</code>) and
                    sufficient historical positive SPEND samples exist. Hypothetical adjustments are
                    not official government prices and are not causally verified.
                  </div>

                  {!activeForecast ? (
                    <EmptyPanel message="Run a forecast or load a logged forecast to inspect BOG probability and conditional scenarios." />
                  ) : (
                    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                      <MetricCard
                        label="P(SPEND)"
                        value={formatPct(activeForecast.bog_probability.p_spend)}
                        sublabel={`Threshold: ${activeForecast.bog_probability.threshold.toFixed(2)}`}
                      />
                      <MetricCard
                        label="BOG Decision"
                        value={activeForecast.bog_probability.predicted_label ?? "N/A"}
                        sublabel={`Calibration Verified: ${String(activeForecast.bog_probability.calibration_verified)}`}
                      />
                      <MetricCard
                        label="Base No-BOG Forecast"
                        value={formatVnd(
                          activeForecast.scenario_no_bog.predicted_price,
                          activeForecast.unit_code
                        )}
                      />
                      <MetricCard
                        label="With-BOG Hypothetical"
                        value={
                          activeForecast.scenario_with_bog.available
                            ? formatVnd(
                                activeForecast.scenario_with_bog.predicted_price,
                                activeForecast.unit_code
                              )
                            : "Not Activated"
                        }
                        delta={
                          activeForecast.scenario_with_bog.available
                            ? formatDelta(
                                activeForecast.scenario_with_bog.scenario_delta,
                                activeForecast.unit_code
                              )
                            : undefined
                        }
                        deltaTone="positive"
                      />
                    </div>
                  )}
                </section>
              )}

              {/* 06 · XAI EXPLAINABILITY */}
              {section === "xai" && (
                <XaiPanel
                  explanation={activeForecast?.explanation}
                  unitCode={activeForecast?.unit_code ?? selectedUnit}
                />
              )}

              {/* 07 · RECONCILIATION */}
              {section === "reconciliation" && (
                <section className="space-y-4">
                  <div className="flex items-center justify-between border border-[#262626] bg-[#101010] px-4 py-3">
                    <div>
                      <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
                        ACTUAL-VS-FORECAST RECONCILIATION ({reconcileHistory?.count ?? 0} RUNS)
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={reconciling}
                      onClick={() => void triggerReconciliation()}
                      className="border border-white bg-white px-3 py-1 font-mono text-[11px] font-semibold uppercase text-black hover:bg-[#d4d4d8] disabled:opacity-50"
                    >
                      {reconciling ? "RECONCILING..." : "RUN RECONCILIATION"}
                    </button>
                  </div>

                  {!reconcileHistory?.runs?.length ? (
                    <EmptyPanel message="No reconciliation runs recorded yet." />
                  ) : (
                    <div className="overflow-x-auto border border-[#262626] bg-[#101010]">
                      <table className="min-w-full divide-y divide-[#262626] text-left text-xs">
                        <thead className="bg-[#080808] font-mono text-[10px] uppercase text-[#71717A]">
                          <tr>
                            <th className="px-4 py-2.5">Run ID</th>
                            <th className="px-4 py-2.5">Reconciled (UTC)</th>
                            <th className="px-4 py-2.5 text-right">Matched</th>
                            <th className="px-4 py-2.5 text-right">MAE</th>
                            <th className="px-4 py-2.5 text-right">RMSE</th>
                            <th className="px-4 py-2.5">Retrain Flag</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#1a1a1a] font-mono text-[11px] tabular-nums">
                          {reconcileHistory.runs.map((run) => (
                            <tr key={run.reconciliation_id} className="hover:bg-[#151515]">
                              <td className="px-4 py-2 text-white">{run.reconciliation_id}</td>
                              <td className="px-4 py-2 text-[#A1A1AA]">
                                {formatShortTime(run.reconciled_at_utc)}
                              </td>
                              <td className="px-4 py-2 text-right text-white">
                                {run.matched_count}/{run.total_reconciled_count}
                              </td>
                              <td className="px-4 py-2 text-right text-white">{run.mae ?? "—"}</td>
                              <td className="px-4 py-2 text-right text-white">{run.rmse ?? "—"}</td>
                              <td className="px-4 py-2">
                                {run.retrain_recommended ? (
                                  <span className="text-amber-400">RECOMMENDED</span>
                                ) : (
                                  <span className="text-emerald-400">NO</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              )}

              {/* 08 · MODEL PERFORMANCE */}
              {section === "performance" && <ModelPerformanceView metrics={metricsData} />}

              {/* 09 · MLOPS MONITORING */}
              {section === "monitoring" && (
                <MLOpsMonitoringView statusData={statusData} metrics={metricsData} />
              )}

              {/* 10 · DATA QUALITY */}
              {section === "data-quality" && (
                <section className="grid gap-3 md:grid-cols-3">
                  {Object.entries(freshnessSources).map(([srcName, info]) => (
                    <MetricCard
                      key={srcName}
                      label={srcName.toUpperCase()}
                      value={`${info.age_days ?? "—"} days`}
                      sublabel={`Latest: ${info.latest_date ?? "—"} (Max: ${info.max_age_days ?? "—"}d)`}
                      badge={info.stale ? "STALE" : "FRESH"}
                      delta={info.stale ? "Threshold exceeded" : "Within threshold"}
                      deltaTone={info.stale ? "negative" : "positive"}
                    />
                  ))}
                </section>
              )}

              {/* 11 · SYSTEM HEALTH */}
              {section === "health" && (
                <SystemHealthView
                  health={health}
                  readyInfo={readyInfo}
                  statusData={statusData}
                />
              )}
              </div>
            </>
          )}
        </main>
      </div>
    </div>
  );
}
