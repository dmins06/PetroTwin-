"use client";

import React, { useMemo, useState } from "react";
import { UI_TEXT, type Locale, type ThemeMode } from "@/lib/i18n";
import type { LoggedForecastRow, OfficialPricePoint, ProductForecastItem } from "@/lib/types";
import { EmptyPanel } from "./StatePanels";

interface PriceChartProps {
  official: OfficialPricePoint[];
  forecasts: LoggedForecastRow[];
  liveForecast?: ProductForecastItem | null;
  unitCode: string;
  productLabel: string;
  locale?: Locale;
  theme?: ThemeMode;
}

type SeriesKey = "actual" | "no_bog" | "with_bog";
type RangeKey = "15" | "30" | "40" | "all";

interface ChartPoint {
  tsMs: number;
  dateText: string;
  detailNote?: string;
  value: number;
  delta: number | null;
  series: SeriesKey;
  isLive?: boolean;
}

interface Segment {
  x1Ms: number;
  y1Val: number;
  x2Ms: number;
  y2Val: number;
  isBridge?: boolean;
}

const MAX_SEGMENT_GAP_MS = 60 * 24 * 60 * 60 * 1000;

function formatDateTime(tsStr: string, locale: Locale): string {
  const ms = Date.parse(tsStr);
  if (!Number.isFinite(ms)) return tsStr;
  const d = new Date(ms);
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yyyy = d.getFullYear();
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return locale === "en" ? `${yyyy}-${mm}-${dd} ${hh}:${mi}` : `${dd}/${mm}/${yyyy} ${hh}:${mi}`;
}

function formatAxisDate(ms: number, locale: Locale): string {
  const d = new Date(ms);
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yy = String(d.getFullYear()).slice(-2);
  return locale === "en" ? `${mm}/${dd}/${yy}` : `${dd}/${mm}/${yy}`;
}

function buildSeries(
  rawPoints: Array<{
    tsMs: number;
    dateText: string;
    detailNote?: string;
    value: number;
    isLive?: boolean;
  }>,
  series: SeriesKey,
  bridgeAnchor: { tsMs: number; value: number } | null
): { points: ChartPoint[]; segments: Segment[] } {
  const sorted = [...rawPoints].sort((a, b) => a.tsMs - b.tsMs);
  const deduped: typeof sorted = [];
  for (const pt of sorted) {
    if (deduped.length > 0 && deduped[deduped.length - 1].tsMs === pt.tsMs) {
      deduped[deduped.length - 1] = pt;
    } else {
      deduped.push(pt);
    }
  }

  const points: ChartPoint[] = [];
  const segments: Segment[] = [];

  for (let i = 0; i < deduped.length; i++) {
    const cur = deduped[i];
    let delta: number | null = null;
    if (i > 0) {
      const prev = deduped[i - 1];
      delta = cur.value - prev.value;
      if (cur.tsMs - prev.tsMs <= MAX_SEGMENT_GAP_MS) {
        segments.push({
          x1Ms: prev.tsMs,
          y1Val: prev.value,
          x2Ms: cur.tsMs,
          y2Val: cur.value,
        });
      }
    } else if (bridgeAnchor !== null) {
      delta = cur.value - bridgeAnchor.value;
    }

    points.push({
      tsMs: cur.tsMs,
      dateText: cur.dateText,
      detailNote: cur.detailNote,
      value: cur.value,
      delta,
      series,
      isLive: cur.isLive,
    });
  }

  // Bridge from latest official actual price to the first future forecast point so the
  // forecast line is always visually connected even when there is only 1 upcoming period.
  if (bridgeAnchor !== null && points.length > 0) {
    const firstFuture = points.find((p) => p.tsMs > bridgeAnchor.tsMs);
    if (firstFuture) {
      const hasPrevBeforeAnchor = points.some(
        (p) => p.tsMs <= bridgeAnchor.tsMs && firstFuture.tsMs - p.tsMs <= MAX_SEGMENT_GAP_MS
      );
      if (!hasPrevBeforeAnchor) {
        segments.unshift({
          x1Ms: bridgeAnchor.tsMs,
          y1Val: bridgeAnchor.value,
          x2Ms: firstFuture.tsMs,
          y2Val: firstFuture.value,
          isBridge: true,
        });
      }
    }
  }

  return { points, segments };
}

