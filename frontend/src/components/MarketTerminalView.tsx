"use client";

import React, { useEffect, useMemo, useState } from "react";
import { validateGasolineForecastOrdering } from "@/lib/chartViewport";
import { formatDelta, formatPct, formatShortTime, formatVnd } from "@/lib/format";
import { getProductLabel, type Locale, type ThemeMode } from "@/lib/i18n";
import {
  buildMarketForecastTableRows,
  computeMarketMetricSnapshot,
} from "@/lib/marketTerminal";
import type {
  ForecastResponse,
  LoggedForecastRow,
  OfficialPricePoint,
  ProductForecastItem,
  ProductsOverviewResponse,
} from "@/lib/types";
import { ForecastExplanationPanel } from "./ForecastExplanationPanel";
import { MarketCharts } from "./MarketCharts";
import { PriceChart } from "./PriceChart";

interface MarketTerminalViewProps {
  selectedProduct: string;
  onSelectProduct: (productId: string) => void;
  productsData: ProductsOverviewResponse | null;
  official: OfficialPricePoint[];
  forecasts: LoggedForecastRow[];
  activeForecast: ProductForecastItem | null;
  forecastBatch: ForecastResponse | null;
  unitCode: string;
  locale: Locale;
  theme: ThemeMode;
}

const PAGE_SIZE = 10;

