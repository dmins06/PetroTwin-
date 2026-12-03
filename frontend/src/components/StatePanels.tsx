"use client";

import React from "react";

export function LoadingPanel({ label = "Đang tải dữ liệu từ PetroTwin API..." }: { label?: string }) {
  return (
    <div
      role="status"
      className="flex items-center gap-3 rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600 shadow-sm"
    >
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-sky-600" />
      <span>{label}</span>
    </div>
  );
}

export function ErrorPanel({
  title = "Không thể kết nối tới PetroTwin Backend API",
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
      className="rounded-xl border border-rose-200 bg-rose-50 p-5 text-rose-900 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold">{title}</h3>
          <p className="mt-1 text-sm text-rose-800">{message}</p>
          <p className="mt-2 text-xs text-rose-700">
            Hệ thống không hiển thị dữ liệu giả khi backend gặp lỗi.
          </p>
        </div>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="rounded-lg bg-rose-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-rose-800"
          >
            Thử lại
          </button>
        )}
      </div>
    </div>
  );
}

export function EmptyPanel({ message }: { message: string }) {
  return (
    <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50 p-6 text-center text-sm text-slate-600">
      {message}
    </div>
  );
}

export function FallbackBanner({ reason }: { reason: string | null }) {
  return (
    <div
      role="status"
      className="mt-3 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-950"
    >
      <span className="font-semibold">Cảnh báo Fallback (naive_persistence):</span>{" "}
      Mặt hàng này không sử dụng dự báo SARIMAX đầy đủ (lý do:{" "}
      <code className="rounded bg-amber-100 px-1 py-0.5 font-mono">
        {reason ?? "unspecified"}
      </code>
      ).
    </div>
  );
}

export function StaleDataBanner({ sources }: { sources: Record<string, { age_days?: number | null; stale: boolean }> }) {
  const staleEntries = Object.entries(sources).filter(([, v]) => v.stale);
  if (staleEntries.length === 0) return null;
  return (
    <div
      role="status"
      className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-950"
    >
      <span className="font-semibold">Dữ liệu thị trường đang trễ hạn (Stale Data):</span>{" "}
      {staleEntries
        .map(([k, v]) => `${k.toUpperCase()} (${v.age_days ?? "?"} ngày)`)
        .join(" · ")}
    </div>
  );
}
