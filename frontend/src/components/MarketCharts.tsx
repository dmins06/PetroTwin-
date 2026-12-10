"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { formatChartAxisDate, formatChartDateTime } from "@/lib/chartSeries";
import {
  computePresetViewport,
  DAY_MS,
  panViewport,
  TIME_RANGE_PRESETS,
  type TimeRangePreset,
  type ViewportWindow,
  zoomViewport,
} from "@/lib/chartViewport";
import type { Locale, ThemeMode } from "@/lib/i18n";
import type { LoggedForecastRow, OfficialPricePoint } from "@/lib/types";
import { EmptyPanel } from "./StatePanels";

export interface MarketSeriesPoint {
  tsMs: number;
  rawTs: string;
  value: number;
  kind: "actual" | "forecast";
  source: string;
  modelVersion?: string;
}

interface InteractiveMarketChartCardProps {
  title: string;
  subtitle: string;
  unit: string;
  sourceLabel: string;
  points: MarketSeriesPoint[];
  formatVal: (v: number) => string;
  accentColor: string;
  accentFill: string;
  locale: Locale;
  theme: ThemeMode;
  loadingMore?: boolean;
}

function InteractiveMarketChartCard({
  title,
  subtitle,
  unit,
  sourceLabel,
  points,
  formatVal,
  accentColor,
  accentFill,
  locale,
  theme,
  loadingMore = false,
}: InteractiveMarketChartCardProps) {
  const isDark = theme === "dark";
  const [preset, setPreset] = useState<TimeRangePreset>("ALL");
  const [viewport, setViewport] = useState<ViewportWindow | null>(null);
  const [hovered, setHovered] = useState<MarketSeriesPoint | null>(null);
  const [dragging, setDragging] = useState(false);

  const svgRef = useRef<SVGSVGElement | null>(null);
  const dragStartXRef = useRef<number | null>(null);
  const dragViewportRef = useRef<ViewportWindow | null>(null);
  const pinchDistRef = useRef<number | null>(null);
  const pinchViewportRef = useRef<ViewportWindow | null>(null);

  const fullMinTs = points.length > 0 ? points[0].tsMs : 0;
  const fullMaxTs = points.length > 0 ? points[points.length - 1].tsMs : DAY_MS;

  useEffect(() => {
    if (points.length === 0) {
      setViewport(null);
      return;
    }
    setViewport(computePresetViewport(fullMinTs, fullMaxTs, preset));
  }, [fullMinTs, fullMaxTs, preset, points.length]);

  if (points.length === 0) {
    return (
      <div className="w-full rounded-lg border border-slate-200 bg-white p-4 dark:border-[#1E232D] dark:bg-[#101319] sm:p-5">
        <div className="mb-2 flex items-center justify-between border-b border-slate-200/80 pb-3 dark:border-[#1E232D]">
          <div>
            <h3 className="text-base font-semibold text-slate-900 dark:text-white">{title}</h3>
            <p className="text-xs text-slate-500 dark:text-[#848E9C]">{subtitle}</p>
          </div>
          <span className="font-mono text-xs text-slate-500 dark:text-[#848E9C]">{unit}</span>
        </div>
        <EmptyPanel
          message={
            locale === "en"
              ? `No historical ${title} observations available yet.`
              : `Chưa có dữ liệu lịch sử ${title} từ API.`
          }
        />
      </div>
    );
  }

  const activeWindow: ViewportWindow =
    viewport ?? computePresetViewport(fullMinTs, fullMaxTs, "ALL");
  const winMinTs = activeWindow.startMs;
  const winMaxTs = Math.max(activeWindow.endMs, winMinTs + DAY_MS);
  const winSpan = winMaxTs - winMinTs;

  const actualPoints = points.filter((p) => p.kind === "actual");
  const forecastPoints = points.filter((p) => p.kind === "forecast");
  const latestActual = actualPoints[actualPoints.length - 1] ?? points[points.length - 1];
  const prevActual = actualPoints.length >= 2 ? actualPoints[actualPoints.length - 2] : null;
  const latestDelta = prevActual ? latestActual.value - prevActual.value : null;
  const latestDeltaPct =
    latestDelta !== null && prevActual && prevActual.value !== 0
      ? (latestDelta / prevActual.value) * 100
      : null;

  const visiblePoints = points.filter((p) => p.tsMs >= winMinTs && p.tsMs <= winMaxTs);
  const domainPoints = visiblePoints.length > 0 ? visiblePoints : points;
  const vals = domainPoints.map((p) => p.value);
  const minVal = Math.min(...vals);
  const maxVal = Math.max(...vals);
  const pad = Math.max((maxVal - minVal) * 0.14, minVal * 0.01 || 1);
  const yMin = Math.max(0, minVal - pad);
  const yMax = maxVal + pad;

  const width = 1200;
  const height = 450;
  const ml = 80;
  const mr = 28;
  const mt = 24;
  const mb = 44;
  const innerW = width - ml - mr;
  const innerH = height - mt - mb;
  const clipId = `clip-${title.replace(/[^a-zA-Z0-9]/g, "").toLowerCase()}`;

  const xPos = (ms: number) => ml + ((ms - winMinTs) / winSpan) * innerW;
  const yPos = (val: number) => mt + ((yMax - val) / (yMax - yMin || 1)) * innerH;

  const actualPath = actualPoints
    .map((p, i) => `${i === 0 ? "M" : "L"} ${xPos(p.tsMs).toFixed(1)} ${yPos(p.value).toFixed(1)}`)
    .join(" ");

  const forecastPath =
    forecastPoints.length > 0
      ? [latestActual, ...forecastPoints]
          .map(
            (p, i) => `${i === 0 ? "M" : "L"} ${xPos(p.tsMs).toFixed(1)} ${yPos(p.value).toFixed(1)}`
          )
          .join(" ")
      : "";

  const areaPath =
    actualPoints.length > 1
      ? `${actualPath} L ${xPos(actualPoints[actualPoints.length - 1].tsMs).toFixed(1)} ${(mt + innerH).toFixed(1)} L ${xPos(actualPoints[0].tsMs).toFixed(1)} ${(mt + innerH).toFixed(1)} Z`
      : "";

  const yTicks = Array.from({ length: 5 }, (_, i) => yMin + ((yMax - yMin) * i) / 4);
  const xTicks = Array.from({ length: 6 }, (_, i) => winMinTs + (winSpan * i) / 5);

  const gridStroke = isDark ? "rgba(255,255,255,0.06)" : "rgba(15,23,42,0.08)";
  const axisTextFill = isDark ? "#848E9C" : "#475569";
  const forecastZoneFill = isDark ? "rgba(59,130,246,0.06)" : "rgba(2,132,199,0.05)";
  const sepStroke = isDark ? "rgba(255,255,255,0.22)" : "rgba(15,23,42,0.2)";

  const getPlotMetrics = (clientX: number) => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return { plotWidthPx: innerW, ratio: 0.5 };
    const scaleX = rect.width / width;
    const plotLeft = rect.left + ml * scaleX;
    const plotWidthPx = Math.max(innerW * scaleX, 1);
    const ratio = Math.min(Math.max((clientX - plotLeft) / plotWidthPx, 0), 1);
    return { plotWidthPx, ratio };
  };

  const findNearestPoint = (clientX: number) => {
    const { ratio } = getPlotMetrics(clientX);
    const targetTs = winMinTs + ratio * winSpan;
    let best: MarketSeriesPoint | null = null;
    let bestDist = Infinity;
    for (const pt of domainPoints) {
      const dist = Math.abs(pt.tsMs - targetTs);
      if (dist < bestDist) {
        bestDist = dist;
        best = pt;
      }
    }
    return best;
  };

  const handleMouseDown = (e: React.MouseEvent<SVGSVGElement>) => {
    if (e.button !== 0) return;
    dragStartXRef.current = e.clientX;
    dragViewportRef.current = activeWindow;
    setDragging(true);
  };

  const handleMouseMove = (e: React.MouseEvent<SVGSVGElement>) => {
    if (dragStartXRef.current !== null && dragViewportRef.current !== null) {
      const { plotWidthPx } = getPlotMetrics(e.clientX);
      const deltaPx = e.clientX - dragStartXRef.current;
      setViewport(
        panViewport(dragViewportRef.current, deltaPx, plotWidthPx, fullMinTs, fullMaxTs)
      );
      return;
    }
    setHovered(findNearestPoint(e.clientX));
  };

  const endDrag = () => {
    dragStartXRef.current = null;
    dragViewportRef.current = null;
    setDragging(false);
  };

  const handleWheel = (e: React.WheelEvent<SVGSVGElement>) => {
    e.preventDefault();
    const { ratio } = getPlotMetrics(e.clientX);
    const factor = e.deltaY > 0 ? 1.18 : 0.84;
    setViewport(zoomViewport(activeWindow, factor, ratio, fullMinTs, fullMaxTs));
  };

  const handleTouchStart = (e: React.TouchEvent<SVGSVGElement>) => {
    if (e.touches.length === 1) {
      dragStartXRef.current = e.touches[0].clientX;
      dragViewportRef.current = activeWindow;
      pinchDistRef.current = null;
      setHovered(findNearestPoint(e.touches[0].clientX));
    } else if (e.touches.length === 2) {
      const dist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
      pinchDistRef.current = Math.max(dist, 1);
      pinchViewportRef.current = activeWindow;
      dragStartXRef.current = null;
    }
  };

  const handleTouchMove = (e: React.TouchEvent<SVGSVGElement>) => {
    if (e.touches.length === 1 && dragStartXRef.current !== null && dragViewportRef.current) {
      const { plotWidthPx } = getPlotMetrics(e.touches[0].clientX);
      const deltaPx = e.touches[0].clientX - dragStartXRef.current;
      setViewport(
        panViewport(dragViewportRef.current, deltaPx, plotWidthPx, fullMinTs, fullMaxTs)
      );
      setHovered(findNearestPoint(e.touches[0].clientX));
    } else if (
      e.touches.length === 2 &&
      pinchDistRef.current !== null &&
      pinchViewportRef.current
    ) {
      const dist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
      const midX = (e.touches[0].clientX + e.touches[1].clientX) / 2;
      const { ratio } = getPlotMetrics(midX);
      const factor = pinchDistRef.current / Math.max(dist, 1);
      setViewport(zoomViewport(pinchViewportRef.current, factor, ratio, fullMinTs, fullMaxTs));
    }
  };

  const handleTouchEnd = () => {
    dragStartXRef.current = null;
    dragViewportRef.current = null;
    pinchDistRef.current = null;
    pinchViewportRef.current = null;
  };

  const handlePresetClick = (p: TimeRangePreset) => {
    setPreset(p);
    setViewport(computePresetViewport(fullMinTs, fullMaxTs, p));
  };

  const handleZoomButton = (factor: number) => {
    setViewport(zoomViewport(activeWindow, factor, 0.5, fullMinTs, fullMaxTs));
  };

  const isPannedToStart = winMinTs <= fullMinTs + DAY_MS;

  return (
    <article
      aria-label={title}
      className="w-full rounded-lg border border-slate-200 bg-white p-4 dark:border-[#1E232D] dark:bg-[#101319] sm:p-5"
    >
      {/* Top Header: Title + Source on Left, Large Latest Value on Top Right */}
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-200/80 pb-3.5 dark:border-[#1E232D]">
        <div>
          <div className="flex items-center gap-2">
            <span
              className="inline-block h-2.5 w-2.5 rounded-full"
              style={{ backgroundColor: accentColor }}
            />
            <h3 className="text-base font-semibold tracking-tight text-slate-900 dark:text-white sm:text-lg">
              {title}
            </h3>
            <span className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[10px] uppercase text-slate-500 dark:border-[#2B3139] dark:bg-[#0B0D10] dark:text-[#848E9C]">
              {sourceLabel}
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-500 dark:text-[#848E9C]">{subtitle}</p>
        </div>

        <div className="text-right">
          <div
            className="font-mono text-2xl font-bold tabular-nums sm:text-3xl"
            style={{ color: accentColor }}
          >
            {formatVal(latestActual.value)}
            <span className="ml-1.5 text-xs font-medium text-slate-500 dark:text-[#848E9C]">
              {unit}
            </span>
          </div>
          <div className="mt-0.5 flex items-center justify-end gap-2 font-mono text-xs tabular-nums">
            {latestDelta !== null && (
              <span
                className={
                  latestDelta > 0
                    ? "text-emerald-600 dark:text-[#00C087]"
                    : latestDelta < 0
                      ? "text-red-600 dark:text-[#F6465D]"
                      : "text-slate-500 dark:text-[#848E9C]"
                }
              >
                {latestDelta > 0 ? "+" : ""}
                {formatVal(latestDelta)}
                {latestDeltaPct !== null
                  ? ` (${latestDeltaPct > 0 ? "+" : ""}${latestDeltaPct.toFixed(2)}%)`
                  : ""}
              </span>
            )}
            <span className="text-slate-400 dark:text-[#5E6673]">
              {latestActual.rawTs.slice(0, 10)}
            </span>
          </div>
        </div>
      </div>

      {/* Toolbar: Legend on Left, 1M / 3M / 6M / 1Y / ALL + Zoom + Reset on Right */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5 text-slate-700 dark:text-[#EAECEF]">
            <span
              className="inline-block h-0.5 w-4"
              style={{ backgroundColor: accentColor }}
            />
            <span>{locale === "en" ? "Actual" : "Giá thực tế"}</span>
            <span className="font-mono text-[11px] tabular-nums text-slate-500 dark:text-[#848E9C]">
              ({actualPoints.length})
            </span>
          </span>
          {forecastPoints.length > 0 && (
            <span className="inline-flex items-center gap-1.5 text-slate-700 dark:text-[#EAECEF]">
              <span
                className="inline-block h-0 w-4 border-t-2 border-dashed"
                style={{ borderColor: accentColor }}
              />
              <span>{locale === "en" ? "Forecast" : "Dự đoán"}</span>
            </span>
          )}
          <span className="hidden text-[11px] text-slate-400 dark:text-[#5E6673] sm:inline">
            {locale === "en"
              ? "Drag to pan history · Scroll to zoom"
              : "Kéo ngang để xem lịch sử · Cuộn để phóng to/thu nhỏ"}
          </span>
          {loadingMore && isPannedToStart && (
            <span className="rounded bg-sky-50 px-2 py-0.5 text-[11px] text-sky-700 dark:bg-sky-500/10 dark:text-[#60A5FA]">
              {locale === "en" ? "Loading history..." : "Đang tải thêm lịch sử..."}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <div
            role="group"
            aria-label={`${title} ${locale === "en" ? "time range" : "khoảng thời gian"}`}
            className="inline-flex items-center rounded-md border border-slate-200 bg-slate-50 p-0.5 dark:border-[#1E232D] dark:bg-[#0B0D10]"
          >
            {TIME_RANGE_PRESETS.map((p) => {
              const active = preset === p;
              return (
                <button
                  key={p}
                  type="button"
                  onClick={() => handlePresetClick(p)}
                  aria-pressed={active}
                  className={`rounded px-2.5 py-1 font-mono text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-500 ${
                    active
                      ? "bg-slate-900 text-white dark:bg-[#1E232D] dark:text-white"
                      : "text-slate-600 hover:text-slate-900 dark:text-[#848E9C] dark:hover:text-white"
                  }`}
                >
                  {p}
                </button>
              );
            })}
          </div>

          <button
            type="button"
            onClick={() => handleZoomButton(0.75)}
            aria-label={locale === "en" ? "Zoom in" : "Phóng to"}
            className="rounded-md border border-slate-200 bg-white px-2 py-1 font-mono text-xs font-medium text-slate-600 hover:text-slate-900 dark:border-[#1E232D] dark:bg-[#0B0D10] dark:text-[#848E9C] dark:hover:text-white"
          >
            +
          </button>
          <button
            type="button"
            onClick={() => handleZoomButton(1.33)}
            aria-label={locale === "en" ? "Zoom out" : "Thu nhỏ"}
            className="rounded-md border border-slate-200 bg-white px-2 py-1 font-mono text-xs font-medium text-slate-600 hover:text-slate-900 dark:border-[#1E232D] dark:bg-[#0B0D10] dark:text-[#848E9C] dark:hover:text-white"
          >
            −
          </button>
          <button
            type="button"
            onClick={() => handlePresetClick("ALL")}
            className="rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900 dark:border-[#1E232D] dark:bg-[#0B0D10] dark:text-[#848E9C] dark:hover:text-white"
          >
            {locale === "en" ? "Reset" : "Đặt lại"}
          </button>
        </div>
      </div>

      {/* Large Full-Width Interactive SVG Canvas (440px+ desktop, min 320px mobile, zero page horizontal scroll) */}
      <div className="relative mt-3 w-full overflow-hidden">
        <svg
          ref={svgRef}
          viewBox={`0 0 ${width} ${height}`}
          preserveAspectRatio="none"
          role="img"
          aria-label={`${title} (${unit})`}
          className={`h-[340px] min-h-[320px] w-full select-none touch-pan-y md:h-[440px] xl:h-[470px] ${
            dragging ? "cursor-grabbing" : "cursor-grab"
          }`}
          onMouseDown={handleMouseDown}
          onMouseMove={handleMouseMove}
          onMouseUp={endDrag}
          onMouseLeave={() => {
            endDrag();
            setHovered(null);
          }}
          onWheel={handleWheel}
          onTouchStart={handleTouchStart}
          onTouchMove={handleTouchMove}
          onTouchEnd={handleTouchEnd}
        >
          <defs>
            <clipPath id={clipId}>
              <rect x={ml} y={mt} width={innerW} height={innerH} />
            </clipPath>
          </defs>

          {/* Horizontal Grid + Y-Axis Labels */}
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
                  {formatVal(val)}
                </text>
              </g>
            );
          })}

          {/* X-Axis Labels */}
          {xTicks.map((ms, idx) => (
            <text
              key={`x-${idx}`}
              x={xPos(ms)}
              y={height - 14}
              textAnchor="middle"
              fill={axisTextFill}
              fontSize="11"
              fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
            >
              {formatChartAxisDate(ms, locale)}
            </text>
          ))}

          {/* Clipped Plot Series */}
          <g clipPath={`url(#${clipId})`}>
            {/* Forecast shaded zone if forecast exists */}
            {forecastPoints.length > 0 && (
              <>
                <rect
                  x={xPos(latestActual.tsMs)}
                  y={mt}
                  width={Math.max(0, ml + innerW - xPos(latestActual.tsMs))}
                  height={innerH}
                  fill={forecastZoneFill}
                />
                <line
                  x1={xPos(latestActual.tsMs)}
                  y1={mt}
                  x2={xPos(latestActual.tsMs)}
                  y2={mt + innerH}
                  stroke={sepStroke}
                  strokeDasharray="4 4"
                  strokeWidth="1"
                />
              </>
            )}

            {/* Subtle area fill under actual line */}
            {areaPath && <path d={areaPath} fill={accentFill} />}

            {/* Actual solid line */}
            {actualPoints.length > 1 && (
              <path
                d={actualPath}
                fill="none"
                stroke={accentColor}
                strokeWidth="2.4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            )}

            {/* Forecast dashed line (only if real forecast data exists) */}
            {forecastPath && (
              <path
                d={forecastPath}
                fill="none"
                stroke={accentColor}
                strokeWidth="2.2"
                strokeDasharray="7 4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            )}

            {/* Latest Endpoint Marker */}
            <circle
              cx={xPos(latestActual.tsMs)}
              cy={yPos(latestActual.value)}
              r={8}
              fill={accentColor}
              fillOpacity={0.18}
            />
            <circle
              cx={xPos(latestActual.tsMs)}
              cy={yPos(latestActual.value)}
              r={4.2}
              fill={accentColor}
              stroke={isDark ? "#101319" : "#ffffff"}
              strokeWidth="1.8"
            />

            {/* Crosshair & Hover Marker */}
            {hovered && (
              <>
                <line
                  x1={xPos(hovered.tsMs)}
                  y1={mt}
                  x2={xPos(hovered.tsMs)}
                  y2={mt + innerH}
                  stroke={isDark ? "rgba(255,255,255,0.24)" : "rgba(15,23,42,0.22)"}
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
                <circle
                  cx={xPos(hovered.tsMs)}
                  cy={yPos(hovered.value)}
                  r={5.5}
                  fill={accentColor}
                  stroke="#ffffff"
                  strokeWidth="2"
                />
              </>
            )}
          </g>
        </svg>
      </div>

      {/* Fixed Unified Tooltip Bar (Timestamp, Value, Source, Actual/Forecast, Model Version) */}
      <div className="mt-3 flex min-h-[42px] flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs dark:border-[#1E232D] dark:bg-[#0B0D10]">
        {hovered ? (
          <>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <span className="font-mono font-medium tabular-nums text-slate-700 dark:text-[#EAECEF]">
                {formatChartDateTime(hovered.rawTs, locale)}
              </span>
              <strong
                className="font-mono text-sm font-semibold tabular-nums"
                style={{ color: accentColor }}
              >
                {formatVal(hovered.value)} {unit}
              </strong>
              <span className="rounded border border-slate-200 bg-white px-2 py-0.5 font-mono text-[10px] uppercase text-slate-600 dark:border-[#2B3139] dark:bg-[#101319] dark:text-[#B7BDC6]">
                {hovered.kind === "actual"
                  ? locale === "en"
                    ? "Actual"
                    : "Thực tế"
                  : locale === "en"
                    ? "Forecast"
                    : "Dự đoán"}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-slate-500 dark:text-[#848E9C]">
              <span>
                {locale === "en" ? "Source:" : "Nguồn:"}{" "}
                <strong className="text-slate-700 dark:text-[#EAECEF]">{hovered.source}</strong>
              </span>
              {hovered.modelVersion && (
                <span>
                  Model:{" "}
                  <strong className="text-slate-700 dark:text-[#EAECEF]">
                    {hovered.modelVersion}
                  </strong>
                </span>
              )}
            </div>
          </>
        ) : (
          <span className="text-slate-500 dark:text-[#848E9C]">
            {locale === "en"
              ? "Hover to inspect exact timestamp, value, and source · Drag horizontally to pan history"
              : "Di chuột lên biểu đồ để xem ngày/giờ, giá trị và nguồn dữ liệu · Kéo ngang để xem lịch sử"}
          </span>
        )}
      </div>
    </article>
  );
}

export function MarketCharts({
  official,
  forecasts,
  locale = "vi",
  theme = "dark",
  loadingMore = false,
}: {
  official: OfficialPricePoint[];
  forecasts: LoggedForecastRow[];
  locale?: Locale;
  theme?: ThemeMode;
  loadingMore?: boolean;
}) {
  const isDark = theme === "dark";
  const numberLocale = locale === "en" ? "en-US" : "vi-VN";

  const { brentPoints, fxPoints } = useMemo(() => {
    const brentMap = new Map<number, MarketSeriesPoint>();
    const fxMap = new Map<number, MarketSeriesPoint>();

    for (const row of official) {
      const ms = Date.parse(row.effective_at_local);
      if (!Number.isFinite(ms)) continue;
      if (row.brent_usd_per_barrel !== null && Number.isFinite(row.brent_usd_per_barrel)) {
        brentMap.set(ms, {
          tsMs: ms,
          rawTs: row.effective_at_local,
          value: row.brent_usd_per_barrel,
          kind: "actual",
          source: "EIA / FRED",
        });
      }
      if (row.usd_vnd_rate !== null && Number.isFinite(row.usd_vnd_rate)) {
        fxMap.set(ms, {
          tsMs: ms,
          rawTs: row.effective_at_local,
          value: row.usd_vnd_rate,
          kind: "actual",
          source: "SBV · Algolab",
        });
      }
    }

    for (const row of forecasts) {
      const ms = Date.parse(row.forecasted_at_utc);
      if (!Number.isFinite(ms)) continue;
      if (row.brent_usd_per_barrel != null && Number.isFinite(row.brent_usd_per_barrel)) {
        brentMap.set(ms, {
          tsMs: ms,
          rawTs: row.forecasted_at_utc,
          value: row.brent_usd_per_barrel,
          kind: "actual",
          source: "EIA / FRED",
          modelVersion: row.model_version,
        });
      }
      if (row.usd_vnd_rate != null && Number.isFinite(row.usd_vnd_rate)) {
        fxMap.set(ms, {
          tsMs: ms,
          rawTs: row.forecasted_at_utc,
          value: row.usd_vnd_rate,
          kind: "actual",
          source: "SBV · Algolab",
          modelVersion: row.model_version,
        });
      }
    }

    return {
      brentPoints: [...brentMap.values()].sort((a, b) => a.tsMs - b.tsMs),
      fxPoints: [...fxMap.values()].sort((a, b) => a.tsMs - b.tsMs),
    };
  }, [official, forecasts]);

  return (
    <div className="flex w-full flex-col gap-5">
      <InteractiveMarketChartCard
        title="Brent Crude Oil"
        subtitle={
          locale === "en"
            ? "International benchmark dated Brent crude oil spot price"
            : "Giá dầu thô Brent quốc tế tham chiếu cho thị trường xăng dầu"
        }
        unit="USD/barrel"
        sourceLabel="EIA / FRED"
        points={brentPoints}
        formatVal={(v) => v.toFixed(2)}
        accentColor={isDark ? "#F59E0B" : "#D97706"}
        accentFill={isDark ? "rgba(245, 158, 11, 0.08)" : "rgba(217, 119, 6, 0.07)"}
        locale={locale}
        theme={theme}
        loadingMore={loadingMore}
      />

      <InteractiveMarketChartCard
        title="USD / VND Exchange Rate"
        subtitle={
          locale === "en"
            ? "State Bank of Vietnam central reference USD/VND exchange rate"
            : "Tỷ giá trung tâm USD/VND tham chiếu Ngân hàng Nhà nước"
        }
        unit="VND/USD"
        sourceLabel="SBV · Algolab"
        points={fxPoints}
        formatVal={(v) => Math.round(v).toLocaleString(numberLocale)}
        accentColor={isDark ? "#3B82F6" : "#0284C7"}
        accentFill={isDark ? "rgba(59, 130, 246, 0.08)" : "rgba(2, 132, 199, 0.07)"}
        locale={locale}
        theme={theme}
        loadingMore={loadingMore}
      />
    </div>
  );
}
