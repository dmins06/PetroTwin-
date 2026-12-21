"use client";

import Image from "next/image";
import React, { useEffect } from "react";
import { UI_TEXT, type Locale } from "@/lib/i18n";

export type SectionId =
  | "overview"
  | "market"
  | "forecast"
  | "bog"
  | "history"
  | "reconciliation"
  | "performance"
  | "monitoring"
  | "data-quality"
  | "health";

export const NAV_ITEMS: Array<{ id: SectionId; key: keyof (typeof UI_TEXT)["vi"]["nav"] }> = [
  { id: "overview", key: "overview" },
  { id: "forecast", key: "forecast" },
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
  collapsed?: boolean;
  onToggleCollapse?: () => void;
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
}

function NavIcon({ id, active }: { id: SectionId; active: boolean }) {
  const cls = `h-[18px] w-[18px] shrink-0 transition-colors ${
    active
      ? "text-sky-600 dark:text-[#60A5FA]"
      : "text-slate-400 group-hover:text-slate-700 dark:text-[#848E9C] dark:group-hover:text-[#EAECEF]"
  }`;

  switch (id) {
    case "overview":
      return (
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className={cls}>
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
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className={cls}>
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
    case "market":
      return (
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className={cls}>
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
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className={cls}>
          <path
            d="M4 6H16M4 10H16M4 14H11"
            stroke="currentColor"
            strokeWidth="1.65"
            strokeLinecap="round"
          />
        </svg>
      );
    default:
      return (
        <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className={cls}>
          <path
            d="M3 10H6.5L8.5 5.5L11.5 14.5L13.5 10H17"
            stroke="currentColor"
            strokeWidth="1.65"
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
  collapsed = false,
  onToggleCollapse,
  mobileOpen = false,
  onCloseMobile,
}: TradingSidebarProps) {
  const t = UI_TEXT[locale];

  useEffect(() => {
    if (!mobileOpen || !onCloseMobile) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onCloseMobile();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen, onCloseMobile]);

  const handleSelect = (id: SectionId) => {
    onSelect(id);
    if (onCloseMobile) onCloseMobile();
  };

  const renderNavItems = (isCollapsed: boolean) => (
    <nav aria-label={t.navTitle} className="flex-1 overflow-y-auto px-2.5 py-3">
      <ul className="space-y-1">
        {NAV_ITEMS.map((item) => {
          const active = section === item.id;
          const label = t.nav[item.key];
          return (
            <li key={item.id}>
              <button
                type="button"
                onClick={() => handleSelect(item.id)}
                aria-current={active ? "page" : undefined}
                title={isCollapsed ? label : undefined}
                className={`group relative flex w-full items-center rounded-lg py-2.5 text-left text-sm transition focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-500 ${
                  isCollapsed ? "justify-center px-2" : "gap-3 pl-3.5 pr-3"
                } ${
                  active
                    ? "bg-sky-50 font-semibold text-sky-700 dark:bg-[#3B82F6]/15 dark:text-white"
                    : "font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-[#848E9C] dark:hover:bg-[#161A22] dark:hover:text-[#EAECEF]"
                }`}
              >
                {active && (
                  <span
                    aria-hidden="true"
                    className="absolute inset-y-1.5 left-0 w-1 rounded-r bg-sky-600 dark:bg-[#3B82F6]"
                  />
                )}
                <NavIcon id={item.id} active={active} />
                {!isCollapsed && <span className="truncate">{label}</span>}
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );

  const renderStatusFooter = (isCollapsed: boolean) => (
    <div className="border-t border-slate-200 px-3 py-3 text-xs dark:border-[#1E232D]">
      {isCollapsed ? (
        <div
          className="flex justify-center"
          title={`${t.system}: ${readyOk ? t.ready : t.checking}`}
        >
          <span
            className={`h-2.5 w-2.5 rounded-full ${
              readyOk === null
                ? "bg-slate-400"
                : readyOk
                  ? "bg-emerald-500"
                  : "bg-red-500"
            }`}
          />
        </div>
      ) : (
        <>
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-slate-500 dark:text-[#848E9C]">
              {t.system}
            </span>
            <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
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
                    ? "text-slate-600 dark:text-[#B7BDC6]"
                    : readyOk
                      ? "text-emerald-700 dark:text-[#00C087]"
                      : "text-red-600 dark:text-[#F6465D]"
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
          <div className="mt-1 truncate font-mono text-[11px] text-slate-400 dark:text-[#5E6673]">
            {packageId ?? "petrotwin-m4-v1"}
          </div>
        </>
      )}
    </div>
  );

  return (
    <>
      {/* Desktop Collapsible Sidebar (236px expanded, 68px icon rail) */}
      <aside
        aria-label={t.navTitle}
        data-collapsed={collapsed ? "true" : "false"}
        className={`hidden shrink-0 border-r border-slate-200 bg-white text-slate-800 transition-[width] duration-200 dark:border-[#1E232D] dark:bg-[#0B0D10] dark:text-[#EAECEF] lg:sticky lg:top-0 lg:flex lg:h-screen lg:flex-col ${
          collapsed ? "w-[68px]" : "w-[236px]"
        }`}
      >
        {/* Compact Logo Header + Collapse Toggle */}
        <div
          className={`flex h-14 items-center border-b border-slate-200 px-3 dark:border-[#1E232D] ${
            collapsed ? "justify-center" : "justify-between"
          }`}
        >
          {!collapsed && (
            <div className="flex items-center gap-2 overflow-hidden">
              <Image
                src="/petrotwin-logo.jpg"
                alt="PetroTwin"
                width={96}
                height={40}
                priority
                className="h-8 w-auto object-contain invert transition dark:invert-0"
              />
            </div>
          )}
          {onToggleCollapse && (
            <button
              type="button"
              onClick={onToggleCollapse}
              aria-label={
                collapsed
                  ? locale === "en"
                    ? "Expand sidebar"
                    : "Mở rộng thanh điều hướng"
                  : locale === "en"
                    ? "Collapse sidebar"
                    : "Thu gọn thanh điều hướng"
              }
              aria-expanded={!collapsed}
              className="rounded-md border border-slate-200 p-1.5 text-slate-500 transition hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-500 dark:border-[#1E232D] dark:text-[#848E9C] dark:hover:bg-[#161A22] dark:hover:text-white"
            >
              <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="h-4 w-4">
                <path
                  d={collapsed ? "M8 5L13 10L8 15" : "M12 5L7 10L12 15"}
                  stroke="currentColor"
                  strokeWidth="1.75"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>
          )}
        </div>

        {renderNavItems(collapsed)}
        {renderStatusFooter(collapsed)}
      </aside>

      {/* Mobile Left Drawer */}
      {mobileOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={t.navTitle}
          className="fixed inset-0 z-50 flex lg:hidden"
        >
          <div
            aria-hidden="true"
            onClick={onCloseMobile}
            className="fixed inset-0 bg-black/60 backdrop-blur-[1px]"
          />
          <aside className="relative z-10 flex h-full w-[250px] max-w-[82vw] flex-col border-r border-slate-200 bg-white text-slate-800 shadow-xl dark:border-[#1E232D] dark:bg-[#0B0D10] dark:text-[#EAECEF]">
            <div className="flex h-14 items-center justify-between border-b border-slate-200 px-3.5 dark:border-[#1E232D]">
              <Image
                src="/petrotwin-logo.jpg"
                alt="PetroTwin"
                width={96}
                height={40}
                className="h-8 w-auto object-contain invert dark:invert-0"
              />
              <button
                type="button"
                onClick={onCloseMobile}
                aria-label={locale === "en" ? "Close navigation" : "Đóng menu"}
                className="rounded-md border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:border-[#1E232D] dark:text-[#848E9C] dark:hover:bg-[#161A22] dark:hover:text-white"
              >
                <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="h-4 w-4">
                  <path
                    d="M5 5L15 15M15 5L5 15"
                    stroke="currentColor"
                    strokeWidth="1.75"
                    strokeLinecap="round"
                  />
                </svg>
              </button>
            </div>
            {renderNavItems(false)}
            {renderStatusFooter(false)}
          </aside>
        </div>
      )}
    </>
  );
}
