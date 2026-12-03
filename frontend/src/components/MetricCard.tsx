"use client";

import React from "react";

interface MetricCardProps {
  label: string;
  value: string;
  sublabel?: string;
  delta?: string;
  deltaTone?: "positive" | "negative" | "neutral";
  badge?: string;
}

export function MetricCard({
  label,
  value,
  sublabel,
  delta,
  deltaTone = "neutral",
  badge,
}: MetricCardProps) {
  const deltaClass =
    deltaTone === "positive"
      ? "text-emerald-400"
      : deltaTone === "negative"
        ? "text-red-400"
        : "text-[#A1A1AA]";

  return (
    <div className="border border-[#262626] bg-[#101010] p-3.5">
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[10px] font-medium uppercase tracking-wider text-[#A1A1AA]">
          {label}
        </span>
        {badge && (
          <span className="border border-[#262626] bg-[#151515] px-1.5 py-0.5 font-mono text-[10px] uppercase text-[#A1A1AA]">
            {badge}
          </span>
        )}
      </div>
      <div className="mt-1.5 font-mono text-xl font-semibold tabular-nums tracking-tight text-white">
        {value}
      </div>
      {(delta || sublabel) && (
        <div className="mt-1 flex flex-wrap items-center justify-between gap-1 text-[11px]">
          {delta && <span className={`font-mono tabular-nums ${deltaClass}`}>{delta}</span>}
          {sublabel && <span className="text-[#71717A]">{sublabel}</span>}
        </div>
      )}
    </div>
  );
}
