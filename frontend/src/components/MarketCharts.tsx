"use client";

import React, { useMemo, useState } from "react";
import type { LoggedForecastRow, OfficialPricePoint } from "@/lib/types";
import { EmptyPanel } from "./StatePanels";

interface MarketPoint {
  tsMs: number;
  label: string;
  value: number;
}

function SimpleMarketLineChart({
  title,
  unit,
  points,
  formatVal,
  strokeColor,
}: {
  title: string;
  unit: string;
  points: MarketPoint[];
  formatVal: (v: number) => string;
  strokeColor: string;
}) {
  const [hovered, setHovered] = useState<MarketPoint | null>(null);

  if (points.length === 0) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-[#1E232D] dark:bg-[#101319]">
        <div className="mb-2 font-mono text-[11px] font-semibold uppercase tracking-wider text-slate-900 dark:text-white">
          {title}
        </div>
        <EmptyPanel message={`No historical ${title} observations exposed for the selected series.`} />
      </div>
    );
  }

  const minTs = points[0].tsMs;
  const maxTs = points[points.length - 1].tsMs;
  const tsSpan = Math.max(maxTs - minTs, 86400000);
  const vals = points.map((p) => p.value);
  const minVal = Math.min(...vals);
  const maxVal = Math.max(...vals);
  const pad = Math.max((maxVal - minVal) * 0.12, minVal * 0.01 || 1);
  const yMin = minVal - pad;
  const yMax = maxVal + pad;

  const width = 460;
  const height = 210;
  const ml = 62;
  const mr = 14;
  const mt = 14;
  const mb = 28;
  const innerW = width - ml - mr;
  const innerH = height - mt - mb;

  const xPos = (ms: number) => ml + ((ms - minTs) / tsSpan) * innerW;
  const yPos = (val: number) => mt + ((yMax - val) / (yMax - yMin || 1)) * innerH;
  const path = points
    .map((p, i) => `${i === 0 ? "M" : "L"} ${xPos(p.tsMs).toFixed(1)} ${yPos(p.value).toFixed(1)}`)
    .join(" ");

  const ticks = Array.from({ length: 4 }, (_, i) => yMin + ((yMax - yMin) * i) / 3);
  const latest = points[points.length - 1];

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-[#1E232D] dark:bg-[#101319]">
      <div className="flex items-baseline justify-between gap-2 border-b border-slate-200/80 pb-2 dark:border-[#1E232D]">
        <div>
          <div className="font-mono text-[10px] uppercase tracking-widest text-slate-500 dark:text-[#848E9C]">{unit}</div>
          <h4 className="text-xs font-semibold text-slate-900 dark:text-white">{title}</h4>
        </div>
        <div className="font-mono text-xs tabular-nums text-slate-900 dark:text-white">
          {hovered ? `${hovered.label.slice(0, 10)}: ${formatVal(hovered.value)}` : `Latest: ${formatVal(latest.value)}`}
        </div>
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="mt-2 h-48 w-full"
        onMouseLeave={() => setHovered(null)}
      >
        {ticks.map((t) => {
          const y = yPos(t);
          return (
            <g key={t}>
              <line x1={ml} y1={y} x2={width - mr} y2={y} stroke="rgba(148,163,184,0.28)" strokeDasharray="2 3" />
              <text x={ml - 6} y={y + 3} textAnchor="end" fontSize="9" fontFamily="monospace" fill="#64748B">
                {formatVal(t)}
              </text>
            </g>
          );
        })}
        {points.length > 1 && <path d={path} fill="none" stroke={strokeColor} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />}
        {points.map((pt, i) => (
          <circle
            key={`${pt.tsMs}-${i}`}
            cx={xPos(pt.tsMs)}
            cy={yPos(pt.value)}
            r={hovered === pt ? 5 : 2.8}
            fill={strokeColor}
            className="cursor-pointer"
            onMouseEnter={() => setHovered(pt)}
          />
        ))}
        <text x={ml} y={height - 6} fontSize="9" fontFamily="monospace" fill="#71717A">
          {new Date(minTs).toISOString().slice(0, 10)}
        </text>
        <text x={width - mr} y={height - 6} textAnchor="end" fontSize="9" fontFamily="monospace" fill="#71717A">
          {new Date(maxTs).toISOString().slice(0, 10)}
        </text>
      </svg>
    </div>
  );
}

export function MarketCharts({
  official,
  forecasts,
}: {
  official: OfficialPricePoint[];
  forecasts: LoggedForecastRow[];
}) {
  const { brentPoints, fxPoints } = useMemo(() => {
    const brentMap = new Map<number, MarketPoint>();
    const fxMap = new Map<number, MarketPoint>();

    for (const row of official) {
      const ms = Date.parse(row.effective_at_local);
      if (!Number.isFinite(ms)) continue;
      if (row.brent_usd_per_barrel !== null && Number.isFinite(row.brent_usd_per_barrel)) {
        brentMap.set(ms, { tsMs: ms, label: row.effective_at_local, value: row.brent_usd_per_barrel });
      }
      if (row.usd_vnd_rate !== null && Number.isFinite(row.usd_vnd_rate)) {
        fxMap.set(ms, { tsMs: ms, label: row.effective_at_local, value: row.usd_vnd_rate });
      }
    }
    for (const row of forecasts) {
      const ms = Date.parse(row.forecasted_at_utc);
      if (!Number.isFinite(ms)) continue;
      if (row.brent_usd_per_barrel != null && Number.isFinite(row.brent_usd_per_barrel)) {
        brentMap.set(ms, { tsMs: ms, label: row.forecasted_at_utc, value: row.brent_usd_per_barrel });
      }
      if (row.usd_vnd_rate != null && Number.isFinite(row.usd_vnd_rate)) {
        fxMap.set(ms, { tsMs: ms, label: row.forecasted_at_utc, value: row.usd_vnd_rate });
      }
    }
    return {
      brentPoints: [...brentMap.values()].sort((a, b) => a.tsMs - b.tsMs),
      fxPoints: [...fxMap.values()].sort((a, b) => a.tsMs - b.tsMs),
    };
  }, [official, forecasts]);

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <SimpleMarketLineChart
        title="Brent Crude Oil (EIA / FRED)"
        unit="USD / BARREL"
        points={brentPoints}
        formatVal={(v) => v.toFixed(2)}
        strokeColor="#D97706"
      />
      <SimpleMarketLineChart
        title="USD / VND Exchange Rate (SBV · Algolab)"
        unit="VND / USD"
        points={fxPoints}
        formatVal={(v) => Math.round(v).toLocaleString("vi-VN")}
        strokeColor="#0284C7"
      />
    </div>
  );
}
