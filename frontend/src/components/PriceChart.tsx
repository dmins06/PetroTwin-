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

interface ChartPoint {
  tsMs: number;
  label: string;
  value: number;
  series: "actual" | "no_bog" | "with_bog";
}

type RangeKey = "15" | "30" | "40" | "all";

export function PriceChart({
  official,
  forecasts,
  liveForecast,
  unitCode,
  productLabel,
}: PriceChartProps) {
  const [range, setRange] = useState<RangeKey>("30");
  const [showActual, setShowActual] = useState(true);
  const [showNoBog, setShowNoBog] = useState(true);
  const [showWithBog, setShowWithBog] = useState(true);
  const [hovered, setHovered] = useState<ChartPoint | null>(null);

  const { actualPts, noBogPts, withBogPts, separatorMs } = useMemo(() => {
    const sortedActual = [...official]
      .filter((d) => Number.isFinite(d.price_value))
      .sort((a, b) => a.effective_at_local.localeCompare(b.effective_at_local));

    const slicedActual =
      range === "all" ? sortedActual : sortedActual.slice(-Number(range));

    const actualSeries: ChartPoint[] = [];
    for (const pt of slicedActual) {
      const ms = Date.parse(pt.effective_at_local);
      if (!Number.isFinite(ms)) continue;
      actualSeries.push({
        tsMs: ms,
        label: pt.effective_at_local.slice(0, 16).replace("T", " "),
        value: pt.price_value,
        series: "actual",
      });
    }

    const minActualMs = actualSeries.length > 0 ? actualSeries[0].tsMs : -Infinity;
    const maxActualMs =
      actualSeries.length > 0 ? actualSeries[actualSeries.length - 1].tsMs : null;

    const noBogSeries: ChartPoint[] = [];
    const withBogSeries: ChartPoint[] = [];

    const sortedLogged = [...forecasts].sort((a, b) =>
      a.forecasted_at_utc.localeCompare(b.forecasted_at_utc)
    );
    for (const row of sortedLogged) {
      const tsStr = row.target_effective_at_local || row.forecasted_at_utc;
      const ms = Date.parse(tsStr);
      if (!Number.isFinite(ms) || ms < minActualMs) continue;
      if (Number.isFinite(row.scenario_no_bog)) {
        noBogSeries.push({
          tsMs: ms,
          label: `${tsStr.slice(0, 16).replace("T", " ")} (${row.model_version})`,
          value: row.scenario_no_bog,
          series: "no_bog",
        });
      }
      if (row.scenario_with_bog !== null && Number.isFinite(row.scenario_with_bog)) {
        withBogSeries.push({
          tsMs: ms,
          label: `${tsStr.slice(0, 16).replace("T", " ")} (With-BOG)`,
          value: row.scenario_with_bog,
          series: "with_bog",
        });
      }
    }

    if (liveForecast) {
      const liveMs = Date.parse(liveForecast.target_effective_at_local);
      if (Number.isFinite(liveMs)) {
        noBogSeries.push({
          tsMs: liveMs,
          label: `${liveForecast.target_effective_at_local.slice(0, 16).replace("T", " ")} (Live No-BOG)`,
          value: liveForecast.scenario_no_bog.predicted_price,
          series: "no_bog",
        });
        if (
          liveForecast.scenario_with_bog.available &&
          liveForecast.scenario_with_bog.predicted_price !== null
        ) {
          withBogSeries.push({
            tsMs: liveMs,
            label: `${liveForecast.target_effective_at_local.slice(0, 16).replace("T", " ")} (Live With-BOG)`,
            value: liveForecast.scenario_with_bog.predicted_price,
            series: "with_bog",
          });
        }
      }
    }

    noBogSeries.sort((a, b) => a.tsMs - b.tsMs);
    withBogSeries.sort((a, b) => a.tsMs - b.tsMs);

    const hasFutureForecast =
      maxActualMs !== null &&
      (noBogSeries.some((p) => p.tsMs > maxActualMs) ||
        withBogSeries.some((p) => p.tsMs > maxActualMs));

    return {
      actualPts: actualSeries,
      noBogPts: noBogSeries,
      withBogPts: withBogSeries,
      separatorMs: hasFutureForecast ? maxActualMs : null,
    };
  }, [official, forecasts, liveForecast, range]);

  const visiblePoints = [
    ...(showActual ? actualPts : []),
    ...(showNoBog ? noBogPts : []),
    ...(showWithBog ? withBogPts : []),
  ];

  if (actualPts.length === 0 && noBogPts.length === 0) {
    return (
      <EmptyPanel message="No official historical prices or continuous forecasts available for this product." />
    );
  }

  const allTs = visiblePoints.map((p) => p.tsMs);
  const allVals = visiblePoints.map((p) => p.value);
  const minTs = Math.min(...allTs);
  const maxTs = Math.max(...allTs);
  const tsSpan = Math.max(maxTs - minTs, 86400000);

  const minVal = Math.min(...allVals);
  const maxVal = Math.max(...allVals);
  const pad = Math.max((maxVal - minVal) * 0.12, 250);
  const yMin = minVal - pad;
  const yMax = maxVal + pad;

  const width = 920;
  const height = 340;
  const ml = 76;
  const mr = 24;
  const mt = 24;
  const mb = 38;
  const innerW = width - ml - mr;
  const innerH = height - mt - mb;

  const xPos = (ms: number) => ml + ((ms - minTs) / tsSpan) * innerW;
  const yPos = (val: number) => mt + ((yMax - val) / (yMax - yMin || 1)) * innerH;

  const toPath = (pts: ChartPoint[]) =>
    pts
      .map((pt, i) => `${i === 0 ? "M" : "L"} ${xPos(pt.tsMs).toFixed(1)} ${yPos(pt.value).toFixed(1)}`)
      .join(" ");

  const yTicks = Array.from({ length: 5 }, (_, i) => yMin + ((yMax - yMin) * i) / 4);

  return (
    <div className="border border-[#262626] bg-[#101010] p-4">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#262626] pb-3">
        <div>
          <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
            CONTINUOUS PRICE TERMINAL · {unitCode}
          </div>
          <h3 className="mt-0.5 text-sm font-semibold text-white">{productLabel}</h3>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[11px]">
          <div className="flex items-center border border-[#262626] bg-[#080808]">
            {(["15", "30", "40", "all"] as RangeKey[]).map((rk) => (
              <button
                key={rk}
                type="button"
                onClick={() => setRange(rk)}
                className={`px-2.5 py-1 font-mono uppercase transition ${
                  range === rk
                    ? "bg-white font-semibold text-black"
                    : "text-[#A1A1AA] hover:text-white"
                }`}
              >
                {rk === "all" ? "ALL" : `${rk}P`}
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
            <button
              type="button"
              onClick={() => setShowActual((v) => !v)}
              className={`flex items-center gap-1.5 border px-2 py-1 ${
                showActual ? "border-white text-white" : "border-[#262626] text-[#71717A]"
              }`}
            >
              <span className="inline-block h-0.5 w-3 bg-white" />
              Actual ({actualPts.length})
            </button>
            <button
              type="button"
              onClick={() => setShowNoBog((v) => !v)}
              className={`flex items-center gap-1.5 border px-2 py-1 ${
                showNoBog ? "border-[#A1A1AA] text-[#A1A1AA]" : "border-[#262626] text-[#71717A]"
              }`}
            >
              <span className="inline-block h-0.5 w-3 border-t border-dashed border-[#A1A1AA]" />
              No-BOG ({noBogPts.length})
            </button>
            <button
              type="button"
              onClick={() => setShowWithBog((v) => !v)}
              className={`flex items-center gap-1.5 border px-2 py-1 ${
                showWithBog ? "border-emerald-500/80 text-emerald-400" : "border-[#262626] text-[#71717A]"
              }`}
            >
              <span className="inline-block h-0.5 w-3 border-t border-dotted border-emerald-400" />
              With-BOG ({withBogPts.length})
            </button>
          </div>
        </div>
      </div>

      {/* Live Hover Readout Strip */}
      <div className="flex min-h-[28px] items-center justify-between border-b border-[#1c1c1c] bg-[#080808] px-3 py-1 font-mono text-[11px]">
        {hovered ? (
          <>
            <span className="text-[#A1A1AA]">
              {hovered.series === "actual"
                ? "OFFICIAL ACTUAL"
                : hovered.series === "no_bog"
                  ? "NO-BOG FORECAST"
                  : "WITH-BOG SCENARIO"}{" "}
              · {hovered.label}
            </span>
            <span className="font-semibold tabular-nums text-white">
              {Math.round(hovered.value).toLocaleString("vi-VN")} {unitCode}
            </span>
          </>
        ) : (
          <span className="text-[#71717A]">
            Hover over any point to inspect exact timestamp and price. Historical and forecast series are never falsely bridged across gaps.
          </span>
        )}
      </div>

      <div className="mt-2 w-full overflow-x-auto">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="h-[320px] w-full min-w-[600px]"
          onMouseLeave={() => setHovered(null)}
        >
          {/* Horizontal grid & Y axis */}
          {yTicks.map((t) => {
            const y = yPos(t);
            return (
              <g key={t}>
                <line x1={ml} y1={y} x2={width - mr} y2={y} stroke="#1f1f1f" strokeDasharray="2 3" />
                <text
                  x={ml - 10}
                  y={y + 4}
                  textAnchor="end"
                  fontSize="10"
                  fontFamily="monospace"
                  fill="#71717A"
                >
                  {Math.round(t).toLocaleString("vi-VN")}
                </text>
              </g>
            );
          })}

          {/* Historical | Forecast Separator */}
          {separatorMs !== null && (
            <g>
              <line
                x1={xPos(separatorMs)}
                y1={mt}
                x2={xPos(separatorMs)}
                y2={height - mb}
                stroke="#52525b"
                strokeDasharray="4 4"
              />
              <text
                x={xPos(separatorMs) + 6}
                y={mt + 11}
                fontSize="9"
                fontFamily="monospace"
                fill="#A1A1AA"
              >
                FORECAST HORIZON →
              </text>
            </g>
          )}

          {/* Historical Official Actuals — Solid White */}
          {showActual && actualPts.length > 1 && (
            <path d={toPath(actualPts)} fill="none" stroke="#FFFFFF" strokeWidth="2" />
          )}
          {showActual &&
            actualPts.map((pt, i) => (
              <circle
                key={`a-${pt.tsMs}-${i}`}
                cx={xPos(pt.tsMs)}
                cy={yPos(pt.value)}
                r={hovered === pt ? 5 : 3}
                fill="#FFFFFF"
                className="cursor-pointer"
                onMouseEnter={() => setHovered(pt)}
              />
            ))}

          {/* Continuous No-BOG Forecast — Dashed Neutral Gray */}
          {showNoBog && noBogPts.length > 1 && (
            <path
              d={toPath(noBogPts)}
              fill="none"
              stroke="#A1A1AA"
              strokeWidth="1.8"
              strokeDasharray="5 3"
            />
          )}
          {showNoBog &&
            noBogPts.map((pt, i) => (
              <rect
                key={`n-${pt.tsMs}-${i}`}
                x={xPos(pt.tsMs) - 3.5}
                y={yPos(pt.value) - 3.5}
                width="7"
                height="7"
                fill="#050505"
                stroke="#D4D4D8"
                strokeWidth="1.5"
                className="cursor-pointer"
                onMouseEnter={() => setHovered(pt)}
              />
            ))}

          {/* Continuous With-BOG Scenario (only when genuinely available) — Dotted Restrained Green */}
          {showWithBog && withBogPts.length > 1 && (
            <path
              d={toPath(withBogPts)}
              fill="none"
              stroke="#4ade80"
              strokeWidth="1.6"
              strokeDasharray="2 3"
            />
          )}
          {showWithBog &&
            withBogPts.map((pt, i) => (
              <circle
                key={`w-${pt.tsMs}-${i}`}
                cx={xPos(pt.tsMs)}
                cy={yPos(pt.value)}
                r={hovered === pt ? 5 : 3.5}
                fill="#050505"
                stroke="#4ade80"
                strokeWidth="1.5"
                className="cursor-pointer"
                onMouseEnter={() => setHovered(pt)}
              />
            ))}

          {/* X-axis start/end dates */}
          <text x={ml} y={height - 10} fontSize="10" fontFamily="monospace" fill="#71717A">
            {new Date(minTs).toISOString().slice(0, 10)}
          </text>
          <text
            x={width - mr}
            y={height - 10}
            textAnchor="end"
            fontSize="10"
            fontFamily="monospace"
            fill="#71717A"
          >
            {new Date(maxTs).toISOString().slice(0, 10)}
          </text>
        </svg>
      </div>
    </div>
  );
}
