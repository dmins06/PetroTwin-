"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { petroTwinApi, PetroTwinApiError } from "@/lib/api";
import {
  formatDelta,
  formatPct,
  formatShortTime,
  formatVnd,
  PRODUCT_LABELS,
  Q_LABELS,
  TARGET_PRODUCTS,
} from "@/lib/format";
import type {
  ForecastHistoryResponse,
  ForecastResponse,
  HealthResponse,
  MonitoringMetricsResponse,
  ProductForecastItem,
  ProductsOverviewResponse,
  ReadyResponse,
  ReconciliationHistoryResponse,
  StatusResponse,
} from "@/lib/types";
import { PriceChart } from "./PriceChart";
import {
  EmptyPanel,
  ErrorPanel,
  FallbackBanner,
  LoadingPanel,
  StaleDataBanner,
} from "./StatePanels";

type SectionId =
  | "overview"
  | "forecast"
  | "comparison"
  | "history"
  | "performance"
  | "bog"
  | "xai"
  | "data-quality"
  | "monitoring"
  | "reconciliation"
  | "health";

const NAV_ITEMS: Array<{ id: SectionId; label: string; group: string }> = [
  { id: "overview", label: "Tổng quan", group: "Phân tích" },
  { id: "forecast", label: "Dự báo giá", group: "Phân tích" },
  { id: "comparison", label: "So sánh 4 mặt hàng", group: "Phân tích" },
  { id: "history", label: "Lịch sử giá", group: "Phân tích" },
  { id: "bog", label: "Quỹ bình ổn (BOG)", group: "Mô hình & XAI" },
  { id: "xai", label: "Giải thích XAI (Q1–Q6)", group: "Mô hình & XAI" },
  { id: "performance", label: "Hiệu năng mô hình", group: "Mô hình & XAI" },
  { id: "data-quality", label: "Chất lượng dữ liệu", group: "Vận hành MLOps" },
  { id: "monitoring", label: "Giám sát MLOps", group: "Vận hành MLOps" },
  { id: "reconciliation", label: "Đối soát thực tế", group: "Vận hành MLOps" },
  { id: "health", label: "Sức khỏe hệ thống", group: "Vận hành MLOps" },
];

