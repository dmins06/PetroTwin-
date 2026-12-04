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

export const NAV_ITEMS: Array<{ id: SectionId; label: string }> = [
  { id: "overview", label: "Tổng quan" },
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
    <aside className="hidden w-56 shrink-0 border-r border-white/[0.08] bg-[#07080a] text-zinc-100 lg:flex lg:flex-col">
      {/* Approved PetroTwin Monochrome Logo on Pure Black */}
      <div className="bg-black px-5 py-6">
        <Image
          src="/petrotwin-logo.jpg"
          alt="PetroTwin"
          width={180}
          height={120}
          priority
          className="mx-auto h-auto w-36 object-contain"
        />
      </div>

      <nav aria-label="Điều hướng chính" className="flex-1 px-3 py-5">
        <ul className="space-y-1">
          {NAV_ITEMS.map((item) => {
            const active = section === item.id;
            return (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => onSelect(item.id)}
                  aria-current={active ? "page" : undefined}
                  className={`flex w-full items-center gap-3 rounded-lg px-3.5 py-2.5 text-left text-sm font-medium transition ${
                    active
                      ? "bg-white/[0.09] text-white"
                      : "text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-100"
                  }`}
                >
                  <svg
                    aria-hidden="true"
                    viewBox="0 0 20 20"
                    fill="none"
                    className="h-4 w-4 shrink-0"
                  >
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
                  <span>{item.label}</span>
                </button>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="border-t border-white/[0.06] px-4 py-4 text-xs">
        <div className="flex items-center justify-between gap-2">
          <span className="text-zinc-400">Hệ thống</span>
          <span className="inline-flex items-center gap-1.5 font-medium">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                readyOk === null
                  ? "bg-zinc-400"
                  : readyOk
                    ? "bg-emerald-400"
                    : "bg-red-400"
              }`}
            />
            <span
              className={
                readyOk === null
                  ? "text-zinc-300"
                  : readyOk
                    ? "text-emerald-400"
                    : "text-red-400"
              }
            >
              {readyOk === null
                ? "Đang kiểm tra"
                : readyOk
                  ? "Sẵn sàng"
                  : `Lỗi ${readyStatus ?? ""}`}
            </span>
          </span>
        </div>
        <div className="mt-1.5 truncate font-mono text-xs text-zinc-500">
          {packageId ?? "petrotwin-m4-v1"}
        </div>
      </div>
    </aside>
  );
}