export function PriceChart({
  official,
  forecasts,
  liveForecast,
  unitCode,
  productLabel,
  locale = "vi",
  theme = "dark",
}: PriceChartProps) {
  const t = UI_TEXT[locale];
  const isDark = theme === "dark";
  const numberLocale = locale === "en" ? "en-US" : "vi-VN";

  const [range, setRange] = useState<RangeKey>("30");
  const [visibleSeries, setVisibleSeries] = useState<Record<SeriesKey, boolean>>({
    actual: true,
    no_bog: true,
    with_bog: true,
  });
  const [hovered, setHovered] = useState<ChartPoint | null>(null);

  const seriesStyles: Record<
    SeriesKey,
    { label: string; color: string; dashArray?: string; strokeWidth: number }
  > = {
    actual: {
      label: t.chart.actualSeries,
      color: isDark ? "#10B981" : "#059669",
      strokeWidth: 2.8,
    },
    no_bog: {
      label: t.chart.forecastNoBogSeries,
      color: isDark ? "#38BDF8" : "#0284C7",
      dashArray: "7 4",
      strokeWidth: 2.6,
    },
    with_bog: {
      label: t.chart.forecastWithBogSeries,
      color: isDark ? "#F59E0B" : "#D97706",
      dashArray: "3 3",
      strokeWidth: 2.4,
    },
  };

  const chartData = useMemo(() => {
    const sortedActual = [...official]
      .filter((d) => Number.isFinite(d.price_value))
      .sort((a, b) => a.effective_at_local.localeCompare(b.effective_at_local));

    const slicedActual =
      range === "all" ? sortedActual : sortedActual.slice(-Number(range));

    const rawActual: Array<{ tsMs: number; dateText: string; detailNote?: string; value: number }> =
      [];
    for (const pt of slicedActual) {
      const ms = Date.parse(pt.effective_at_local);
      if (!Number.isFinite(ms)) continue;
      rawActual.push({
        tsMs: ms,
        dateText: formatDateTime(pt.effective_at_local, locale),
        value: pt.price_value,
      });
    }

    const minActualMs = rawActual.length > 0 ? rawActual[0].tsMs : -Infinity;
    const latestActual =
      rawActual.length > 0 ? rawActual[rawActual.length - 1] : null;
    const bridgeAnchor = latestActual
      ? { tsMs: latestActual.tsMs, value: latestActual.value }
      : null;

    const rawNoBog: Array<{
      tsMs: number;
      dateText: string;
      detailNote?: string;
      value: number;
      isLive?: boolean;
    }> = [];
    const rawWithBog: Array<{
      tsMs: number;
      dateText: string;
      detailNote?: string;
      value: number;
      isLive?: boolean;
    }> = [];

    const sortedLogged = [...forecasts].sort((a, b) =>
      a.forecasted_at_utc.localeCompare(b.forecasted_at_utc)
    );
    for (const row of sortedLogged) {
      const tsStr = row.target_effective_at_local || row.forecasted_at_utc;
      const ms = Date.parse(tsStr);
      if (!Number.isFinite(ms) || ms < minActualMs) continue;

      if (Number.isFinite(row.scenario_no_bog)) {
        rawNoBog.push({
          tsMs: ms,
          dateText: formatDateTime(tsStr, locale),
          detailNote: row.model_version,
          value: row.scenario_no_bog,
        });
      }
      if (row.scenario_with_bog !== null && Number.isFinite(row.scenario_with_bog)) {
        rawWithBog.push({
          tsMs: ms,
          dateText: formatDateTime(tsStr, locale),
          detailNote: locale === "en" ? "BOG scenario" : "Kịch bản có BOG",
          value: row.scenario_with_bog,
        });
      }
    }

    if (liveForecast) {
      let liveMs = Date.parse(liveForecast.target_effective_at_local);
      if (!Number.isFinite(liveMs) && latestActual) {
        liveMs = latestActual.tsMs + 7 * 24 * 60 * 60 * 1000;
      }
      // Ensure live forecast plots cleanly to the right of latest actual if timestamps match
      if (latestActual && liveMs <= latestActual.tsMs) {
        liveMs = latestActual.tsMs + 7 * 24 * 60 * 60 * 1000;
      }
      if (Number.isFinite(liveMs)) {
        const liveDate = formatDateTime(liveForecast.target_effective_at_local, locale);
        const noBogVal = liveForecast.scenario_no_bog.predicted_price;
        if (Number.isFinite(noBogVal)) {
          rawNoBog.push({
            tsMs: liveMs,
            dateText: liveDate,
            detailNote: `${liveForecast.scenario_no_bog.model_version} (Live)`,
            value: noBogVal,
            isLive: true,
          });
        }
        if (
          liveForecast.scenario_with_bog.available &&
          liveForecast.scenario_with_bog.predicted_price !== null &&
          Number.isFinite(liveForecast.scenario_with_bog.predicted_price)
        ) {
          rawWithBog.push({
            tsMs: liveMs,
            dateText: liveDate,
            detailNote: locale === "en" ? "Live With-BOG" : "Dự báo có BOG (Live)",
            value: liveForecast.scenario_with_bog.predicted_price,
            isLive: true,
          });
        }
      }
    }

    const seriesMap: Record<SeriesKey, { points: ChartPoint[]; segments: Segment[] }> = {
      actual: buildSeries(rawActual, "actual", null),
      no_bog: buildSeries(rawNoBog, "no_bog", bridgeAnchor),
      with_bog: buildSeries(rawWithBog, "with_bog", bridgeAnchor),
    };

    const hasFutureForecast =
      latestActual !== null &&
      (["no_bog", "with_bog"] as SeriesKey[]).some((k) =>
        seriesMap[k].points.some((p) => p.tsMs > latestActual.tsMs)
      );

    return {
      seriesMap,
      separatorMs: hasFutureForecast && latestActual ? latestActual.tsMs : null,
    };
  }, [official, forecasts, liveForecast, range, locale]);

  const toggleSeries = (key: SeriesKey) => {
    setVisibleSeries((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const allPointsCount = (["actual", "no_bog", "with_bog"] as SeriesKey[]).reduce(
    (sum, k) => sum + chartData.seriesMap[k].points.length,
    0
  );

  if (allPointsCount === 0) {
    return <EmptyPanel message={t.chart.emptyChart} />;
  }

  const visiblePoints = (["actual", "no_bog", "with_bog"] as SeriesKey[]).flatMap((k) =>
    visibleSeries[k] ? chartData.seriesMap[k].points : []
  );

  const hasVisiblePoints = visiblePoints.length > 0;
  const allTs = hasVisiblePoints ? visiblePoints.map((p) => p.tsMs) : [0, 86400000];
  const allVals = hasVisiblePoints ? visiblePoints.map((p) => p.value) : [0, 1000];

  const minTs = Math.min(...allTs);
  const maxTs = Math.max(...allTs);
  const tsSpan = Math.max(maxTs - minTs, 86400000);

  const minVal = Math.min(...allVals);
  const maxVal = Math.max(...allVals);
  const pad = Math.max((maxVal - minVal) * 0.16, 260);
  const yMin = Math.max(0, minVal - pad);
  const yMax = maxVal + pad;

  const width = 960;
  const height = 390;
  const ml = 82;
  const mr = 32;
  const mt = 28;
  const mb = 44;
  const innerW = width - ml - mr;
  const innerH = height - mt - mb;

  const xPos = (ms: number) => ml + ((ms - minTs) / tsSpan) * innerW;
  const yPos = (val: number) => mt + ((yMax - val) / (yMax - yMin || 1)) * innerH;

  const yTicks = Array.from({ length: 5 }, (_, i) => yMin + ((yMax - yMin) * i) / 4);
  const xTicks = Array.from({ length: 5 }, (_, i) => minTs + (tsSpan * i) / 4);

  const latestActualPt =
    chartData.seriesMap.actual.points[chartData.seriesMap.actual.points.length - 1] ?? null;
  const latestForecastNoBogPt =
    chartData.seriesMap.no_bog.points[chartData.seriesMap.no_bog.points.length - 1] ?? null;
  const latestForecastWithBogPt =
    chartData.seriesMap.with_bog.points[chartData.seriesMap.with_bog.points.length - 1] ?? null;

  const actualAreaPath =
    visibleSeries.actual && chartData.seriesMap.actual.points.length >= 2
      ? (() => {
          const pts = chartData.seriesMap.actual.points;
          const baseY = mt + innerH;
          const lineCoords = pts.map((p) => `${xPos(p.tsMs)},${yPos(p.value)}`).join(" L ");
          return `M ${xPos(pts[0].tsMs)},${baseY} L ${lineCoords} L ${xPos(pts[pts.length - 1].tsMs)},${baseY} Z`;
        })()
      : null;

  const gridStroke = isDark ? "rgba(255,255,255,0.07)" : "rgba(15,23,42,0.08)";
  const axisTextFill = isDark ? "#A1A1AA" : "#475569";
  const forecastZoneFill = isDark ? "rgba(56,189,248,0.06)" : "rgba(2,132,199,0.06)";
  const sepStroke = isDark ? "rgba(255,255,255,0.22)" : "rgba(15,23,42,0.22)";

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-white/[0.08] dark:bg-[#0e1014] dark:shadow-none sm:p-6">
      {/* Header row: Title + Summary Pills + Range selector */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-slate-900 dark:text-white sm:text-xl">
              {productLabel}
            </h2>
            <span className="rounded-full bg-sky-100 px-2.5 py-0.5 text-xs font-medium text-sky-800 dark:bg-sky-500/15 dark:text-sky-300">
              {t.chart.titleSuffix}
            </span>
          </div>

          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs sm:text-sm">
            {latestActualPt && (
              <span className="inline-flex items-center gap-1.5 text-slate-600 dark:text-zinc-300">
                <span
                  className="h-2.5 w-2.5 rounded-full"
                  style={{ backgroundColor: seriesStyles.actual.color }}
                />
                <span>{t.latestActual}:</span>
                <strong className="font-semibold tabular-nums text-slate-900 dark:text-white">
                  {Math.round(latestActualPt.value).toLocaleString(numberLocale)} {unitCode}
                </strong>
              </span>
            )}
            {latestForecastNoBogPt && (
              <span className="inline-flex items-center gap-1.5 text-slate-600 dark:text-zinc-300">
                <span
                  className="h-2.5 w-2.5 rounded-full"
                  style={{ backgroundColor: seriesStyles.no_bog.color }}
                />
                <span>{t.forecastNoBog}:</span>
                <strong className="font-semibold tabular-nums text-sky-700 dark:text-sky-300">
                  {Math.round(latestForecastNoBogPt.value).toLocaleString(numberLocale)} {unitCode}
                </strong>
                {latestActualPt && (
                  <span
                    className={`rounded px-1.5 py-0.5 text-xs font-medium tabular-nums ${
                      latestForecastNoBogPt.value - latestActualPt.value > 0
                        ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-500/15 dark:text-emerald-300"
                        : latestForecastNoBogPt.value - latestActualPt.value < 0
                          ? "bg-red-100 text-red-700 dark:bg-red-500/15 dark:text-red-300"
                          : "bg-slate-100 text-slate-600 dark:bg-white/10 dark:text-zinc-300"
                    }`}
                  >
                    {latestForecastNoBogPt.value - latestActualPt.value > 0 ? "+" : ""}
                    {Math.round(
                      latestForecastNoBogPt.value - latestActualPt.value
                    ).toLocaleString(numberLocale)}
                  </span>
                )}
              </span>
            )}
            {latestForecastWithBogPt && (
              <span className="inline-flex items-center gap-1.5 text-slate-600 dark:text-zinc-300">
                <span
                  className="h-2.5 w-2.5 rounded-full"
                  style={{ backgroundColor: seriesStyles.with_bog.color }}
                />
                <span>{t.forecastWithBog}:</span>
                <strong className="font-semibold tabular-nums text-amber-700 dark:text-amber-300">
                  {Math.round(latestForecastWithBogPt.value).toLocaleString(numberLocale)}{" "}
                  {unitCode}
                </strong>
              </span>
            )}
          </div>
        </div>

        {/* Period range selector */}
        <div
          role="group"
          aria-label={t.chart.rangeAria}
          className="inline-flex items-center rounded-lg bg-slate-100 p-1 dark:bg-white/[0.05]"
        >
          {(
            [
              { key: "15", label: t.chart.periods15 },
              { key: "30", label: t.chart.periods30 },
              { key: "40", label: t.chart.periods40 },
              { key: "all", label: t.chart.all },
            ] as Array<{ key: RangeKey; label: string }>
          ).map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => setRange(item.key)}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                range === item.key
                  ? "bg-slate-900 text-white shadow-sm dark:bg-white dark:text-zinc-950"
                  : "text-slate-600 hover:text-slate-900 dark:text-zinc-400 dark:hover:text-white"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {/* Interactive Series Toggle Legend */}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-y border-slate-200/80 py-3 dark:border-white/[0.06]">
        <div className="flex flex-wrap items-center gap-2">
          {(["actual", "no_bog", "with_bog"] as SeriesKey[]).map((key) => {
            const style = seriesStyles[key];
            const pts = chartData.seriesMap[key].points;
            const isEmpty = pts.length === 0;
            const isActive = visibleSeries[key] && !isEmpty;

            return (
              <button
                key={key}
                type="button"
                disabled={isEmpty}
                onClick={() => toggleSeries(key)}
                aria-pressed={isActive}
                className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                  isEmpty
                    ? "cursor-not-allowed border-transparent bg-slate-100 text-slate-400 dark:bg-white/[0.02] dark:text-zinc-500"
                    : isActive
                      ? "border-slate-300 bg-slate-100 text-slate-900 dark:border-white/15 dark:bg-white/[0.09] dark:text-white"
                      : "border-transparent bg-slate-50 text-slate-500 hover:bg-slate-100 dark:bg-white/[0.03] dark:text-zinc-400 dark:hover:bg-white/[0.06]"
                }`}
              >
                <svg aria-hidden="true" width="22" height="8" viewBox="0 0 22 8" className="shrink-0">
                  <line
                    x1="0"
                    y1="4"
                    x2="22"
                    y2="4"
                    stroke={isEmpty ? "#94A3B8" : style.color}
                    strokeWidth={style.strokeWidth}
                    strokeDasharray={style.dashArray}
                    strokeOpacity={isActive ? 1 : 0.4}
                  />
                </svg>
                <span>{style.label}</span>
                {isEmpty ? (
                  <span className="rounded bg-slate-200/70 px-1.5 py-0.5 text-[11px] font-normal text-slate-500 dark:bg-white/[0.05] dark:text-zinc-400">
                    {t.chart.noDataBadge}
                  </span>
                ) : (
                  <span className="tabular-nums opacity-70">({pts.length})</span>
                )}
              </button>
            );
          })}
        </div>

        <span className="text-xs text-slate-500 dark:text-zinc-400">{t.chart.bridgeNote}</span>
      </div>

      {/* SVG Combined Chart */}
      <div className="relative mt-4 overflow-x-auto">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="h-auto w-full min-w-[640px] select-none"
          role="img"
          aria-label={`${productLabel} — ${t.chart.titleSuffix}`}
          onMouseLeave={() => setHovered(null)}
        >
          <defs>
            <linearGradient id="actualAreaGrad" x1="0" y1="0" x2="0" y2="1">
              <stop
                offset="0%"
                stopColor={seriesStyles.actual.color}
                stopOpacity={isDark ? 0.2 : 0.16}
              />
              <stop offset="100%" stopColor={seriesStyles.actual.color} stopOpacity={0} />
            </linearGradient>
          </defs>

          {/* Forecast horizon shaded zone */}
          {chartData.separatorMs !== null && (
            <g>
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
                strokeWidth="1.25"
                strokeDasharray="4 4"
              />
              <text
                x={Math.min(xPos(chartData.separatorMs) + 8, ml + innerW - 95)}
                y={mt + 14}
                fill={seriesStyles.no_bog.color}
                fontSize="11"
                fontWeight="600"
              >
                {t.chart.forecastZone} →
              </text>
            </g>
          )}

          {/* Horizontal Y grid & labels */}
          {yTicks.map((v, idx) => {
            const y = yPos(v);
            return (
              <g key={idx}>
                <line x1={ml} y1={y} x2={ml + innerW} y2={y} stroke={gridStroke} strokeWidth="1" />
                <text
                  x={ml - 10}
                  y={y + 4}
                  textAnchor="end"
                  fill={axisTextFill}
                  fontSize="11"
                  className="tabular-nums"
                >
                  {Math.round(v).toLocaleString(numberLocale)}
                </text>
              </g>
            );
          })}

          {/* X axis labels */}
          {xTicks.map((ms, idx) => (
            <text
              key={idx}
              x={xPos(ms)}
              y={height - 14}
              textAnchor="middle"
              fill={axisTextFill}
              fontSize="11"
              className="tabular-nums"
            >
              {formatAxisDate(ms, locale)}
            </text>
          ))}

          {/* Subtle gradient under Actual Price line */}
          {actualAreaPath && <path d={actualAreaPath} fill="url(#actualAreaGrad)" />}

          {/* Line segments for Actual, Forecast (No BOG), Forecast (With BOG) */}
          {(["actual", "no_bog", "with_bog"] as SeriesKey[]).map((key) => {
            if (!visibleSeries[key]) return null;
            const style = seriesStyles[key];
            return (
              <g key={key}>
                {chartData.seriesMap[key].segments.map((seg, idx) => (
                  <line
                    key={idx}
                    x1={xPos(seg.x1Ms)}
                    y1={yPos(seg.y1Val)}
                    x2={xPos(seg.x2Ms)}
                    y2={yPos(seg.y2Val)}
                    stroke={style.color}
                    strokeWidth={style.strokeWidth}
                    strokeDasharray={seg.isBridge ? "6 4" : style.dashArray}
                    strokeLinecap="round"
                  />
                ))}
              </g>
            );
          })}

          {/* Hover vertical guideline */}
          {hovered && (
            <line
              x1={xPos(hovered.tsMs)}
              y1={mt}
              x2={xPos(hovered.tsMs)}
              y2={mt + innerH}
              stroke={sepStroke}
              strokeWidth="1"
              strokeDasharray="3 3"
            />
          )}

          {/* Interactive data point markers */}
          {(["actual", "no_bog", "with_bog"] as SeriesKey[]).map((key) => {
            if (!visibleSeries[key]) return null;
            const style = seriesStyles[key];
            return (
              <g key={`pts-${key}`}>
                {chartData.seriesMap[key].points.map((pt, idx) => {
                  const cx = xPos(pt.tsMs);
                  const cy = yPos(pt.value);
                  const isHovered =
                    hovered?.tsMs === pt.tsMs && hovered?.series === pt.series;
                  const radius = isHovered ? 6.5 : pt.isLive ? 5.5 : key === "actual" ? 3.5 : 4.2;

                  return (
                    <g key={idx}>
                      {pt.isLive && (
                        <circle
                          cx={cx}
                          cy={cy}
                          r={10}
                          fill={style.color}
                          fillOpacity={0.18}
                        />
                      )}
                      <circle
                        cx={cx}
                        cy={cy}
                        r={radius}
                        fill={style.color}
                        stroke={isDark ? "#0e1014" : "#ffffff"}
                        strokeWidth={isHovered || pt.isLive ? 2.2 : 1.4}
                        className="cursor-pointer transition-all"
                        onMouseEnter={() => setHovered(pt)}
                      />
                    </g>
                  );
                })}
              </g>
            );
          })}
        </svg>

        {/* Bottom Interactive Inspection Bar */}
        <div className="mt-2 flex min-h-[38px] flex-wrap items-center justify-between gap-2 rounded-xl bg-slate-50 px-3.5 py-2 text-xs dark:bg-white/[0.03]">
          {hovered ? (
            <>
              <div className="flex flex-wrap items-center gap-2.5">
                <span
                  className="inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 font-semibold"
                  style={{
                    backgroundColor: `${seriesStyles[hovered.series].color}22`,
                    color: seriesStyles[hovered.series].color,
                  }}
                >
                  {seriesStyles[hovered.series].label}
                </span>
                <span className="tabular-nums text-slate-600 dark:text-zinc-300">
                  {hovered.dateText}
                </span>
                <strong className="text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
                  {Math.round(hovered.value).toLocaleString(numberLocale)} {unitCode}
                </strong>
                {hovered.delta !== null && (
                  <span
                    className={`font-medium tabular-nums ${
                      hovered.delta > 0
                        ? "text-emerald-600 dark:text-emerald-400"
                        : hovered.delta < 0
                          ? "text-red-600 dark:text-red-400"
                          : "text-slate-500 dark:text-zinc-400"
                    }`}
                  >
                    ({hovered.delta > 0 ? "+" : ""}
                    {Math.round(hovered.delta).toLocaleString(numberLocale)} {unitCode})
                  </span>
                )}
              </div>
              {hovered.detailNote && (
                <span className="font-mono text-[11px] text-slate-500 dark:text-zinc-400">
                  {hovered.detailNote}
                </span>
              )}
            </>
          ) : (
            <span className="text-slate-500 dark:text-zinc-400">{t.chart.hoverHint}</span>
          )}
        </div>
      </div>
    </div>
  );
}