export function PetroTwinWorkspace() {
  const [section, setSection] = useState<SectionId>("overview");
  const [selectedProduct, setSelectedProduct] = useState<string>(TARGET_PRODUCTS[1]);
  const [modelRole, setModelRole] = useState<"primary" | "backup">("primary");
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const [loading, setLoading] = useState(true);
  const [forecasting, setForecasting] = useState(false);
  const [reconciling, setReconciling] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [readyInfo, setReadyInfo] = useState<{ ok: boolean; status: number; body: ReadyResponse } | null>(null);
  const [statusData, setStatusData] = useState<StatusResponse | null>(null);
  const [productsData, setProductsData] = useState<ProductsOverviewResponse | null>(null);
  const [forecastBatch, setForecastBatch] = useState<ForecastResponse | null>(null);
  const [historyData, setHistoryData] = useState<ForecastHistoryResponse | null>(null);
  const [metricsData, setMetricsData] = useState<MonitoringMetricsResponse | null>(null);
  const [reconcileHistory, setReconcileHistory] = useState<ReconciliationHistoryResponse | null>(null);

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
    } catch (err) {
      setErrorMsg(
        err instanceof PetroTwinApiError
          ? `${err.code} (${err.statusCode}): ${err.message}`
          : "Không thể tải dữ liệu từ backend API."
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

  const runLiveForecast = useCallback(
    async (role: "primary" | "backup" = modelRole) => {
      setForecasting(true);
      setErrorMsg(null);
      try {
        const res = await petroTwinApi.createForecast({
          product_ids: [...TARGET_PRODUCTS],
          model_role: role,
          persist_to_log: false,
          trigger_source: "vercel_frontend_interactive",
        });
        setForecastBatch(res);
      } catch (err) {
        setErrorMsg(
          err instanceof PetroTwinApiError
            ? `Lỗi dự báo (${err.statusCode}): ${err.message}`
            : "Không thể tạo dự báo từ backend API."
        );
      } finally {
        setForecasting(false);
      }
    },
    [modelRole]
  );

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
    } catch (err) {
      setErrorMsg(
        err instanceof PetroTwinApiError
          ? `Lỗi đối soát (${err.statusCode}): ${err.message}`
          : "Không thể chạy đối soát giá thực tế."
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
      void loadProductHistory(selectedProduct);
    }
  }, [selectedProduct, loading, errorMsg, loadProductHistory]);

  const activeForecast: ProductForecastItem | null = useMemo(() => {
    if (!forecastBatch) return null;
    return (
      forecastBatch.forecasts.find((f) => f.product_id === selectedProduct) ??
      forecastBatch.forecasts[0] ??
      null
    );
  }, [forecastBatch, selectedProduct]);

  const targetProductsMeta = useMemo(() => {
    if (!productsData) return [];
    const byId = new Map(productsData.products.map((p) => [p.product_id, p]));
    return TARGET_PRODUCTS.map((pid) => byId.get(pid)).filter(Boolean);
  }, [productsData]);

  const freshnessSources = metricsData?.freshness?.sources ?? statusData?.freshness?.sources ?? {};

  return (
    <div className="min-h-screen bg-slate-50 lg:flex">
      {/* Desktop Sidebar */}
      <aside className="hidden w-64 shrink-0 border-r border-slate-200 bg-slate-950 text-slate-100 lg:flex lg:flex-col">
        <div className="border-b border-slate-800 px-5 py-5">
          <div className="text-xs font-semibold uppercase tracking-widest text-sky-400">
            PetroTwin
          </div>
          <h1 className="mt-1 text-base font-semibold text-white">
            Dự báo Giá Xăng Dầu VN
          </h1>
          <p className="mt-1 text-xs text-slate-400">
            SARIMAX (Primary) · XGBoost (Backup)
          </p>
        </div>

        <nav aria-label="Điều hướng chính" className="flex-1 space-y-5 overflow-y-auto px-3 py-4">
          {["Phân tích", "Mô hình & XAI", "Vận hành MLOps"].map((group) => (
            <div key={group}>
              <div className="px-2.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                {group}
              </div>
              <ul className="mt-1.5 space-y-1">
                {NAV_ITEMS.filter((i) => i.group === group).map((item) => {
                  const active = section === item.id;
                  return (
                    <li key={item.id}>
                      <button
                        type="button"
                        onClick={() => setSection(item.id)}
                        className={`w-full rounded-lg px-3 py-2 text-left text-sm transition ${
                          active
                            ? "bg-sky-600 font-medium text-white"
                            : "text-slate-300 hover:bg-slate-800 hover:text-white"
                        }`}
                      >
                        {item.label}
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>

        <div className="border-t border-slate-800 px-4 py-3 text-xs text-slate-400">
          <div>
            Readiness:{" "}
            <span className={readyInfo?.ok ? "font-semibold text-emerald-400" : "font-semibold text-rose-400"}>
              {readyInfo ? (readyInfo.ok ? "READY (200)" : `NOT READY (${readyInfo.status})`) : "..."}
            </span>
          </div>
          <div className="mt-1 truncate font-mono text-[11px] text-slate-500">
            {health?.package_id ?? "petrotwin-m4-v1"}
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1">
        {/* Mobile Header & Top Control Bar */}
        <header className="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur">
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 lg:px-8">
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => setMobileMenuOpen((v) => !v)}
                className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs font-medium text-slate-700 lg:hidden"
              >
                {mobileMenuOpen ? "Đóng menu" : "Menu (11)"}
              </button>
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  {NAV_ITEMS.find((i) => i.id === section)?.label}
                </h2>
                <p className="text-xs text-slate-500">
                  Múi giờ: Asia/Ho_Chi_Minh · Tiền tệ: VND · Không tự động retrain
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <label className="sr-only" htmlFor="product-select">
                Chọn mặt hàng
              </label>
              <select
                id="product-select"
                value={selectedProduct}
                onChange={(e) => setSelectedProduct(e.target.value)}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800"
              >
                {TARGET_PRODUCTS.map((pid) => (
                  <option key={pid} value={pid}>
                    {PRODUCT_LABELS[pid] ?? pid}
                  </option>
                ))}
              </select>

              <select
                aria-label="Vai trò mô hình"
                value={modelRole}
                onChange={(e) => setModelRole(e.target.value as "primary" | "backup")}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800"
              >
                <option value="primary">Primary · SARIMAX</option>
                <option value="backup">Backup · XGBoost</option>
              </select>

              <button
                type="button"
                disabled={forecasting || loading}
                onClick={() => void runLiveForecast(modelRole)}
                className="rounded-lg bg-sky-600 px-3.5 py-1.5 text-xs font-semibold text-white shadow-sm hover:bg-sky-700 disabled:opacity-50"
              >
                {forecasting ? "Đang dự báo..." : "Chạy dự báo 4 mặt hàng"}
              </button>
            </div>
          </div>

          {mobileMenuOpen && (
            <div className="grid grid-cols-2 gap-1.5 border-t border-slate-200 bg-slate-50 p-3 sm:grid-cols-3 lg:hidden">
              {NAV_ITEMS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    setSection(item.id);
                    setMobileMenuOpen(false);
                  }}
                  className={`rounded-lg px-2.5 py-2 text-left text-xs font-medium ${
                    section === item.id
                      ? "bg-sky-600 text-white"
                      : "bg-white text-slate-700 ring-1 ring-slate-200"
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>
          )}
        </header>

        <main className="mx-auto max-w-6xl space-y-6 p-4 lg:p-8">
          <StaleDataBanner sources={freshnessSources} />

          {errorMsg && <ErrorPanel message={errorMsg} onRetry={() => void loadCoreData()} />}

          {loading ? (
            <LoadingPanel />
          ) : (
            <>
              {/* 1. OVERVIEW */}
              {section === "overview" && (
                <section className="space-y-6">
                  <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                    {targetProductsMeta.map((p) =>
                      p ? (
                        <div
                          key={p.product_id}
                          className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
                        >
                          <div className="text-xs font-medium text-slate-500">
                            {PRODUCT_LABELS[p.product_id] ?? p.product_id}
                          </div>
                          <div className="mt-1 font-mono text-xl font-bold tabular-nums text-slate-900">
                            {formatVnd(p.latest_price, p.unit_code)}
                          </div>
                          <div className="mt-1 text-[11px] text-slate-500">
                            Kỳ gần nhất: {formatShortTime(p.latest_effective_at_local)}
                          </div>
                        </div>
                      ) : null
                    )}
                  </div>

                  <div className="grid gap-4 md:grid-cols-2">
                    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                      <h3 className="text-sm font-semibold text-slate-900">
                        Dữ liệu thị trường quốc tế mới nhất
                      </h3>
                      <dl className="mt-3 grid grid-cols-2 gap-4 text-sm">
                        <div>
                          <dt className="text-xs text-slate-500">Brent Crude (EIA/FRED)</dt>
                          <dd className="mt-0.5 font-mono text-lg font-semibold tabular-nums">
                            {productsData?.latest_market.brent_usd_per_barrel ?? "—"} USD/bbl
                          </dd>
                          <dd className="text-xs text-slate-500">
                            Ngày: {productsData?.latest_market.brent_observation_date ?? "—"}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-xs text-slate-500">USD/VND (SBV · Algolab)</dt>
                          <dd className="mt-0.5 font-mono text-lg font-semibold tabular-nums">
                            {productsData?.latest_market.usd_vnd_rate?.toLocaleString("vi-VN") ?? "—"} VND
                          </dd>
                          <dd className="text-xs text-slate-500">
                            Ngày: {productsData?.latest_market.fx_observation_date ?? "—"}
                          </dd>
                        </div>
                      </dl>
                    </div>

                    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                      <h3 className="text-sm font-semibold text-slate-900">
                        Trạng thái gói mô hình & Quản trị
                      </h3>
                      <ul className="mt-3 space-y-1.5 text-xs text-slate-700">
                        <li>
                          Gói mô hình:{" "}
                          <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono">
                            {health?.package_id ?? "—"} ({health?.package_version ?? "—"})
                          </code>
                        </li>
                        <li>Primary: {health?.primary_model_version ?? "—"}</li>
                        <li>Backup: {health?.backup_model_version ?? "—"}</li>
                        <li>Dataset Run ID: {health?.dataset_run_id ?? "—"}</li>
                        <li>Auto Retrain Policy: Disabled (`auto_retrain_on_new_data: false`)</li>
                      </ul>
                    </div>
                  </div>
                </section>
              )}

              {/* 2. FORECAST */}
              {section === "forecast" && (
                <section className="space-y-4">
                  {!activeForecast ? (
                    <EmptyPanel message="Nhấn 'Chạy dự báo 4 mặt hàng' ở thanh công cụ phía trên để thực thi inference trực tiếp từ gói mô hình T35." />
                  ) : (
                    <div className="space-y-4">
                      <div className="grid gap-4 md:grid-cols-3">
                        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                          <div className="text-xs font-medium text-slate-500">
                            Kịch bản 1 · Không sử dụng Quỹ BOG
                          </div>
                          <div className="mt-2 font-mono text-2xl font-bold tabular-nums text-slate-900">
                            {formatVnd(
                              activeForecast.scenario_no_bog.predicted_price,
                              activeForecast.unit_code
                            )}
                          </div>
                          <div className="mt-1 text-xs text-slate-500">
                            Mô hình: {activeForecast.scenario_no_bog.model_version} (
                            {activeForecast.scenario_no_bog.model_role}) · h={activeForecast.horizon}
                          </div>
                          {activeForecast.used_fallback && (
                            <FallbackBanner reason={activeForecast.fallback_reason} />
                          )}
                        </div>

                        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                          <div className="text-xs font-medium text-slate-500">
                            Kịch bản 2 · Có sử dụng Quỹ BOG (Giả định minh họa)
                          </div>
                          <div className="mt-2 font-mono text-2xl font-bold tabular-nums text-slate-900">
                            {activeForecast.scenario_with_bog.available
                              ? formatVnd(
                                  activeForecast.scenario_with_bog.predicted_price,
                                  activeForecast.unit_code
                                )
                              : "Chưa khả dụng"}
                          </div>
                          <div className="mt-1 text-xs text-slate-600">
                            {activeForecast.scenario_with_bog.assumption_note}
                          </div>
                        </div>

                        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                          <div className="text-xs font-medium text-slate-500">
                            Xác suất chi Quỹ BOG — P(SPEND)
                          </div>
                          <div className="mt-2 font-mono text-2xl font-bold tabular-nums text-slate-900">
                            {formatPct(activeForecast.bog_probability.p_spend)}
                          </div>
                          <div className="mt-1 text-xs text-slate-600">
                            Nhãn: {activeForecast.bog_probability.predicted_label ?? "—"} ·
                            Calibration Verified:{" "}
                            {String(activeForecast.bog_probability.calibration_verified)}
                          </div>
                          <div className="mt-2 text-[11px] text-amber-800">
                            {activeForecast.bog_probability.provisional_note}
                          </div>
                        </div>
                      </div>
                    </div>
                  )}
                </section>
              )}

              {/* 3. PRODUCT COMPARISON */}
              {section === "comparison" && (
                <section>
                  {!forecastBatch ? (
                    <EmptyPanel message="Chưa có dữ liệu so sánh. Nhấn 'Chạy dự báo 4 mặt hàng' để so sánh đồng thời E10, E5, DO 0,001S và DO 0,05S." />
                  ) : (
                    <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
                      <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                        <thead className="bg-slate-50 text-slate-600">
                          <tr>
                            <th className="px-4 py-3 font-semibold">Mặt hàng</th>
                            <th className="px-4 py-3 font-semibold">Giá kỳ trước</th>
                            <th className="px-4 py-3 font-semibold">KB1 · No-BOG</th>
                            <th className="px-4 py-3 font-semibold">KB2 · With-BOG (Giả định)</th>
                            <th className="px-4 py-3 font-semibold">P(SPEND)</th>
                            <th className="px-4 py-3 font-semibold">Fallback</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                          {forecastBatch.forecasts.map((f) => (
                            <tr key={f.product_id} className="hover:bg-slate-50">
                              <td className="px-4 py-3 font-medium text-slate-900">
                                {PRODUCT_LABELS[f.product_id] ?? f.product_id}
                              </td>
                              <td className="px-4 py-3 font-mono tabular-nums">
                                {formatVnd(f.latest_domestic_price, f.unit_code)}
                              </td>
                              <td className="px-4 py-3 font-mono font-semibold tabular-nums">
                                {formatVnd(f.scenario_no_bog.predicted_price, f.unit_code)}
                              </td>
                              <td className="px-4 py-3 font-mono tabular-nums">
                                {f.scenario_with_bog.available
                                  ? `${formatVnd(f.scenario_with_bog.predicted_price, f.unit_code)} (${formatDelta(f.scenario_with_bog.scenario_delta, "")})`
                                  : "Chưa khả dụng"}
                              </td>
                              <td className="px-4 py-3 font-mono tabular-nums">
                                {formatPct(f.bog_probability.p_spend)}
                              </td>
                              <td className="px-4 py-3">
                                {f.used_fallback ? (
                                  <span className="rounded bg-amber-100 px-2 py-0.5 font-mono text-amber-900">
                                    fallback: {f.fallback_reason}
                                  </span>
                                ) : (
                                  <span className="rounded bg-emerald-100 px-2 py-0.5 text-emerald-900">
                                    direct
                                  </span>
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

              {/* 4. HISTORICAL PRICES */}
              {section === "history" && (
                <section className="space-y-4">
                  <PriceChart
                    official={historyData?.official_actuals ?? []}
                    forecasts={historyData?.continuous_forecasts ?? []}
                    unitCode={
                      productsData?.products.find((p) => p.product_id === selectedProduct)
                        ?.unit_code ?? "VND/liter"
                    }
                  />
                  <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-semibold text-slate-900">
                      Nhật ký dự báo đã ghi nhận ({historyData?.continuous_forecasts?.length ?? 0})
                    </h3>
                    {!historyData?.continuous_forecasts?.length ? (
                      <p className="mt-2 text-xs text-slate-500">
                        Chưa có bản ghi dự báo nào cho mặt hàng này trong forecast_log.
                      </p>
                    ) : (
                      <div className="mt-3 overflow-x-auto">
                        <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                          <thead className="bg-slate-50 text-slate-600">
                            <tr>
                              <th className="px-3 py-2">Thời điểm tạo (UTC)</th>
                              <th className="px-3 py-2">Kỳ mục tiêu</th>
                              <th className="px-3 py-2">No-BOG</th>
                              <th className="px-3 py-2">Thực tế</th>
                              <th className="px-3 py-2">Trạng thái</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100">
                            {historyData.continuous_forecasts.slice(0, 20).map((row) => (
                              <tr key={row.forecast_id}>
                                <td className="px-3 py-2 font-mono">{formatShortTime(row.forecasted_at_utc)}</td>
                                <td className="px-3 py-2 font-mono">{formatShortTime(row.target_effective_at_local)}</td>
                                <td className="px-3 py-2 font-mono tabular-nums">{formatVnd(row.scenario_no_bog, row.unit_code)}</td>
                                <td className="px-3 py-2 font-mono tabular-nums">{formatVnd(row.actual_price, row.unit_code)}</td>
                                <td className="px-3 py-2">{row.status}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </section>
              )}

              {/* 5. BOG */}
              {section === "bog" && (
                <section className="space-y-4">
                  <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-950">
                    <strong>Minh bạch Quỹ BOG:</strong> Kịch bản 2 sử dụng trung vị mức chi Quỹ BOG lịch sử (giả định minh họa, không phải dữ liệu quan sát chính thức). Mô hình xác suất P(SPEND) hiện ở trạng thái provisional (`calibration_verified = false`).
                  </div>
                  {!activeForecast ? (
                    <EmptyPanel message="Chạy dự báo 4 mặt hàng để xem phân tích Quỹ BOG chi tiết." />
                  ) : (
                    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                      <h3 className="text-sm font-semibold text-slate-900">
                        Phân tích Quỹ BOG — {PRODUCT_LABELS[activeForecast.product_id] ?? activeForecast.product_id}
                      </h3>
                      <dl className="mt-4 grid gap-4 sm:grid-cols-3 text-sm">
                        <div>
                          <dt className="text-xs text-slate-500">P(SPEND)</dt>
                          <dd className="font-mono text-lg font-semibold">
                            {formatPct(activeForecast.bog_probability.p_spend)}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-xs text-slate-500">Mức chi BOG giả định</dt>
                          <dd className="font-mono text-lg font-semibold">
                            {activeForecast.scenario_with_bog.available
                              ? formatVnd(activeForecast.scenario_with_bog.assumed_bog_amount, activeForecast.unit_code)
                              : "Chưa khả dụng"}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-xs text-slate-500">Chênh lệch KB2 - KB1</dt>
                          <dd className="font-mono text-lg font-semibold">
                            {formatDelta(activeForecast.scenario_with_bog.scenario_delta, activeForecast.unit_code)}
                          </dd>
                        </div>
                      </dl>
                    </div>
                  )}
                </section>
              )}

              {/* 6. XAI Q1-Q6 */}
              {section === "xai" && (
                <section className="space-y-4">
                  {!activeForecast ? (
                    <EmptyPanel message="Chạy dự báo 4 mặt hàng để xem giải thích tự động Q1–Q6 và TreeSHAP." />
                  ) : (
                    <>
                      {activeForecast.explanation.status === "unavailable" && (
                        <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950">
                          <strong>TreeSHAP hiện không khả dụng:</strong>{" "}
                          {activeForecast.explanation.unavailable_reason} Hệ thống không tự tạo giá trị SHAP giả lập.
                        </div>
                      )}
                      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <h3 className="text-sm font-semibold text-slate-900">
                            Giải thích tự động Q1–Q6 (Phi nhân quả — Feature Attribution)
                          </h3>
                          <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-700">
                            {activeForecast.explanation.specification_status.t33_completion_status}
                          </span>
                        </div>
                        <div className="mt-4 space-y-3">
                          {Object.entries(Q_LABELS).map(([qKey, qTitle]) => (
                            <details
                              key={qKey}
                              open={qKey === "q6_reliability_and_limitations"}
                              className="rounded-lg border border-slate-200 bg-slate-50 p-3"
                            >
                              <summary className="cursor-pointer text-xs font-semibold text-slate-900">
                                {qTitle}
                              </summary>
                              <p className="mt-2 text-xs leading-relaxed text-slate-700">
                                {activeForecast.explanation.answers[qKey] ?? "Không có nội dung."}
                              </p>
                            </details>
                          ))}
                        </div>
                      </div>
                    </>
                  )}
                </section>
              )}

              {/* 7. MODEL PERFORMANCE */}
              {section === "performance" && (
                <section className="space-y-4">
                  <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                    <h3 className="text-sm font-semibold text-slate-900">
                      Kiểm toán độc lập T42 & Chỉ số giám sát trực tiếp
                    </h3>
                    <pre className="mt-3 max-h-96 overflow-auto rounded-lg bg-slate-950 p-4 font-mono text-xs text-slate-100">
                      {JSON.stringify(
                        {
                          overall_live: metricsData?.live_monitoring?.overall ?? {},
                          by_model_version: metricsData?.live_monitoring?.by_model_version ?? {},
                          t42_audit: metricsData?.independent_audit_t42?.summary ?? null,
                        },
                        null,
                        2
                      )}
                    </pre>
                  </div>
                </section>
              )}

              {/* 8. DATA QUALITY */}
              {section === "data-quality" && (
                <section className="grid gap-4 md:grid-cols-3">
                  {Object.entries(freshnessSources).map(([srcName, info]) => (
                    <div
                      key={srcName}
                      className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold uppercase text-slate-600">
                          {srcName}
                        </span>
                        <span
                          className={`rounded px-2 py-0.5 text-[11px] font-semibold ${
                            info.stale
                              ? "bg-amber-100 text-amber-900"
                              : "bg-emerald-100 text-emerald-900"
                          }`}
                        >
                          {info.stale ? "STALE" : "FRESH"}
                        </span>
                      </div>
                      <div className="mt-2 font-mono text-lg font-bold tabular-nums">
                        {info.age_days ?? "—"} ngày
                      </div>
                      <div className="mt-1 text-xs text-slate-500">
                        Quan sát mới nhất: {info.latest_date ?? "—"} (Ngưỡng: {info.max_age_days ?? "—"} ngày)
                      </div>
                    </div>
                  ))}
                </section>
              )}

              {/* 9. MONITORING */}
              {section === "monitoring" && (
                <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                  <h3 className="text-sm font-semibold text-slate-900">
                    Cổng Retrain & Cảnh báo MLOps (T40/T41)
                  </h3>
                  <pre className="mt-3 max-h-96 overflow-auto rounded-lg bg-slate-950 p-4 font-mono text-xs text-slate-100">
                    {JSON.stringify(
                      {
                        forecast_log_summary: statusData?.forecast_log_summary ?? {},
                        retrain_policy: statusData?.retrain_policy ?? {},
                        alerts: statusData?.alerts ?? [],
                      },
                      null,
                      2
                    )}
                  </pre>
                </section>
              )}

              {/* 10. RECONCILIATION */}
              {section === "reconciliation" && (
                <section className="space-y-4">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-slate-900">
                      Lịch sử đối soát dự báo vs giá chính thức ({reconcileHistory?.count ?? 0})
                    </h3>
                    <button
                      type="button"
                      disabled={reconciling}
                      onClick={() => void triggerReconciliation()}
                      className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                    >
                      {reconciling ? "Đang đối soát..." : "Chạy đối soát ngay"}
                    </button>
                  </div>
                  {!reconcileHistory?.runs?.length ? (
                    <EmptyPanel message="Chưa có phiên đối soát nào được ghi nhận." />
                  ) : (
                    <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
                      <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                        <thead className="bg-slate-50 text-slate-600">
                          <tr>
                            <th className="px-4 py-2">Run ID</th>
                            <th className="px-4 py-2">Thời điểm (UTC)</th>
                            <th className="px-4 py-2">Matched</th>
                            <th className="px-4 py-2">MAE</th>
                            <th className="px-4 py-2">RMSE</th>
                            <th className="px-4 py-2">Retrain Rec</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                          {reconcileHistory.runs.map((run) => (
                            <tr key={run.reconciliation_id}>
                              <td className="px-4 py-2 font-mono">{run.reconciliation_id}</td>
                              <td className="px-4 py-2 font-mono">{formatShortTime(run.reconciled_at_utc)}</td>
                              <td className="px-4 py-2 font-mono">{run.matched_count}/{run.total_reconciled_count}</td>
                              <td className="px-4 py-2 font-mono">{run.mae ?? "—"}</td>
                              <td className="px-4 py-2 font-mono">{run.rmse ?? "—"}</td>
                              <td className="px-4 py-2">{run.retrain_recommended ? "YES" : "NO"}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              )}

              {/* 11. SYSTEM HEALTH */}
              {section === "health" && (
                <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                  <h3 className="text-sm font-semibold text-slate-900">
                    System Health (`/health`) & Readiness (`/ready`)
                  </h3>
                  <pre className="mt-3 max-h-96 overflow-auto rounded-lg bg-slate-950 p-4 font-mono text-xs text-slate-100">
                    {JSON.stringify({ health, ready: readyInfo }, null, 2)}
                  </pre>
                </section>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
