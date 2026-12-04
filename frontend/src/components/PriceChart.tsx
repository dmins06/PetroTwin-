"use client";

import React, { useMemo, useState } from "react";
import type { LoggedForecastRow, OfficialPricePoint, ProductForecastItem } from "@/lib/types";
import { EmptyPanel } from "./StatePanels";

interface PriceChartProps {
  official: OfficialPricePoint[];
  forecasts: LoggedForecastRow[];
  liveForecast?: ProductForecastItem | null;
  unitCode: string;
  productLabel: string;
}

type SeriesKey = "actual" | "forecast" | "no_bog" | "with_bog";
type Direction = "up" | "down" | "neutral";
type RangeKey = "15" | "30" | "40" | "all";

interface ChartPoint {
  tsMs: number;
  dateText: string;
  detailNote?: string;
  value: number;
  delta: number | null;
  direction: Direction;
  series: SeriesKey;
}

interface LineSegment {
  x1Ms: number;
  y1Val: number;
  x2Ms: number;
  y2Val: number;
  direction: Direction;
}

const MAX_SEGMENT_GAP_MS = 45 * 24 * 60 * 60 * 1000; // 45 days — do not falsely bridge large gaps

const DIRECTION_STROKE: Record<Direction, string> = {
  up: "#22C55E",
  down: "#EF4444",
  neutral: "#94A3B8",
};

const SERIES_META: Record<
  SeriesKey,
  {
    label: string;
    dashArray?: string;
    strokeWidth: number;
  }
> = {
  actual: {
    label: "Giá thực tế",
    strokeWidth: 2.5,
  },
  forecast: {
    label: "Dự báo",
    dashArray: "7 4",
    strokeWidth: 2.2,
  },
  no_bog: {
    label: "Dự báo không BOG",
    dashArray: "3 3",
    strokeWidth: 1.9,
  },
  with_bog: {
    label: "Dự báo có BOG",
    dashArray: "2 3",
    strokeWidth: 2.1,
  },
};

function getDirection(delta: number | null): Direction {
  if (delta === null || !Number.isFinite(delta) || delta === 0) return "neutral";
  return delta > 0 ? "up" : "down";
}

function formatViDateTime(tsStr: string): string {
  const ms = Date.parse(tsStr);
  if (!Number.isFinite(ms)) return tsStr;
  const d = new Date(ms);
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yyyy = d.getFullYear();
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return `${dd}/${mm}/${yyyy} ${hh}:${mi}`;
}

function formatViAxisDate(ms: number): string {
  const d = new Date(ms);
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yy = String(d.getFullYear()).slice(-2);
  return `${dd}/${mm}/${yy}`;
}

function buildDirectionalSeries(
  rawPoints: Array<{ tsMs: number; dateText: string; detailNote?: string; value: number }>,
  series: SeriesKey,
  singlePointRefValue: number | null
): { points: ChartPoint[]; segments: LineSegment[] } {
  const sorted = [...rawPoints].sort((a, b) => a.tsMs - b.tsMs);
  // Deduplicate identical timestamps by keeping the latest entry
  const deduped: typeof sorted = [];
  for (const pt of sorted) {
    if (deduped.length > 0 && deduped[deduped.length - 1].tsMs === pt.tsMs) {
      deduped[deduped.length - 1] = pt;
    } else {
      deduped.push(pt);
    }
  }

  const points: ChartPoint[] = [];
  const segments: LineSegment[] = [];

  for (let i = 0; i < deduped.length; i++) {
    const cur = deduped[i];
    let delta: number | null = null;
    if (i > 0) {
      const prev = deduped[i - 1];
      const gapMs = cur.tsMs - prev.tsMs;
      if (gapMs <= MAX_SEGMENT_GAP_MS) {
        delta = cur.value - prev.value;
        segments.push({
          x1Ms: prev.tsMs,
          y1Val: prev.value,
          x2Ms: cur.tsMs,
          y2Val: cur.value,
          direction: getDirection(delta),
        });
      }
    } else if (deduped.length === 1 && singlePointRefValue !== null) {
      delta = cur.value - singlePointRefValue;
    }

    points.push({
      tsMs: cur.tsMs,
      dateText: cur.dateText,
      detailNote: cur.detailNote,
      value: cur.value,
      delta,
      direction: getDirection(delta),
      series,
    });
  }

  return { points, segments };
}

