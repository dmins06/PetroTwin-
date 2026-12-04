"use client";

import Image from "next/image";
import React from "react";
import { UI_TEXT, type Locale } from "@/lib/i18n";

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

export const NAV_ITEMS: Array<{ id: SectionId; key: keyof (typeof UI_TEXT)["vi"]["nav"] }> = [
  { id: "overview", key: "overview" },
  { id: "forecast", key: "forecast" },
  { id: "xai", key: "xai" },
  { id: "market", key: "market" },
  { id: "history", key: "history" },
  { id: "monitoring", key: "monitoring" },
];

interface TradingSidebarProps {
  section: SectionId;
  onSelect: (id: SectionId) => void;
  readyOk: boolean | null;
  readyStatus?: number;
  packageId: string | null;
  locale: Locale;
}

function NavIcon({ id }: { id: SectionId }) {
  switch (id) {
    case "overview":
      return (
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="h-4 w-4 shrink-0">
          <path
            d="M3 14.5L7.5 10L11 13L17 6.5"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path
            d="M3 17H17"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeOpacity="0.45"
          />
        </svg>
      );
    case "forecast":
      return (
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="h-4 w-4 shrink-0">
          <path
            d="M3 13.5L8 9.5L11.5 12L17 6"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeDasharray="3 2"
          />
          <circle cx="17" cy="6" r="2" fill="currentColor" />
        </svg>
      );
    case "xai":
      return (
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="h-4 w-4 shrink-0">
          <circle cx="10" cy="10" r="7" stroke="currentColor" strokeWidth="1.6" />
          <path
            d="M10 9V13.5M10 6.5H10.01"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
          />
        </svg>
      );
    case "market":
      return (
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="h-4 w-4 shrink-0">
          <path
            d="M4 16V10M8 16V6M12 16V11M16 16V4"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
          />
        </svg>
      );
    case "history":
      return (
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="h-4 w-4 shrink-0">
          <path
            d="M4 6H16M4 10H16M4 14H11"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
          />
        </svg>
      );
    default:
      return (
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="h-4 w-4 shrink-0">
          <path
            d="M3 10H6.5L8.5 5.5L11.5 14.5L13.5 10H17"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
  }
}

export function TradingSidebar({
  section,
  onSelect,
  readyOk,
  readyStatus,
  packageId,
  locale,
}: TradingSidebarProps) {
  const t = UI_TEXT[locale];

  return (
    <aside className="hidden w-60 shrink-0 border-r border-slate-200 bg-white text-slate-800 dark:border-white/[0.08] dark:bg-[#07080a] dark:text-zinc-100 lg:flex lg:flex-col">
      {/* PetroTwin Logo — seamlessly adapts to Light (inverted) & Dark (original) */}
      <div className="border-b border-slate-200 bg-white px-5 py-5 transition-colors dark:border-white/[0.06] dark:bg-black">
        <Image
          src="/petrotwin-logo.jpg"
          alt="PetroTwin"
          width={180}
          height={120}
          priority
          className="mx-auto h-auto w-36 object-contain invert transition dark:invert-0"
        />
      </div>

      <nav aria-label={t.navTitle} className="flex-1 px-3 py-4">
        <ul className="space-y-1">
          {NAV_ITEMS.map((item) => {
            const active = section === item.id;
            return (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => onSelect(item.id)}
                  aria-current={active ? "page" : undefined}
                  className={`flex w-full items-center gap-3 rounded-xl px-3.5 py-2.5 text-left text-sm font-medium transition ${
                    active
                      ? "bg-sky-50 text-sky-700 ring-1 ring-sky-200 dark:bg-white/[0.1] dark:text-white dark:ring-0"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-zinc-400 dark:hover:bg-white/[0.05] dark:hover:text-zinc-100"
                  }`}
                >
                  <NavIcon id={item.id} />
                  <span>{t.nav[item.key]}</span>
                </button>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="border-t border-slate-200 px-4 pb-14 pt-4 text-xs dark:border-white/[0.06] lg:pb-6">
        <div className="flex items-center justify-between gap-2">
          <span className="text-slate-500 dark:text-zinc-400">{t.system}</span>
          <span className="inline-flex items-center gap-1.5 font-medium">
            <span
              className={`h-2 w-2 rounded-full ${
                readyOk === null
                  ? "bg-slate-400"
                  : readyOk
                    ? "bg-emerald-500"
                    : "bg-red-500"
              }`}
            />
            <span
              className={
                readyOk === null
                  ? "text-slate-600 dark:text-zinc-300"
                  : readyOk
                    ? "text-emerald-700 dark:text-emerald-400"
                    : "text-red-600 dark:text-red-400"
              }
            >
              {readyOk === null
                ? t.checking
                : readyOk
                  ? t.ready
                  : `${t.errorPrefix} ${readyStatus ?? ""}`}
            </span>
          </span>
        </div>
        <div className="mt-1.5 truncate font-mono text-xs text-slate-400 dark:text-zinc-500">
          {packageId ?? "petrotwin-m4-v1"}
        </div>
      </div>
    </aside>
  );
}
