"use client";

import React from "react";
import type { LoggedForecastRow, OfficialPricePoint } from "@/lib/types";
import { EmptyPanel } from "./StatePanels";

interface PriceChartProps {
  official: OfficialPricePoint[];
  forecasts: LoggedForecastRow[];
  unitCode: string;
}

export function PriceChart({ official, forecasts, unitCode }: PriceChartProps) {
  if (official.length === 0) {
    return <EmptyPanel message="Chưa có chuỗi giá chính thức lịch sử để vẽ biểu đồ." />;
  }

  const ordered = [...official].sort((a, b) =>
    a.effective_at_local.localeCompare(b.effective_at_local)
  );
  const values = [
    ...ordered.map((d) => d.price_value),
    ...forecasts.map((f) => f.scenario_no_bog),
  ];
  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const pad = Math.max((maxVal - minVal) * 0.1, 200);
  const yMin = minVal - pad;
  const yMax = maxVal + pad;

  const width = 760;
  const height = 260;
  const ml = 68;
  const mr = 20;
  const mt = 18;
  const mb = 34;
  const innerW = width - ml - mr;
  const innerH = height - mt - mb;

  const xPos = (idx: number, total: number) =>
    ml + (total <= 1 ? innerW / 2 : (idx / (total - 1)) * innerW);
  const yPos = (val: number) => mt + ((yMax - val) / (yMax - yMin || 1)) * innerH;

  const linePath = ordered
    .map((pt, i) => `${i === 0 ? "M" : "L"} ${xPos(i, ordered.length).toFixed(1)} ${yPos(pt.price_value).toFixed(1)}`)
    .join(" ");

  const yTicks = 4;
  const ticks = Array.from({ length: yTicks + 1 }, (_, i) => yMin + ((yMax - yMin) * i) / yTicks);

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
        <span className="font-medium text-slate-700">
          Chuỗi giá bán lẻ chính thức ({ordered.length} kỳ gần nhất)
        </span>
        <span>Đơn vị trục tung: {unitCode}</span>
      </div>
      <div className="w-full overflow-x-auto">
        <svg viewBox={`0 0 ${width} ${height}`} className="h-64 w-full min-w-[540px]">
          {ticks.map((t) => {
            const y = yPos(t);
            return (
              <g key={t}>
                <line x1={ml} y1={y} x2={width - mr} y2={y} stroke="#e2e8f0" strokeDasharray="3 3" />
                <text x={ml - 8} y={y + 4} textAnchor="end" fontSize="11" fill="#64748b">
                  {Math.round(t).toLocaleString("vi-VN")}
                </text>
              </g>
            );
          })}
          <path d={linePath} fill="none" stroke="#0284c7" strokeWidth="2.4" />
          {ordered.map((pt, i) => (
            <circle
              key={`${pt.effective_at_local}-${i}`}
              cx={xPos(i, ordered.length)}
              cy={yPos(pt.price_value)}
              r="3"
              fill="#0369a1"
            >
              <title>{`${pt.effective_at_local.slice(0, 10)}: ${Math.round(pt.price_value).toLocaleString("vi-VN")} ${unitCode}`}</title>
            </circle>
          ))}
          <text x={ml} y={height - 8} fontSize="11" fill="#64748b">
            {ordered[0].effective_at_local.slice(0, 10)}
          </text>
          <text x={width - mr} y={height - 8} textAnchor="end" fontSize="11" fill="#64748b">
            {ordered[ordered.length - 1].effective_at_local.slice(0, 10)}
          </text>
        </svg>
      </div>
    </div>
  );
}
