"use client";

import React from "react";

export function LoadingPanel({ label = "Loading live data from PetroTwin API..." }: { label?: string }) {
  return (
    <div
      role="status"
      className="flex items-center gap-3 border border-[#262626] bg-[#101010] px-5 py-4 text-xs text-[#A1A1AA]"
    >
      <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-[#262626] border-t-white" />
      <span className="font-mono">{label}</span>
    </div>
  );
}

export function ErrorPanel({
  title = "API CONNECTION ERROR",
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="border border-red-900/80 bg-[#150a0a] px-4 py-3.5 text-xs text-red-200"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="font-mono text-[11px] font-semibold uppercase tracking-wider text-red-400">
            {title}
          </div>
          <p className="mt-1 text-xs text-red-200">{message}</p>
          <p className="mt-1.5 text-[11px] text-[#A1A1AA]">
            No fabricated or fallback market values are displayed when the backend API is unreachable.
          </p>
        </div>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="border border-red-700 bg-red-950/60 px-3 py-1 font-mono text-[11px] font-medium uppercase tracking-wider text-red-200 hover:bg-red-900/60"
          >
            Retry
          </button>
        )}
      </div>
    </div>
  );
}

export function EmptyPanel({ message }: { message: string }) {
  return (
    <div className="border border-dashed border-[#262626] bg-[#101010] px-5 py-6 text-center text-xs text-[#71717A]">
      {message}
    </div>
  );
}

export function FallbackBanner({ reason }: { reason: string | null }) {
  return (
    <div
      role="status"
      className="mt-2.5 border border-amber-800/70 bg-[#171208] px-3 py-2 text-[11px] text-amber-200"
    >
      <span className="font-mono font-semibold uppercase tracking-wider text-amber-400">
        FALLBACK ACTIVE (naive_persistence):
      </span>{" "}
      Full SARIMAX fit unavailable for this product (reason:{" "}
      <code className="border border-amber-900/80 bg-black px-1 py-0.5 font-mono text-amber-300">
        {reason ?? "unspecified"}
      </code>
      ).
    </div>
  );
}

export function StaleDataBanner({
  sources,
}: {
  sources: Record<string, { age_days?: number | null; stale: boolean }>;
}) {
  const staleEntries = Object.entries(sources).filter(([, v]) => v.stale);
  if (staleEntries.length === 0) return null;
  return (
    <div
      role="status"
      className="flex flex-wrap items-center justify-between gap-2 border border-amber-800/70 bg-[#151108] px-4 py-2 text-[11px] text-amber-200"
    >
      <div>
        <span className="font-mono font-semibold uppercase tracking-wider text-amber-400">
          STALE MARKET DATA:
        </span>{" "}
        {staleEntries
          .map(([k, v]) => `${k.toUpperCase()} (+${v.age_days ?? "?"}d)`)
          .join("  |  ")}
      </div>
      <span className="font-mono text-[10px] uppercase tracking-wider text-[#A1A1AA]">
        Do not treat stale inputs as real-time quotes
      </span>
    </div>
  );
}