export function MarketTerminalView({
  selectedProduct,
  onSelectProduct,
  productsData,
  official,
  forecasts,
  activeForecast,
  forecastBatch,
  unitCode,
  locale,
  theme,
}: MarketTerminalViewProps) {
  const numberLocale = locale === "en" ? "en-US" : "vi-VN";
  const [page, setPage] = useState(1);

  useEffect(() => {
    setPage(1);
  }, [selectedProduct]);

  const selectedProductMeta = useMemo(
    () => productsData?.products.find((p) => p.product_id === selectedProduct) ?? null,
    [productsData, selectedProduct]
  );

  const brentSnap = useMemo(
    () =>
      computeMarketMetricSnapshot({
        official,
        forecasts,
        latestValue: productsData?.latest_market.brent_usd_per_barrel,
        latestDate: productsData?.latest_market.brent_observation_date,
        field: "brent_usd_per_barrel",
      }),
    [official, forecasts, productsData]
  );

  const fxSnap = useMemo(
    () =>
      computeMarketMetricSnapshot({
        official,
        forecasts,
        latestValue: productsData?.latest_market.usd_vnd_rate,
        latestDate: productsData?.latest_market.fx_observation_date,
        field: "usd_vnd_rate",
      }),
    [official, forecasts, productsData]
  );

  const historyRows = useMemo(
    () =>
      buildMarketForecastTableRows({
        forecasts,
        official,
        productId: selectedProduct,
      }),
    [forecasts, official, selectedProduct]
  );

  const totalPages = Math.max(1, Math.ceil(historyRows.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const paginatedRows = historyRows.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  // Latest forecast value: prefer active persisted batch item, fallback to newest history row
  const latestForecastValue =
    activeForecast?.scenario_no_bog.predicted_price ??
    (historyRows.length > 0 ? historyRows[0].predictedPrice : null);
  const latestForecastModel =
    activeForecast?.scenario_no_bog.model_version ??
    (historyRows.length > 0 ? historyRows[0].modelVersion : null);
  const latestForecastTarget =
    activeForecast?.target_effective_at_local ??
    (historyRows.length > 0 ? historyRows[0].targetEffectiveAtLocal : null);
  const latestForecastOrigin =
    forecastBatch?.forecasted_at_utc ??
    (historyRows.length > 0 ? historyRows[0].forecastedAtUtc : null);

  const latestActualValue = selectedProductMeta?.latest_price ?? null;
  const priceDiff =
    latestForecastValue !== null && latestActualValue !== null
      ? latestForecastValue - latestActualValue
      : null;
  const priceDiffPct =
    priceDiff !== null && latestActualValue !== null && latestActualValue > 0
      ? (priceDiff / latestActualValue) * 100
      : null;

  const orderingCheck = useMemo(
    () => validateGasolineForecastOrdering(forecastBatch?.forecasts),
    [forecastBatch]
  );

  return (
    <section
      aria-label={locale === "en" ? "Market Trading Terminal" : "Bảng điều khiển Thị trường"}
      className="w-full space-y-5"
    >
      {/* Explicit E5 < E10 Ordering Violation Error (never silently mutates numbers) */}
      {!orderingCheck.valid && orderingCheck.errorMessage && (
        <div
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-xs font-medium text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300"
        >
          {orderingCheck.errorMessage}
        </div>
      )}
      {/* 6 Balanced Market KPI Cards */}
      <div className="grid grid-cols-2 gap-2.5 md:grid-cols-3 xl:grid-cols-6">
        {/* 1. Brent Crude Oil */}
        <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-3 dark:border-[#1E232D] dark:bg-[#101319]">
          <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
            Brent Crude Oil
          </div>
          <div className="mt-1 font-mono text-base font-semibold tabular-nums text-slate-900 dark:text-white">
            {brentSnap.latestValue !== null ? `${brentSnap.latestValue.toFixed(2)} USD` : "—"}
          </div>
          <div className="mt-1 flex items-center justify-between gap-1 font-mono text-[11px] tabular-nums">
            <span
              className={
                brentSnap.delta === null
                  ? "text-slate-400 dark:text-[#5E6673]"
                  : brentSnap.delta > 0
                    ? "text-emerald-600 dark:text-[#00C087]"
                    : brentSnap.delta < 0
                      ? "text-red-600 dark:text-[#F6465D]"
                      : "text-slate-500 dark:text-[#848E9C]"
              }
            >
              {brentSnap.delta !== null
                ? `${brentSnap.delta > 0 ? "+" : ""}${brentSnap.delta.toFixed(2)}`
                : "—"}
            </span>
            <span className="truncate text-slate-400 dark:text-[#5E6673]">
              {brentSnap.observationDate ?? "—"}
            </span>
          </div>
        </div>

        {/* 2. USD / VND */}
        <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-3 dark:border-[#1E232D] dark:bg-[#101319]">
          <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
            USD / VND
          </div>
          <div className="mt-1 font-mono text-base font-semibold tabular-nums text-slate-900 dark:text-white">
            {fxSnap.latestValue !== null
              ? Math.round(fxSnap.latestValue).toLocaleString(numberLocale)
              : "—"}
          </div>
          <div className="mt-1 flex items-center justify-between gap-1 font-mono text-[11px] tabular-nums">
            <span
              className={
                fxSnap.delta === null
                  ? "text-slate-400 dark:text-[#5E6673]"
                  : fxSnap.delta > 0
                    ? "text-emerald-600 dark:text-[#00C087]"
                    : fxSnap.delta < 0
                      ? "text-red-600 dark:text-[#F6465D]"
                      : "text-slate-500 dark:text-[#848E9C]"
              }
            >
              {fxSnap.delta !== null
                ? `${fxSnap.delta > 0 ? "+" : ""}${Math.round(fxSnap.delta).toLocaleString(numberLocale)}`
                : "—"}
            </span>
            <span className="truncate text-slate-400 dark:text-[#5E6673]">
              {fxSnap.observationDate ?? "—"}
            </span>
          </div>
        </div>

        {/* 3. Actual Price (Selected Product) */}
        <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-3 dark:border-[#1E232D] dark:bg-[#101319]">
          <div className="truncate text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
            {locale === "en" ? "Actual Price" : "Giá thực tế"}
          </div>
          <div className="mt-1 font-mono text-base font-semibold tabular-nums text-emerald-700 dark:text-[#00C087]">
            {formatVnd(latestActualValue, "")}
            {latestActualValue !== null && (
              <span className="ml-1 text-[10px] font-normal text-slate-500 dark:text-[#848E9C]">
                VND
              </span>
            )}
          </div>
          <div className="mt-1 truncate font-mono text-[11px] tabular-nums text-slate-400 dark:text-[#5E6673]">
            {selectedProductMeta?.latest_effective_at_local
              ? formatShortTime(selectedProductMeta.latest_effective_at_local).slice(0, 10)
              : "—"}
          </div>
        </div>

        {/* 4. Latest Forecast */}
        <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-3 dark:border-[#1E232D] dark:bg-[#101319]">
          <div className="truncate text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
            {locale === "en" ? "Latest Forecast" : "Forecast mới nhất"}
          </div>
          <div className="mt-1 font-mono text-base font-semibold tabular-nums text-sky-700 dark:text-[#3B82F6]">
            {formatVnd(latestForecastValue, "")}
            {latestForecastValue !== null && (
              <span className="ml-1 text-[10px] font-normal text-slate-500 dark:text-[#848E9C]">
                VND
              </span>
            )}
          </div>
          <div className="mt-1 truncate font-mono text-[11px] text-slate-400 dark:text-[#5E6673]">
            {latestForecastModel ?? "—"}
          </div>
        </div>

        {/* 5. Actual vs Forecast Spread */}
        <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-3 dark:border-[#1E232D] dark:bg-[#101319]">
          <div className="truncate text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
            {locale === "en" ? "Spread (F - A)" : "Chênh lệch"}
          </div>
          <div
            className={`mt-1 font-mono text-base font-semibold tabular-nums ${
              priceDiff === null
                ? "text-slate-500 dark:text-[#848E9C]"
                : priceDiff > 0
                  ? "text-emerald-700 dark:text-[#00C087]"
                  : priceDiff < 0
                    ? "text-red-600 dark:text-[#F6465D]"
                    : "text-slate-700 dark:text-[#EAECEF]"
            }`}
          >
            {priceDiff !== null ? formatDelta(priceDiff, "") : "—"}
          </div>
          <div className="mt-1 font-mono text-[11px] tabular-nums text-slate-400 dark:text-[#5E6673]">
            {priceDiffPct !== null
              ? `${priceDiffPct > 0 ? "+" : ""}${priceDiffPct.toFixed(2)}%`
              : "—"}
          </div>
        </div>

        {/* 6. Forecast Effective Period */}
        <div className="rounded-lg border border-slate-200 bg-white px-3.5 py-3 dark:border-[#1E232D] dark:bg-[#101319]">
          <div className="truncate text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
            {locale === "en" ? "Effective Period" : "Hiệu lực forecast"}
          </div>
          <div className="mt-1 font-mono text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
            {latestForecastTarget ? formatShortTime(latestForecastTarget).slice(0, 16) : "—"}
          </div>
          <div className="mt-1 truncate font-mono text-[11px] tabular-nums text-slate-400 dark:text-[#5E6673]">
            {latestForecastOrigin
              ? `${locale === "en" ? "UTC" : "Tạo"}: ${formatShortTime(latestForecastOrigin).slice(5, 16)}`
              : "—"}
          </div>
        </div>
      </div>

      {/* Primary Centerpiece: Full-Width Fuel Price & Forecast History Chart */}
      <PriceChart
        official={official}
        forecasts={forecasts}
        liveForecast={activeForecast}
        liveForecastedAtUtc={forecastBatch?.forecasted_at_utc ?? null}
        productId={selectedProduct}
        unitCode={unitCode}
        productLabel={getProductLabel(selectedProduct, locale)}
        locale={locale}
        theme={theme}
        tall
      />

      {/* Full-Width Vertically Stacked Market Charts (Brent Crude Oil & USD/VND) */}
      <MarketCharts
        official={official}
        forecasts={forecasts}
        locale={locale}
        theme={theme}
      />

      {/* Professional Model Explanation directly below the Market Charts group (Zero raw Q1-Q6 labels) */}
      <ForecastExplanationPanel
        productId={selectedProduct}
        unitCode={unitCode}
        latestActualPrice={latestActualValue}
        forecast={activeForecast}
        latestMarket={productsData?.latest_market ?? null}
        forecastedAtUtc={latestForecastOrigin}
        locale={locale}
      />

      {/* Forecast History Table (Newest First, Paginated, Synchronized with product_id) */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-[#1E232D] dark:bg-[#101319]">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200/80 pb-3 dark:border-[#1E232D]">
          <div>
            <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
              {locale === "en"
                ? `Forecast History · ${getProductLabel(selectedProduct, locale)}`
                : `Lịch sử dự báo · ${getProductLabel(selectedProduct, locale)}`}
            </h3>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-[#848E9C]">
              {locale === "en"
                ? `${historyRows.length} persisted records sorted newest first`
                : `${historyRows.length} bản ghi dự báo đã lưu, sắp xếp mới nhất lên đầu`}
            </p>
          </div>
          {totalPages > 1 && (
            <div className="flex items-center gap-2 font-mono text-xs">
              <button
                type="button"
                disabled={safePage <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="rounded border border-slate-200 px-2.5 py-1 text-slate-600 transition hover:border-slate-300 hover:text-slate-900 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-500 dark:border-[#2B3139] dark:text-[#B7BDC6] dark:hover:text-white"
              >
                {locale === "en" ? "Prev" : "Trước"}
              </button>
              <span className="tabular-nums text-slate-500 dark:text-[#848E9C]">
                {safePage} / {totalPages}
              </span>
              <button
                type="button"
                disabled={safePage >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                className="rounded border border-slate-200 px-2.5 py-1 text-slate-600 transition hover:border-slate-300 hover:text-slate-900 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-500 dark:border-[#2B3139] dark:text-[#B7BDC6] dark:hover:text-white"
              >
                {locale === "en" ? "Next" : "Sau"}
              </button>
            </div>
          )}
        </div>

        {historyRows.length === 0 ? (
          <div className="py-8 text-center text-xs text-slate-500 dark:text-[#848E9C]">
            {locale === "en"
              ? "No persisted forecast history yet for this product. New automatic forecasts will appear here as soon as upstream Brent or USD/VND updates are processed."
              : "Chưa có lịch sử dự báo đã lưu cho mặt hàng này. Dự báo mới sẽ tự động hiển thị tại đây ngay khi dữ liệu Brent hoặc USD/VND cập nhật."}
          </div>
        ) : (
          <div className="mt-2 overflow-x-auto">
            <table className="min-w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200/80 font-mono text-[11px] uppercase text-slate-500 dark:border-[#1E232D] dark:text-[#848E9C]">
                  <th className="py-2.5 pr-4 font-medium">
                    {locale === "en" ? "Forecast Time" : "Thời điểm forecast"}
                  </th>
                  <th className="py-2.5 pr-4 text-right font-medium">
                    {locale === "en" ? "Actual Price" : "Giá thực tế"}
                  </th>
                  <th className="py-2.5 pr-4 text-right font-medium">
                    {locale === "en" ? "Forecast Price" : "Giá dự đoán"}
                  </th>
                  <th className="py-2.5 pr-4 text-right font-medium">
                    {locale === "en" ? "Error (F - A)" : "Sai lệch"}
                  </th>
                  <th className="py-2.5 pr-4 font-medium">
                    {locale === "en" ? "Model Version" : "Model version"}
                  </th>
                  <th className="py-2.5 text-right font-medium">
                    {locale === "en" ? "Status" : "Trạng thái dữ liệu"}
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 font-mono tabular-nums dark:divide-[#1E232D]">
                {paginatedRows.map((row) => (
                  <tr
                    key={row.forecastId}
                    className="transition-colors hover:bg-slate-50 dark:hover:bg-[#161A22]"
                  >
                    <td className="py-2.5 pr-4">
                      <div className="text-slate-800 dark:text-[#EAECEF]">
                        {formatShortTime(row.targetEffectiveAtLocal).slice(0, 16)}
                      </div>
                      <div className="text-[10px] text-slate-400 dark:text-[#5E6673]">
                        UTC: {formatShortTime(row.forecastedAtUtc)}
                      </div>
                    </td>
                    <td className="py-2.5 pr-4 text-right text-emerald-700 dark:text-[#00C087]">
                      {row.actualPrice !== null ? formatVnd(row.actualPrice, "") : "—"}
                    </td>
                    <td className="py-2.5 pr-4 text-right font-semibold text-sky-700 dark:text-[#60A5FA]">
                      {formatVnd(row.predictedPrice, "")}
                    </td>
                    <td
                      className={`py-2.5 pr-4 text-right ${
                        row.errorValue === null
                          ? "text-slate-400 dark:text-[#5E6673]"
                          : row.errorValue > 0
                            ? "text-emerald-600 dark:text-[#00C087]"
                            : row.errorValue < 0
                              ? "text-red-600 dark:text-[#F6465D]"
                              : "text-slate-600 dark:text-[#B7BDC6]"
                      }`}
                    >
                      {row.errorValue !== null ? formatDelta(row.errorValue, "") : "—"}
                    </td>
                    <td className="py-2.5 pr-4 text-slate-600 dark:text-[#B7BDC6]">
                      {row.modelVersion}
                    </td>
                    <td className="py-2.5 text-right">
                      <span className="inline-flex rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-[10px] uppercase text-slate-600 dark:border-[#2B3139] dark:bg-[#0B0D10] dark:text-[#B7BDC6]">
                        {row.status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 4-Product Live Comparison Matrix (Interactive Product Switcher) */}
      {forecastBatch && forecastBatch.forecasts.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-[#1E232D] dark:bg-[#101319]">
          <div className="flex items-center justify-between border-b border-slate-200/80 px-4 py-2.5 dark:border-[#1E232D]">
            <span className="font-mono text-[11px] font-semibold uppercase tracking-wide text-slate-600 dark:text-[#B7BDC6]">
              {locale === "en"
                ? "4-Product Persisted Forecast Matrix"
                : "Bảng so sánh dự báo 4 mặt hàng mục tiêu"}
            </span>
            <span className="font-mono text-[11px] text-slate-400 dark:text-[#5E6673]">
              {forecastBatch.model_version}
            </span>
          </div>
          <table className="min-w-full divide-y divide-slate-200/80 text-left text-xs dark:divide-[#1E232D]">
            <thead className="bg-slate-50 font-mono text-[10px] uppercase text-slate-500 dark:bg-[#0B0D10] dark:text-[#848E9C]">
              <tr>
                <th className="px-4 py-2.5">{locale === "en" ? "Product" : "Mặt hàng"}</th>
                <th className="px-4 py-2.5 text-right">
                  {locale === "en" ? "Latest Actual" : "Giá thực tế"}
                </th>
                <th className="px-4 py-2.5 text-right">
                  {locale === "en" ? "Forecast (No-BOG)" : "Dự đoán (Không BOG)"}
                </th>
                <th className="px-4 py-2.5 text-right">
                  {locale === "en" ? "With-BOG" : "Có BOG"}
                </th>
                <th className="px-4 py-2.5 text-right">P(SPEND)</th>
                <th className="px-4 py-2.5">{locale === "en" ? "Mode" : "Chế độ"}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 font-mono text-[11px] tabular-nums dark:divide-[#1E232D]">
              {forecastBatch.forecasts.map((f) => {
                const isSelected = f.product_id === selectedProduct;
                return (
                  <tr
                    key={f.product_id}
                    onClick={() => onSelectProduct(f.product_id)}
                    className={`cursor-pointer transition-colors ${
                      isSelected
                        ? "bg-sky-50/70 dark:bg-[#161B26]"
                        : "hover:bg-slate-50 dark:hover:bg-[#161A22]"
                    }`}
                  >
                    <td className="px-4 py-2.5 font-sans text-xs font-medium text-slate-900 dark:text-white">
                      {getProductLabel(f.product_id, locale)}
                    </td>
                    <td className="px-4 py-2.5 text-right text-emerald-700 dark:text-[#00C087]">
                      {formatVnd(f.latest_domestic_price, "")}
                    </td>
                    <td className="px-4 py-2.5 text-right font-semibold text-sky-700 dark:text-[#60A5FA]">
                      {formatVnd(f.scenario_no_bog.predicted_price, "")}
                    </td>
                    <td className="px-4 py-2.5 text-right text-slate-500 dark:text-[#848E9C]">
                      {f.scenario_with_bog.available
                        ? formatVnd(f.scenario_with_bog.predicted_price, "")
                        : "—"}
                    </td>
                    <td className="px-4 py-2.5 text-right text-slate-500 dark:text-[#848E9C]">
                      {formatPct(f.bog_probability.p_spend)}
                    </td>
                    <td className="px-4 py-2.5">
                      {f.used_fallback ? (
                        <span className="text-amber-600 dark:text-amber-400">
                          fallback ({f.fallback_reason})
                        </span>
                      ) : (
                        <span className="text-emerald-600 dark:text-[#00C087]">direct</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
