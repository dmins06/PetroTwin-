"use client";

import Image from "next/image";
import React from "react";

export type SectionId =
  | "overview"
  | "market"
  | "forecast"
  | "bog"
  | "xai"
  | "history"
  | "reconciliation"
  | "performance"
  | "monitoring"
  | "data-quality"
  | "health";

export const NAV_ITEMS: Array<{ id: SectionId; code: string; label: string; group: string }> = [
  { id: "overview", code: "01", label: "Overview", group: "MARKETS" },
  { id: "market", code: "02", label: "Market Analysis", group: "MARKETS" },
  { id: "forecast", code: "03", label: "Price Forecast", group: "MARKETS" },
  { id: "history", code: "04", label: "Historical Prices", group: "MARKETS" },
  { id: "bog", code: "05", label: "BOG Analysis", group: "INTELLIGENCE" },
  { id: "xai", code: "06", label: "XAI Explainability", group: "INTELLIGENCE" },
  { id: "reconciliation", code: "07", label: "Reconciliation", group: "OPERATIONS" },
  { id: "performance", code: "08", label: "Model Performance", group: "OPERATIONS" },
  { id: "monitoring", code: "09", label: "MLOps Monitoring", group: "OPERATIONS" },
  { id: "data-quality", code: "10", label: "Data Quality", group: "OPERATIONS" },
  { id: "health", code: "11", label: "System Health", group: "OPERATIONS" },
];

interface TradingSidebarProps {
  section: SectionId;
  onSelect: (id: SectionId) => void;
  readyOk: boolean | null;
  readyStatus?: number;
  packageId: string | null;
}

export function TradingSidebar({
  section,
  onSelect,
  readyOk,
  readyStatus,
  packageId,
}: TradingSidebarProps) {
  return (
    <aside className="hidden w-60 shrink-0 border-r border-[#262626] bg-[#050505] text-white lg:flex lg:flex-col">
      {/* Approved PetroTwin Monochrome Logo on Pure Black */}
      <div className="border-b border-[#262626] bg-black px-4 py-4 text-center">
        <Image
          src="/petrotwin-logo.jpg"
          alt="PetroTwin"
          width={180}
          height={120}
          priority
          className="mx-auto h-auto w-40 object-contain"
        />
        <div className="mt-1 font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
          Energy Market Terminal
        </div>
      </div>

      <nav aria-label="Primary terminal navigation" className="flex-1 space-y-5 overflow-y-auto px-2.5 py-4">
        {["MARKETS", "INTELLIGENCE", "OPERATIONS"].map((group) => (
          <div key={group}>
            <div className="px-2.5 font-mono text-[10px] font-semibold uppercase tracking-widest text-[#71717A]">
              {group}
            </div>
            <ul className="mt-1.5 space-y-0.5">
              {NAV_ITEMS.filter((item) => item.group === group).map((item) => {
                const active = section === item.id;
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => onSelect(item.id)}
                      className={`flex w-full items-center gap-2.5 px-2.5 py-1.5 text-left text-xs transition ${
                        active
                          ? "border-l-2 border-white bg-[#151515] font-medium text-white"
                          : "border-l-2 border-transparent text-[#A1A1AA] hover:bg-[#101010] hover:text-white"
                      }`}
                    >
                      <span className="font-mono text-[10px] text-[#71717A]">{item.code}</span>
                      <span>{item.label}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>

      <div className="border-t border-[#262626] bg-[#080808] px-4 py-3 font-mono text-[11px]">
        <div className="flex items-center justify-between">
          <span className="text-[#71717A]">READINESS</span>
          <span
            className={
              readyOk === null
                ? "text-[#A1A1AA]"
                : readyOk
                  ? "text-emerald-400"
                  : "text-red-400"
            }
          >
            {readyOk === null ? "CHECKING" : readyOk ? "ONLINE 200" : `OFFLINE ${readyStatus ?? ""}`}
          </span>
        </div>
        <div className="mt-1 truncate text-[10px] text-[#71717A]">
          PKG: {packageId ?? "petrotwin-m4-v1"}
        </div>
      </div>
    </aside>
  );
}
