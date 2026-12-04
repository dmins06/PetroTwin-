"use client";

import React from "react";
import type { Locale } from "@/lib/i18n";

export function LoadingPanel({
  label = "Đang tải dữ liệu từ PetroTwin API...",
}: {
  label?: string;
}) {
  return (
    <div
      role="status"
      className="flex items-center gap-3 rounded-xl border border-slate-200 bg-white px-5 py-4 text-sm text-slate-700 shadow-sm dark:border-white/[0.08] dark:bg-[#0e1014] dark:text-zinc-300 dark:shadow-none"
    >
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-slate-900 dark:border-white/15 dark:border-t-white" />
      <span>{label}</span>
    </div>
  );
}

export function ErrorPanel({
  title = "Lỗi kết nối dữ liệu",
  message,
  onRetry,
  retryLabel = "Thử lại",
  locale = "vi",
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
  locale?: Locale;
}) {
  return (
    <div
      role="alert"
      className="rounded-xl border border-red-300 bg-red-50 px-4 py-3.5 text-sm text-red-900 dark:border-red-500/30 dark:bg-red-950/25 dark:text-red-100"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="font-semibold text-red-700 dark:text-red-400">{title}</div>
          <p className="mt-1 text-sm text-red-800 dark:text-red-100/90">{message}</p>
          <p className="mt-1 text-xs text-red-700/80 dark:text-zinc-400">
            {locale === "en"
              ? "The system never fabricates prices or serves unverified fallback quotes when the API is unreachable."
              : "Hệ thống không tự tạo giá giả hoặc hiển thị dữ liệu cũ khi nguồn dữ liệu gặp sự cố."}
          </p>
        </div>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="rounded-lg border border-red-300 bg-white px-3 py-1.5 text-xs font-medium text-red-700 transition hover:bg-red-100 dark:border-red-500/40 dark:bg-red-950/50 dark:text-red-200 dark:hover:bg-red-900/50"
          >
            {retryLabel}
          </button>
        )}
      </div>
    </div>
  );
}

export function EmptyPanel({ message }: { message: string }) {
  return (
    <div className="rounded-xl border border-dashed border-slate-300 bg-white px-5 py-8 text-center text-sm text-slate-500 dark:border-white/[0.1] dark:bg-[#0e1014] dark:text-zinc-400">
      {message}
    </div>
  );
}

export function FallbackBanner({ reason }: { reason: string | null }) {
  return (
    <div
      role="status"
      className="mt-2.5 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-500/30 dark:bg-amber-950/25 dark:text-amber-200"
    >
      <span className="font-semibold text-amber-700 dark:text-amber-400">
        Fallback mode (naive_persistence):
      </span>{" "}
      <code className="rounded bg-amber-100 px-1.5 py-0.5 font-mono text-amber-900 dark:bg-black/60 dark:text-amber-300">
        {reason ?? "unknown"}
      </code>
    </div>
  );
}

export function StaleDataBanner({
  sources,
  locale = "vi",
}: {
  sources: Record<string, { age_days?: number | null; stale: boolean }>;
  locale?: Locale;
}) {
  const staleEntries = Object.entries(sources).filter(([, v]) => v.stale);
  if (staleEntries.length === 0) return null;
  return (
    <div
      role="status"
      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-300 bg-amber-50 px-4 py-2.5 text-xs text-amber-900 dark:border-amber-500/25 dark:bg-amber-950/20 dark:text-amber-200"
    >
      <div>
        <span className="font-semibold text-amber-700 dark:text-amber-400">
          {locale === "en" ? "Stale data notice:" : "Cảnh báo dữ liệu cũ:"}
        </span>{" "}
        {staleEntries
          .map(
            ([k, v]) =>
              `${k.toUpperCase()} (+${v.age_days ?? "?"} ${locale === "en" ? "days" : "ngày"})`
          )
          .join(" · ")}
      </div>
      <span className="text-amber-800/80 dark:text-zinc-400">
        {locale === "en"
          ? "Do not interpret stale feeds as real-time market quotes"
          : "Không sử dụng dữ liệu quá hạn như báo giá thời gian thực"}
      </span>
    </div>
  );
}
