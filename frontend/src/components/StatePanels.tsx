"use client";

import React from "react";

export function LoadingPanel({ label = "Đang tải dữ liệu từ PetroTwin API..." }: { label?: string }) {
  return (
    <div
      role="status"
      className="flex items-center gap-3 rounded-xl border border-white/[0.08] bg-[#0e1014] px-5 py-4 text-sm text-zinc-300"
    >
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/15 border-t-white" />
      <span>{label}</span>
    </div>
  );
}

export function ErrorPanel({
  title = "Lỗi kết nối dữ liệu",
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
      className="rounded-xl border border-red-500/30 bg-red-950/25 px-4 py-3.5 text-sm text-red-100"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="font-semibold text-red-400">{title}</div>
          <p className="mt-1 text-sm text-red-100/90">{message}</p>
          <p className="mt-1 text-xs text-zinc-400">
            Hệ thống không tự tạo giá giả hoặc hiển thị dữ liệu cũ khi nguồn dữ liệu gặp sự cố.
          </p>
        </div>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="rounded-lg border border-red-500/40 bg-red-950/50 px-3 py-1.5 text-xs font-medium text-red-200 transition hover:bg-red-900/50"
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
    <div className="rounded-xl border border-dashed border-white/[0.1] bg-[#0e1014] px-5 py-8 text-center text-sm text-zinc-400">
      {message}
    </div>
  );
}

export function FallbackBanner({ reason }: { reason: string | null }) {
  return (
    <div
      role="status"
      className="mt-2.5 rounded-lg border border-amber-500/30 bg-amber-950/25 px-3 py-2 text-xs text-amber-200"
    >
      <span className="font-semibold text-amber-400">Chế độ dự phòng (naive_persistence):</span>{" "}
      Không thể chạy SARIMAX đầy đủ cho mặt hàng này (lý do:{" "}
      <code className="rounded bg-black/60 px-1.5 py-0.5 font-mono text-amber-300">
        {reason ?? "không xác định"}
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
      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/25 bg-amber-950/20 px-4 py-2.5 text-xs text-amber-200"
    >
      <div>
        <span className="font-semibold text-amber-400">Cảnh báo dữ liệu cũ:</span>{" "}
        {staleEntries
          .map(([k, v]) => `${k.toUpperCase()} (+${v.age_days ?? "?"} ngày)`)
          .join(" · ")}
      </div>
      <span className="text-zinc-400">
        Không sử dụng dữ liệu quá hạn như báo giá thời gian thực
      </span>
    </div>
  );
}
