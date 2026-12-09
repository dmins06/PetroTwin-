"use client";

import React, { useMemo, useState } from "react";
import {
  buildDualPriceSeries,
  formatChartAxisDate,
  type ChartPoint,
  type ChartRangeKey,
  type ChartSeriesKey,
} from "@/lib/chartSeries";
import { UI_TEXT, type Locale, type ThemeMode } from "@/lib/i18n";
import type { LoggedForecastRow, OfficialPricePoint, ProductForecastItem } from "@/lib/types";
import { EmptyPanel } from "./StatePanels";

interface PriceChartProps {
  official: OfficialPricePoint[];
  forecasts: LoggedForecastRow[];
  liveForecast?: ProductForecastItem | null;
  liveForecastedAtUtc?: string | null;
  productId?: string;
  unitCode: string;
  productLabel: string;
  locale?: Locale;
  theme?: ThemeMode;
  tall?: boolean;
}

export function PriceChart({
  official,
  forecasts,
  liveForecast,
  liveForecastedAtUtc,
  productId,
  unitCode,
  productLabel,
  locale = "vi",
  theme = "dark",
  tall = false,
}: PriceChartProps) {
  const t = UI_TEXT[locale];
  const isDark = theme === "dark";
  const numberLocale = locale === "en" ? "en-US" : "vi-VN";

  const [range, setRange] = useState<ChartRangeKey>("all");
  const [visibleSeries, setVisibleSeries] = useState<Record<ChartSeriesKey, boolean>>({
    actual: true,
    forecast: true,
  });
  const [hovered, setHovered] = useState<ChartPoint | null>(null);

  const seriesStyles: Record<
    ChartSeriesKey,
    { label: string; color: string; dashArray?: string; strokeWidth: number }
  > = {
    actual: {
      label: t.chart.actualSeries,
      color: isDark ? "#00C087" : "#059669",
      strokeWidth: 2.4,
    },
    forecast: {
      label: t.chart.forecastHistorySeries,
      color: isDark ? "#3B82F6" : "#0284C7",
      dashArray: "7 4",
      strokeWidth: 2.4,
    },
  };
  const latestMarkerColor = isDark ? "#60A5FA" : "#0369A1";

  const chartData = useMemo(
    () =>
      buildDualPriceSeries({
        official,
        forecasts,
        liveForecast,
        liveForecastedAtUtc,
        productId,
        range,
        locale,
      }),
    [official, forecasts, liveForecast, liveForecastedAtUtc, productId, range, locale]
  );

  const toggleSeries = (key: ChartSeriesKey) => {
    setVisibleSeries((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const resetChart = () => {
    setRange("all");
    setVisibleSeries({ actual: true, forecast: true });
    setHovered(null);
  };

  const allPointsCount = chartData.actual.points.length + chartData.forecast.points.length;
  if (allPointsCount === 0) {
    return <EmptyPanel message={t.chart.emptyChart} />;
  }

  const visiblePoints = [
    ...(visibleSeries.actual ? chartData.actual.points : []),
    ...(visibleSeries.forecast ? chartData.forecast.points : []),
  ];
  const hasVisiblePoints = visiblePoints.length > 0;
  const allTs = hasVisiblePoints ? visiblePoints.map((p) => p.tsMs) : [0, 86400000];
  const allVals = hasVisiblePoints ? visiblePoints.map((p) => p.value) : [0, 1000];

  const minTs = Math.min(...allTs);
  const maxTs = Math.max(...allTs);
  const tsSpan = Math.max(maxTs - minTs, 86400000);

  const minVal = Math.min(...allVals);
  const maxVal = Math.max(...allVals);
  const pad = Math.max((maxVal - minVal) * 0.14, 240);
  const yMin = Math.max(0, minVal - pad);
  const yMax = maxVal + pad;

  const width = 1040;
  const height = tall ? 470 : 420;
  const ml = 84;
  const mr = 28;
  const mt = 24;
  const mb = 44;
  const innerW = width - ml - mr;
  const innerH = height - mt - mb;

  const xPos = (ms: number) => ml + ((ms - minTs) / tsSpan) * innerW;
  const yPos = (val: number) => mt + ((yMax - val) / (yMax - yMin || 1)) * innerH;

  const yTicks = Array.from({ length: 5 }, (_, i) => yMin + ((yMax - yMin) * i) / 4);
  const xTicks = Array.from({ length: 6 }, (_, i) => minTs + (tsSpan * i) / 5);

  const latestActualPt =
    chartData.actual.points[chartData.actual.points.length - 1] ?? null;
  const latestForecastPt =
    chartData.forecast.points[chartData.forecast.points.length - 1] ?? null;

  const gridStroke = isDark ? "rgba(255,255,255,0.06)" : "rgba(15,23,42,0.08)";
  const axisTextFill = isDark ? "#848E9C" : "#475569";
  const forecastZoneFill = isDark ? "rgba(59,130,246,0.06)" : "rgba(2,132,199,0.05)";
  const sepStroke = isDark ? "rgba(255,255,255,0.2)" : "rgba(15,23,42,0.2)";

  const rangeOptions: Array<{ key: ChartRangeKey; label: string }> = [
    { key: "7d", label: t.chart.range7d },
    { key: "30d", label: t.chart.range30d },
    { key: "90d", label: t.chart.range90d },
    { key: "all", label: t.chart.all },
  ];

  const isModifiedView = range !== "all" || !visibleSeries.actual || !visibleSeries.forecast;

  const hoveredActual =
    hovered === null
      ? null
      : hovered.series === "actual"
        ? hovered.value
        : (hovered.pairedActualValue ?? null);
  const hoveredForecast =
    hovered === null
      ? null
      : hovered.series === "forecast"
        ? hovered.value
        : (hovered.pairedForecastValue ?? null);

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-[#1E232D] dark:bg-[#101319] sm:p-5">
      {/* Top Toolbar: Product Title + Latest Values + Range Filter + Reset/Fit */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200/80 pb-3 dark:border-[#1E232D]">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
          <h2 className="text-base font-semibold tracking-tight text-slate-900 dark:text-white sm:text-lg">
            {productLabel}
          </h2>
          {latestActualPt && (
            <span className="inline-flex items-center gap-1.5 text-xs">
              <span
                className="inline-block h-2 w-2 rounded-full"
                style={{ backgroundColor: seriesStyles.actual.color }}
              />
              <span className="text-slate-500 dark:text-[#848E9C]">{t.chart.actualSeries}:</span>
              <strong className="font-mono font-semibold tabular-nums text-emerald-700 dark:text-[#00C087]">
                {Math.round(latestActualPt.value).toLocaleString(numberLocale)}
              </strong>
            </span>
          )}
          {latestForecastPt && (
            <span className="inline-flex items-center gap-1.5 text-xs">
              <span
                className="inline-block h-2 w-2 rounded-full ring-2 ring-sky-400/40"
                style={{ backgroundColor: latestMarkerColor }}
              />
              <span className="text-slate-500 dark:text-[#848E9C]">
                {t.chart.latestForecastSeries}:
              </span>
              <strong className="font-mono font-semibold tabular-nums text-sky-700 dark:text-[#60A5FA]">
                {Math.round(latestForecastPt.value).toLocaleString(numberLocale)}
              </strong>
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            role="group"
            aria-label={t.chart.rangeAria}
            className="inline-flex items-center rounded-md border border-slate-200 bg-slate-50 p-0.5 dark:border-[#1E232D] dark:bg-[#0B0D10]"
          >
            {rangeOptions.map((opt) => {
              const active = range === opt.key;
              return (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => setRange(opt.key)}
                  aria-pressed={active}
                  className={`rounded px-2.5 py-1 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-500 ${
                    active
                      ? "bg-slate-900 text-white dark:bg-[#1E232D] dark:text-white"
                      : "text-slate-600 hover:text-slate-900 dark:text-[#848E9C] dark:hover:text-white"
                  }`}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>

          <button
            type="button"
            onClick={resetChart}
            disabled={!isModifiedView && hovered === null}
            aria-label={t.chart.resetFit}
            className="rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-600 transition hover:border-slate-300 hover:text-slate-900 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-500 dark:border-[#1E232D] dark:bg-[#0B0D10] dark:text-[#848E9C] dark:hover:border-[#2B3139] dark:hover:text-white"
          >
            {t.chart.resetFit}
          </button>
        </div>
      </div>

      {/* Legend Bar: Actual Price, Forecast History, Latest Forecast */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          {(["actual", "forecast"] as ChartSeriesKey[]).map((key) => {
            const style = seriesStyles[key];
            const active = visibleSeries[key];
            const count = chartData[key].points.length;
            return (
              <button
                key={key}
                type="button"
                onClick={() => toggleSeries(key)}
                aria-pressed={active}
                className={`inline-flex items-center gap-2 rounded-md border px-2.5 py-1 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-500 ${
                  active
                    ? "border-slate-300 bg-white text-slate-900 dark:border-[#2B3139] dark:bg-[#161A22] dark:text-white"
                    : "border-slate-200 bg-transparent text-slate-400 line-through dark:border-[#1E232D] dark:text-[#5E6673]"
                }`}
              >
                {style.dashArray ? (
                  <span
                    className="inline-block h-0 w-4 border-t-2 border-dashed"
                    style={{ borderColor: style.color }}
                  />
                ) : (
                  <span
                    className="inline-block h-0.5 w-4"
                    style={{ backgroundColor: style.color }}
                  />
                )}
                <span>{style.label}</span>
                <span className="font-mono text-[11px] tabular-nums text-slate-500 dark:text-[#848E9C]">
                  ({count})
                </span>
              </button>
            );
          })}

          <span className="inline-flex items-center gap-1.5 rounded-md border border-slate-200/80 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-600 dark:border-[#1E232D] dark:bg-[#0B0D10] dark:text-[#B7BDC6]">
            <span
              className="inline-block h-2.5 w-2.5 rounded-full ring-2 ring-sky-500/40"
              style={{ backgroundColor: latestMarkerColor }}
            />
            <span>{t.chart.latestForecastSeries}</span>
          </span>
        </div>

        <span className="font-mono text-[11px] text-slate-500 dark:text-[#848E9C]">
          {unitCode}
        </span>
      </div>

      {/* Friendly Empty Forecast State (Actual price history still shown below) */}
      {!chartData.hasForecastHistory && (
        <div
          role="status"
          className="mt-3 rounded-md border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-600 dark:border-[#1E232D] dark:bg-[#0B0D10] dark:text-[#848E9C]"
        >
          {locale === "en"
            ? "No persisted forecast history yet for this product. Historical actual prices are displayed below and new forecasts will appear automatically once published."
            : "Chưa có lịch sử dự báo đã lưu cho mặt hàng này. Biểu đồ đang hiển thị toàn bộ lịch sử giá thực tế và sẽ tự cập nhật khi có bản dự báo mới."}
        </div>
      )}

      {/* Responsive SVG Trading Chart */}
      <div className="relative mt-3 w-full overflow-x-auto">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={`${productLabel} — ${t.chart.actualSeries} vs ${t.chart.forecastHistorySeries}`}
          className="h-auto w-full min-w-[540px] select-none"
          onMouseLeave={() => setHovered(null)}
        >
          {/* Forecast horizon shaded zone */}
          {chartData.separatorMs !== null && (
            <>
              <rect
                x={xPos(chartData.separatorMs)}
                y={mt}
                width={Math.max(0, ml + innerW - xPos(chartData.separatorMs))}
                height={innerH}
                fill={forecastZoneFill}
              />
              <line
                x1={xPos(chartData.separatorMs)}
                y1={mt}
                x2={xPos(chartData.separatorMs)}
                y2={mt + innerH}
                stroke={sepStroke}
                strokeDasharray="4 4"
                strokeWidth="1"
              />
            </>
          )}

          {/* Horizontal Grid + Y Axis Labels */}
          {yTicks.map((val, idx) => {
            const y = yPos(val);
            return (
              <g key={`y-${idx}`}>
                <line
                  x1={ml}
                  y1={y}
                  x2={ml + innerW}
                  y2={y}
                  stroke={gridStroke}
                  strokeWidth="1"
                />
                <text
                  x={ml - 10}
                  y={y + 4}
                  textAnchor="end"
                  fill={axisTextFill}
                  fontSize="11"
                  fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                >
                  {Math.round(val).toLocaleString(numberLocale)}
                </text>
              </g>
            );
          })}

          {/* X Axis Labels */}
          {xTicks.map((ms, idx) => {
            const x = xPos(ms);
            return (
              <text
                key={`x-${idx}`}
                x={x}
                y={height - 14}
                textAnchor="middle"
                fill={axisTextFill}
                fontSize="11"
                fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
              >
                {formatChartAxisDate(ms, locale)}
              </text>
            );
          })}

          {/* Actual Price Series (Solid Green) */}
          {visibleSeries.actual &&
            chartData.actual.segments.map((seg, i) => (
              <line
                key={`a-seg-${i}`}
                x1={xPos(seg.x1Ms)}
                y1={yPos(seg.y1Val)}
                x2={xPos(seg.x2Ms)}
                y2={yPos(seg.y2Val)}
                stroke={seriesStyles.actual.color}
                strokeWidth={seriesStyles.actual.strokeWidth}
                strokeLinecap="round"
                className="transition-opacity duration-150"
              />
            ))}

          {/* Forecast Price Series (Dashed Blue) */}
          {visibleSeries.forecast &&
            chartData.forecast.segments.map((seg, i) => (
              <line
                key={`f-seg-${i}`}
                x1={xPos(seg.x1Ms)}
                y1={yPos(seg.y1Val)}
                x2={xPos(seg.x2Ms)}
                y2={yPos(seg.y2Val)}
                stroke={seriesStyles.forecast.color}
                strokeWidth={seriesStyles.forecast.strokeWidth}
                strokeDasharray={seriesStyles.forecast.dashArray}
                strokeOpacity={seg.isBridge ? 0.65 : 1}
                strokeLinecap="round"
                className="transition-opacity duration-150"
              />
            ))}

          {/* Interactive Hover Crosshair */}
          {hovered && (
            <>
              <line
                x1={xPos(hovered.tsMs)}
                y1={mt}
                x2={xPos(hovered.tsMs)}
                y2={mt + innerH}
                stroke={isDark ? "rgba(255,255,255,0.22)" : "rgba(15,23,42,0.2)"}
                strokeDasharray="3 3"
                strokeWidth="1"
              />
              <line
                x1={ml}
                y1={yPos(hovered.value)}
                x2={ml + innerW}
                y2={yPos(hovered.value)}
                stroke={isDark ? "rgba(255,255,255,0.16)" : "rgba(15,23,42,0.15)"}
                strokeDasharray="3 3"
                strokeWidth="1"
              />
            </>
          )}

          {/* Interactive Data Points */}
          {(["actual", "forecast"] as ChartSeriesKey[]).map((key) => {
            if (!visibleSeries[key]) return null;
            const style = seriesStyles[key];
            const pts = chartData[key].points;
            return pts.map((pt, idx) => {
              const cx = xPos(pt.tsMs);
              const cy = yPos(pt.value);
              const isSelected =
                hovered !== null && hovered.series === pt.series && hovered.tsMs === pt.tsMs;
              const isLatestForecast = Boolean(pt.isLatestForecast || pt.isLive);
              const isEndpoint = idx === pts.length - 1;
              return (
                <g key={`${key}-pt-${idx}`}>
                  {isLatestForecast && (
                    <circle
                      cx={cx}
                      cy={cy}
                      r={isSelected ? 9 : 7}
                      fill={latestMarkerColor}
                      fillOpacity={0.2}
                    />
                  )}
                  <circle
                    cx={cx}
                    cy={cy}
                    r={isSelected ? 5.5 : isLatestForecast ? 4.8 : isEndpoint ? 3.8 : 2.5}
                    fill={
                      isLatestForecast
                        ? latestMarkerColor
                        : isSelected || isEndpoint
                          ? style.color
                          : isDark
                            ? "#101319"
                            : "#ffffff"
                    }
                    stroke={isLatestForecast ? "#ffffff" : style.color}
                    strokeWidth={isSelected || isLatestForecast ? 2 : 1.5}
                    className="transition-all duration-150"
                  />
                  <circle
                    cx={cx}
                    cy={cy}
                    r={12}
                    fill="transparent"
                    className="cursor-crosshair"
                    onMouseEnter={() => setHovered(pt)}
                  />
                </g>
              );
            });
          })}
        </svg>
      </div>

      {/* Unified Fixed Tooltip / Inspection Strip (Timestamp, Actual, Forecast, Model Version, Origin) */}
      <div className="mt-3 flex min-h-[44px] flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs dark:border-[#1E232D] dark:bg-[#0B0D10]">
        {hovered ? (
          <>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <span className="font-mono font-medium tabular-nums text-slate-700 dark:text-[#EAECEF]">
                {hovered.dateText}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="text-slate-500 dark:text-[#848E9C]">{t.chart.actualSeries}:</span>
                <strong className="font-mono font-semibold tabular-nums text-emerald-700 dark:text-[#00C087]">
                  {hoveredActual !== null
                    ? `${Math.round(hoveredActual).toLocaleString(numberLocale)} ${unitCode}`
                    : "—"}
                </strong>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="text-slate-500 dark:text-[#848E9C]">
                  {hovered.isLatestForecast
                    ? t.chart.latestForecastSeries
                    : t.chart.forecastHistorySeries}
                  :
                </span>
                <strong className="font-mono font-semibold tabular-nums text-sky-700 dark:text-[#60A5FA]">
                  {hoveredForecast !== null
                    ? `${Math.round(hoveredForecast).toLocaleString(numberLocale)} ${unitCode}`
                    : "—"}
                </strong>
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-slate-500 dark:text-[#848E9C]">
              {hovered.modelVersion && (
                <span>
                  {t.modelLabel}: <strong className="text-slate-700 dark:text-[#EAECEF]">{hovered.modelVersion}</strong>
                </span>
              )}
              {hovered.forecastedAtText && (
                <span>
                  {locale === "en" ? "Origin" : "Tạo lúc"}: {hovered.forecastedAtText}
                </span>
              )}
            </div>
          </>
        ) : (
          <span className="text-slate-500 dark:text-[#848E9C]">{t.chart.hoverHint}</span>
        )}
      </div>
    </div>
  );
}
