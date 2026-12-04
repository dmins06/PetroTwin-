"use client";

import React from "react";
import { Q_LABELS } from "@/lib/format";
import type { ExplanationResult } from "@/lib/types";
import { EmptyPanel } from "./StatePanels";

const GROUP_LABELS: Record<string, string> = {
  brent_and_combined: "Brent Crude & Brent-VND",
  exchange_rate: "USD/VND Exchange Rate",
  domestic_price_history: "Domestic Price History (Lag/Rolling)",
};

export function XaiPanel({
  explanation,
  unitCode,
}: {
  explanation: ExplanationResult | null | undefined;
  unitCode: string;
}) {
  if (!explanation) {
    return (
      <EmptyPanel message="Run a live forecast or select a logged historical forecast to inspect XAI explanations (Q1–Q6)." />
    );
  }

  const contribEntries = Object.entries(explanation.contributions_vnd ?? {});
  const maxAbs = Math.max(
    1,
    ...contribEntries.map(([, val]) => Math.abs(val))
  );

  return (
    <div className="space-y-4">
      {explanation.status === "unavailable" && (
        <div
          role="status"
          className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-900 dark:border-amber-800/70 dark:bg-[#151108] dark:text-amber-200"
        >
          <span className="font-mono font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-400">
            TREESHAP UNAVAILABLE:
          </span>{" "}
          {explanation.unavailable_reason ?? "SHAP attributions unavailable for this event."} No
          synthetic SHAP values are fabricated.
        </div>
      )}

      {explanation.status === "available" && contribEntries.length > 0 && (
        <div className="grid gap-4 lg:grid-cols-2">
          {/* Horizontal Contribution Bar Chart */}
          <div className="border border-[#262626] bg-[#101010] p-4">
            <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
              SHAP GROUP ATTRIBUTION ({unitCode}) · NON-CAUSAL
            </div>
            <div className="mt-3 space-y-3">
              {contribEntries.map(([group, val]) => {
                const widthPct = Math.min(100, (Math.abs(val) / maxAbs) * 100);
                const isPos = val >= 0;
                return (
                  <div key={group} className="space-y-1">
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-[#D4D4D8]">{GROUP_LABELS[group] ?? group}</span>
                      <span
                        className={`font-mono tabular-nums ${
                          isPos ? "text-red-400" : "text-emerald-400"
                        }`}
                      >
                        {isPos ? "+" : ""}
                        {val.toFixed(2)} {unitCode}
                      </span>
                    </div>
                    <div className="h-2 w-full bg-[#1a1a1a]">
                      <div
                        className={`h-2 ${isPos ? "bg-red-500/80" : "bg-emerald-500/80"}`}
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
            {explanation.base_value !== null && (
              <div className="mt-3 border-t border-[#262626] pt-2 font-mono text-[11px] text-[#71717A]">
                Base Value: {Math.round(explanation.base_value).toLocaleString("vi-VN")} {unitCode} ·
                Explainer: {explanation.explainer_model}
              </div>
            )}
          </div>

          {/* Top Features Table */}
          <div className="border border-[#262626] bg-[#101010] p-4">
            <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
              TOP FEATURE CONTRIBUTIONS (TREESHAP)
            </div>
            {explanation.top_features.length === 0 ? (
              <p className="mt-3 text-xs text-[#71717A]">No feature-level attributions available.</p>
            ) : (
              <div className="mt-2 overflow-x-auto">
                <table className="min-w-full divide-y divide-[#262626] text-left text-xs">
                  <thead className="font-mono text-[10px] uppercase text-[#71717A]">
                    <tr>
                      <th className="py-2 pr-3">Feature</th>
                      <th className="py-2 pr-3">Group</th>
                      <th className="py-2 pr-3">Direction</th>
                      <th className="py-2 text-right">Magnitude</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1a1a1a]">
                    {explanation.top_features.map((feat) => {
                      const isPos = feat.shap_value >= 0;
                      return (
                        <tr key={feat.feature_name}>
                          <td className="py-1.5 pr-3 font-mono text-[11px] text-white">
                            {feat.feature_name}
                          </td>
                          <td className="py-1.5 pr-3 text-[11px] text-[#A1A1AA]">
                            {feat.feature_group}
                          </td>
                          <td className="py-1.5 pr-3 font-mono text-[11px]">
                            <span className={isPos ? "text-red-400" : "text-emerald-400"}>
                              {isPos ? "UP (+)" : "DOWN (-)"}
                            </span>
                          </td>
                          <td className="py-1.5 text-right font-mono text-[11px] tabular-nums text-white">
                            {isPos ? "+" : ""}
                            {feat.shap_value.toFixed(2)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Unified Q1-Q6 Section */}
      <div className="border border-[#262626] bg-[#101010] p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#262626] pb-2.5">
          <div>
            <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
              AUTOMATED EXPLANATION · CAUSAL_INTERPRETATION = FALSE
            </div>
            <h3 className="mt-0.5 text-sm font-semibold text-white">
              Unified Q1–Q6 Decision Intelligence
            </h3>
          </div>
          <span className="border border-[#262626] bg-[#151515] px-2 py-0.5 font-mono text-[10px] text-[#A1A1AA]">
            {explanation.specification_status?.t33_completion_status ?? "DONE_WITH_SUPPLEMENTARY_Q6"}
          </span>
        </div>
        <div className="mt-3 space-y-2">
          {Object.entries(Q_LABELS).map(([qKey, qTitle]) => (
            <details
              key={qKey}
              open={qKey === "q6_reliability_and_limitations" || qKey === "q4_bog_usage_reason"}
              className="border border-[#262626] bg-[#080808] p-3"
            >
              <summary className="cursor-pointer font-mono text-xs font-medium text-white">
                {qTitle}
              </summary>
              <p className="mt-2 text-xs leading-relaxed text-[#A1A1AA]">
                {explanation.answers?.[qKey] ?? "No explanation text returned by backend."}
              </p>
            </details>
          ))}
        </div>
      </div>
    </div>
  );
}