export function PriceChart({
  official,
  forecasts,
  liveForecast,
  unitCode,
  productLabel,
}: PriceChartProps) {
  const [range, setRange] = useState<RangeKey>("30");
  const [visibleSeries, setVisibleSeries] = useState<Record<SeriesKey, boolean>>({
    actual: true,
    forecast: true,
    no_bog: true,
    with_bog: true,
  });
  const [hovered, setHovered] = useState<ChartPoint | null>(null);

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
        dateText: formatViDateTime(pt.effective_at_local),
        value: pt.price_value,
      });
    }

    const minActualMs = rawActual.length > 0 ? rawActual[0].tsMs : -Infinity;
    const maxActualMs = rawActual.length > 0 ? rawActual[rawActual.length - 1].tsMs : null;
    const latestActualVal = rawActual.length > 0 ? rawActual[rawActual.length - 1].value : null;

    const rawForecast: Array<{ tsMs: number; dateText: string; detailNote?: string; value: number }> =
      [];
    const rawNoBog: Array<{ tsMs: number; dateText: string; detailNote?: string; value: number }> =
      [];
    const rawWithBog: Array<{ tsMs: number; dateText: string; detailNote?: string; value: number }> =
      [];

    const sortedLogged = [...forecasts].sort((a, b) =>
      a.forecasted_at_utc.localeCompare(b.forecasted_at_utc)
    );
    for (const row of sortedLogged) {
      const tsStr = row.target_effective_at_local || row.forecasted_at_utc;
      const ms = Date.parse(tsStr);
      if (!Number.isFinite(ms) || ms < minActualMs) continue;

      const hasNoBog = Number.isFinite(row.scenario_no_bog);
      const hasWithBog =
        row.scenario_with_bog !== null && Number.isFinite(row.scenario_with_bog);

      if (hasNoBog) {
        rawNoBog.push({
          tsMs: ms,
          dateText: formatViDateTime(tsStr),
          detailNote: row.model_version,
          value: row.scenario_no_bog,
        });
      }
      if (hasWithBog && row.scenario_with_bog !== null) {
        rawWithBog.push({
          tsMs: ms,
          dateText: formatViDateTime(tsStr),
          detailNote: "Có kích hoạt BOG",
          value: row.scenario_with_bog,
        });
      }
      // Effective applied forecast: With-BOG if activated, otherwise base No-BOG
      if (hasWithBog && row.scenario_with_bog !== null) {
        rawForecast.push({
          tsMs: ms,
          dateText: formatViDateTime(tsStr),
          detailNote: "Hiệu lực (Có BOG)",
          value: row.scenario_with_bog,
        });
      } else if (hasNoBog) {
        rawForecast.push({
          tsMs: ms,
          dateText: formatViDateTime(tsStr),
          detailNote: `Hiệu lực (${row.model_version})`,
          value: row.scenario_no_bog,
        });
      }
    }

    if (liveForecast) {
      const liveMs = Date.parse(liveForecast.target_effective_at_local);
      if (Number.isFinite(liveMs)) {
        const liveDate = formatViDateTime(liveForecast.target_effective_at_local);
        const noBogVal = liveForecast.scenario_no_bog.predicted_price;
        const withBogVal =
          liveForecast.scenario_with_bog.available &&
          liveForecast.scenario_with_bog.predicted_price !== null
            ? liveForecast.scenario_with_bog.predicted_price
            : null;

        if (Number.isFinite(noBogVal)) {
          rawNoBog.push({
            tsMs: liveMs,
            dateText: liveDate,
            detailNote: liveForecast.scenario_no_bog.model_version,
            value: noBogVal,
          });
        }
        if (withBogVal !== null && Number.isFinite(withBogVal)) {
          rawWithBog.push({
            tsMs: liveMs,
            dateText: liveDate,
            detailNote: "Kịch bản có BOG",
            value: withBogVal,
          });
        }
        const effectiveVal = withBogVal ?? noBogVal;
        if (Number.isFinite(effectiveVal)) {
          rawForecast.push({
            tsMs: liveMs,
            dateText: liveDate,
            detailNote: withBogVal !== null ? "Hiệu lực (Có BOG)" : "Hiệu lực (Không BOG)",
            value: effectiveVal,
          });
        }
      }
    }

    const seriesMap: Record<SeriesKey, { points: ChartPoint[]; segments: LineSegment[] }> = {
      actual: buildDirectionalSeries(rawActual, "actual", null),
      forecast: buildDirectionalSeries(rawForecast, "forecast", latestActualVal),
      no_bog: buildDirectionalSeries(rawNoBog, "no_bog", latestActualVal),
      with_bog: buildDirectionalSeries(rawWithBog, "with_bog", latestActualVal),
    };

    const hasFutureForecast =
      maxActualMs !== null &&
      (["forecast", "no_bog", "with_bog"] as SeriesKey[]).some((k) =>
        seriesMap[k].points.some((p) => p.tsMs > maxActualMs)
      );

    return {
      seriesMap,
      separatorMs: hasFutureForecast ? maxActualMs : null,
    };
  }, [official, forecasts, liveForecast, range]);

  const toggleSeries = (key: SeriesKey) => {
    setVisibleSeries((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const allPointsCount = (["actual", "forecast", "no_bog", "with_bog"] as SeriesKey[]).reduce(
    (sum, k) => sum + chartData.seriesMap[k].points.length,
    0
  );

  if (allPointsCount === 0) {
    return (
      <EmptyPanel message="Chưa có dữ liệu giá thực tế hoặc dự báo cho mặt hàng này." />
    );
  }

  const visiblePoints = (["actual", "forecast", "no_bog", "with_bog"] as SeriesKey[]).flatMap(
    (k) => (visibleSeries[k] ? chartData.seriesMap[k].points : [])
  );

  const hasVisiblePoints = visiblePoints.length > 0;
  const allTs = hasVisiblePoints ? visiblePoints.map((p) => p.tsMs) : [0, 86400000];
  const allVals = hasVisiblePoints ? visiblePoints.map((p) => p.value) : [0, 1000];

  const minTs = Math.min(...allTs);
  const maxTs = Math.max(...allTs);
  const tsSpan = Math.max(maxTs - minTs, 86400000);

  const minVal = Math.min(...allVals);
  const maxVal = Math.max(...allVals);
  const pad = Math.max((maxVal - minVal) * 0.14, 250);
  const yMin = Math.max(0, minVal - pad);
  const yMax = maxVal + pad;

  const width = 960;
  const height = 400;
  const ml = 82;
  const mr = 28;
  const mt = 24;
  const mb = 44;
  const innerW = width - ml - mr;
  const innerH = height - mt - mb;

  const xPos = (ms: number) => ml + ((ms - minTs) / tsSpan) * innerW;
  const yPos = (val: number) => mt + ((yMax - val) / (yMax - yMin || 1)) * innerH;

  const yTicks = Array.from({ length: 5 }, (_, i) => yMin + ((yMax - yMin) * i) / 4);
  const xTicks = Array.from({ length: 5 }, (_, i) => minTs + (tsSpan * i) / 4);

  const latestActualPt =
    chartData.seriesMap.actual.points[chartData.seriesMap.actual.points.length - 1] ?? null;

  return (
    <div className="rounded-2xl border border-white/[0.08] bg-[#0e1014] p-5 sm:p-6">
      {/* Header row: Title + Range selector */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-white sm:text-xl">
            {productLabel}
          </h2>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-zinc-400">
            <span>Đơn vị: {unitCode}</span>
            {latestActualPt && (
              <>
                <span className="text-zinc-600">·</span>
                <span className="tabular-nums text-zinc-200">
                  Mới nhất:{" "}
                  <strong className="font-semibold text-white">
                    {Math.round(latestActualPt.value).toLocaleString("vi-VN")} {unitCode}
                  </strong>
                </span>
                {latestActualPt.delta !== null && (
                  <span
                    className={`font-medium tabular-nums ${
                      latestActualPt.direction === "up"
                        ? "text-emerald-400"
                        : latestActualPt.direction === "down"
                          ? "text-red-400"
                          : "text-zinc-400"
                    }`}
                  >
                    {latestActualPt.delta > 0 ? "+" : ""}
                    {Math.round(latestActualPt.delta).toLocaleString("vi-VN")}
                  </span>
                )}
              </>
            )}
          </div>
        </div>

        {/* Period range selector */}
        <div
          role="group"
          aria-label="Khoảng thời gian biểu đồ"
          className="inline-flex items-center rounded-lg bg-white/[0.04] p-1"
        >
          {(
            [
              { key: "15", label: "15 kỳ" },
              { key: "30", label: "30 kỳ" },
              { key: "40", label: "40 kỳ" },
              { key: "all", label: "Tất cả" },
            ] as Array<{ key: RangeKey; label: string }>
          ).map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => setRange(item.key)}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                range === item.key
                  ? "bg-white text-zinc-950 shadow-sm"
                  : "text-zinc-400 hover:text-white"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {/* Interactive 4-series Legend + Directional color legend */}
      <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-y border-white/[0.06] py-3">
        <div className="flex flex-wrap items-center gap-2">
          {(["actual", "forecast", "no_bog", "with_bog"] as SeriesKey[]).map((key) => {
            const meta = SERIES_META[key];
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
                className={`inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                  isEmpty
                    ? "cursor-not-allowed bg-white/[0.02] text-zinc-500"
                    : isActive
                      ? "bg-white/[0.1] text-white"
                      : "bg-white/[0.03] text-zinc-400 hover:bg-white/[0.06] hover:text-zinc-200"
                }`}
              >
                <svg aria-hidden="true" width="18" height="8" viewBox="0 0 18 8" className="shrink-0">
                  <line
                    x1="0"
                    y1="4"
                    x2="18"
                    y2="4"
                    stroke={isEmpty ? "#52525B" : isActive ? "#F4F4F5" : "#71717A"}
                    strokeWidth={meta.strokeWidth}
                    strokeDasharray={meta.dashArray}
                  />
                </svg>
                <span>{meta.label}</span>
                {isEmpty ? (
                  <span className="rounded bg-white/[0.05] px-1.5 py-0.5 text-[11px] font-normal text-zinc-400">
                    chưa có dữ liệu
                  </span>
                ) : (
                  <span className="tabular-nums text-zinc-400">({pts.length})</span>
                )}
              </button>
            );
          })}
        </div>

        {/* Unified directional color legend */}
        <div className="flex flex-wrap items-center gap-4 text-xs text-zinc-400">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-emerald-500" />
            Giá tăng
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-red-500" />
            Giá giảm
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-slate-400" />
            Không đổi / Chưa rõ hướng
          </span>
        </div>
      </div>

      {/* Exact Tooltip / Readout Bar */}
      <div className="mt-3 flex min-h-[36px] flex-wrap items-center justify-between gap-2 rounded-lg bg-white/[0.03] px-3.5 py-2 text-xs sm:text-sm">
        {hovered ? (
          <>
            <div className="flex flex-wrap items-center gap-2 text-zinc-300">
              <span className="font-medium text-white">{SERIES_META[hovered.series].label}</span>
              <span className="text-zinc-600">·</span>
              <span className="tabular-nums text-zinc-300">{hovered.dateText}</span>
              {hovered.detailNote && (
                <>
                  <span className="text-zinc-600">·</span>
                  <span className="text-zinc-400">{hovered.detailNote}</span>
                </>
              )}
            </div>
            <div className="flex items-center gap-3 tabular-nums">
              <span className="font-semibold text-white">
                {Math.round(hovered.value).toLocaleString("vi-VN")} {unitCode}
              </span>
              <span
                className={`font-medium ${
                  hovered.direction === "up"
                    ? "text-emerald-400"
                    : hovered.direction === "down"
                      ? "text-red-400"
                      : "text-zinc-400"
                }`}
              >
                {hovered.delta === null
                  ? "Chưa xác định hướng"
                  : hovered.delta === 0
                    ? "0 (Không đổi)"
                    : `${hovered.delta > 0 ? "+" : ""}${Math.round(hovered.delta).toLocaleString("vi-VN")}`}
              </span>
            </div>
          </>
        ) : (
          <span className="text-zinc-400">
            Di chuột vào điểm bất kỳ trên biểu đồ để xem ngày hiệu lực, mức giá chính xác và biến động.
          </span>
        )}
      </div>

      {/* Main Responsive SVG Chart */}
      {!hasVisiblePoints ? (
        <div className="mt-4 rounded-xl bg-white/[0.02] px-4 py-12 text-center text-sm text-zinc-400">
          Hãy bật ít nhất một chuỗi có dữ liệu ở thanh chú giải phía trên để hiển thị biểu đồ.
        </div>
      ) : (
        <div className="mt-3 w-full overflow-x-auto">
          <svg
            viewBox={`0 0 ${width} ${height}`}
            role="img"
            aria-label={`Biểu đồ giá ${productLabel}`}
            className="h-[340px] w-full min-w-[540px] sm:h-[410px]"
            onMouseLeave={() => setHovered(null)}
          >
            {/* Horizontal gridlines & Y-axis labels */}
            {yTicks.map((tick) => {
              const y = yPos(tick);
              return (
                <g key={tick}>
                  <line
                    x1={ml}
                    y1={y}
                    x2={width - mr}
                    y2={y}
                    stroke="rgba(255,255,255,0.06)"
                    strokeDasharray="3 4"
                  />
                  <text
                    x={ml - 12}
                    y={y + 4}
                    textAnchor="end"
                    fontSize="12"
                    fill="#94A3B8"
                    className="tabular-nums"
                  >
                    {Math.round(tick).toLocaleString("vi-VN")}
                  </text>
                </g>
              );
            })}

            {/* X-axis labels */}
            {xTicks.map((tickMs, idx) => {
              const x = xPos(tickMs);
              const anchor = idx === 0 ? "start" : idx === xTicks.length - 1 ? "end" : "middle";
              return (
                <text
                  key={tickMs}
                  x={x}
                  y={height - 12}
                  textAnchor={anchor}
                  fontSize="12"
                  fill="#94A3B8"
                  className="tabular-nums"
                >
                  {formatViAxisDate(tickMs)}
                </text>
              );
            })}

            {/* Vertical separator between official history and future forecast horizon */}
            {chartData.separatorMs !== null && (
              <g>
                <line
                  x1={xPos(chartData.separatorMs)}
                  y1={mt}
                  x2={xPos(chartData.separatorMs)}
                  y2={height - mb}
                  stroke="rgba(255,255,255,0.22)"
                  strokeDasharray="4 4"
                />
                <text
                  x={Math.min(xPos(chartData.separatorMs) + 8, width - mr - 95)}
                  y={mt + 13}
                  fontSize="11"
                  fill="#A1A1AA"
                >
                  Vùng dự báo →
                </text>
              </g>
            )}

            {/* Hover vertical crosshair */}
            {hovered && (
              <line
                x1={xPos(hovered.tsMs)}
                y1={mt}
                x2={xPos(hovered.tsMs)}
                y2={height - mb}
                stroke="rgba(255,255,255,0.2)"
                strokeWidth="1"
              />
            )}

            {/* Render each enabled series with per-segment directional coloring (no gap bridging) */}
            {(["actual", "no_bog", "forecast", "with_bog"] as SeriesKey[]).map((key) => {
              if (!visibleSeries[key]) return null;
              const { points, segments } = chartData.seriesMap[key];
              if (points.length === 0) return null;
              const meta = SERIES_META[key];

              return (
                <g key={key}>
                  {segments.map((seg, i) => (
                    <line
                      key={`${key}-seg-${i}`}
                      x1={xPos(seg.x1Ms)}
                      y1={yPos(seg.y1Val)}
                      x2={xPos(seg.x2Ms)}
                      y2={yPos(seg.y2Val)}
                      stroke={DIRECTION_STROKE[seg.direction]}
                      strokeWidth={meta.strokeWidth}
                      strokeDasharray={meta.dashArray}
                      strokeLinecap="round"
                    />
                  ))}

                  {points.map((pt, i) => {
                    const cx = xPos(pt.tsMs);
                    const cy = yPos(pt.value);
                    const isHovered = hovered === pt;
                    const color = DIRECTION_STROKE[pt.direction];

                    if (key === "actual") {
                      return (
                        <circle
                          key={`${key}-pt-${pt.tsMs}-${i}`}
                          cx={cx}
                          cy={cy}
                          r={isHovered ? 6 : 3.5}
                          fill={color}
                          stroke="#0e1014"
                          strokeWidth="1.5"
                          className="cursor-pointer transition-all"
                          onMouseEnter={() => setHovered(pt)}
                        />
                      );
                    }

                    if (key === "forecast") {
                      const size = isHovered ? 6 : 4.5;
                      return (
                        <polygon
                          key={`${key}-pt-${pt.tsMs}-${i}`}
                          points={`${cx},${cy - size} ${cx + size},${cy} ${cx},${cy + size} ${cx - size},${cy}`}
                          fill={color}
                          stroke="#0e1014"
                          strokeWidth="1.2"
                          className="cursor-pointer"
                          onMouseEnter={() => setHovered(pt)}
                        />
                      );
                    }

                    if (key === "no_bog") {
                      const half = isHovered ? 5 : 3.5;
                      return (
                        <rect
                          key={`${key}-pt-${pt.tsMs}-${i}`}
                          x={cx - half}
                          y={cy - half}
                          width={half * 2}
                          height={half * 2}
                          fill="#0e1014"
                          stroke={color}
                          strokeWidth="1.8"
                          className="cursor-pointer"
                          onMouseEnter={() => setHovered(pt)}
                        />
                      );
                    }

                    return (
                      <circle
                        key={`${key}-pt-${pt.tsMs}-${i}`}
                        cx={cx}
                        cy={cy}
                        r={isHovered ? 6 : 4}
                        fill="#0e1014"
                        stroke={color}
                        strokeWidth="2"
                        className="cursor-pointer"
                        onMouseEnter={() => setHovered(pt)}
                      />
                    );
                  })}
                </g>
              );
            })}
          </svg>
        </div>
      )}
    </div>
  );
}
