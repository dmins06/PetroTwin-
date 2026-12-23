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
      className="glass-panel flex items-center gap-3 rounded-2xl px-5 py-4 text-sm text-slate-700 dark:text-zinc-200"
    >
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-sky-600 dark:border-white/20 dark:border-t-sky-400" />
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
      className="rounded-2xl border border-red-300/70 bg-red-50/75 px-5 py-4 text-sm text-red-900 shadow-sm backdrop-blur-md dark:border-red-400/25 dark:bg-red-950/35 dark:text-red-100"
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
            className="rounded-full border border-red-300/80 bg-white/75 px-3.5 py-1.5 text-xs font-medium text-red-700 transition hover:bg-red-100/90 dark:border-red-400/35 dark:bg-red-900/40 dark:text-red-200 dark:hover:bg-red-900/65"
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
    <div className="glass-panel rounded-2xl border-dashed px-5 py-8 text-center text-sm text-slate-600 dark:text-zinc-400">
      {message}
    </div>
  );
}

export function FallbackBanner({ reason }: { reason: string | null }) {
  return (
    <div
      role="status"
      className="mt-2.5 rounded-xl border border-amber-300/70 bg-amber-50/70 px-3.5 py-2 text-xs text-amber-900 backdrop-blur-md dark:border-amber-400/25 dark:bg-amber-950/30 dark:text-amber-200"
    >
      <span className="font-semibold text-amber-700 dark:text-amber-400">
        Fallback mode (naive_persistence):
      </span>{" "}
      <code className="rounded-md bg-amber-100/90 px-1.5 py-0.5 font-mono text-amber-900 dark:bg-black/40 dark:text-amber-300">
        {reason ?? "unknown"}
      </code>
    </div>
  );
}
