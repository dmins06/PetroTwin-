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
      ? "text-emerald-600 dark:text-emerald-400"
      : deltaTone === "negative"
        ? "text-red-600 dark:text-red-400"
        : "text-slate-500 dark:text-zinc-400";

  return (
    <div className="glass-panel rounded-2xl p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[10px] font-medium uppercase tracking-wider text-slate-500 dark:text-zinc-400">
          {label}
        </span>
        {badge && (
          <span className="rounded-full border border-slate-200/80 bg-white/60 px-2 py-0.5 font-mono text-[10px] uppercase text-slate-600 dark:border-white/10 dark:bg-white/[0.06] dark:text-zinc-300">
            {badge}
          </span>
        )}
      </div>
      <div className="mt-1.5 font-mono text-xl font-semibold tabular-nums tracking-tight text-slate-900 dark:text-white">
        {value}
      </div>
      {(delta || sublabel) && (
        <div className="mt-1 flex flex-wrap items-center justify-between gap-1 text-[11px]">
          {delta && <span className={`font-mono tabular-nums ${deltaClass}`}>{delta}</span>}
          {sublabel && <span className="text-slate-500 dark:text-zinc-400">{sublabel}</span>}
        </div>
      )}
    </div>
  );
}
