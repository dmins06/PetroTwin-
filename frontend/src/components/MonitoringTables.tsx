"use client";

import React from "react";
import { PRODUCT_LABELS } from "@/lib/format";
import type { HealthResponse, MonitoringMetricsResponse, ReadyResponse, StatusResponse } from "@/lib/types";
import { EmptyPanel } from "./StatePanels";
import { MetricCard } from "./MetricCard";

function fmtNum(v: unknown, digits = 2): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  return v.toFixed(digits);
}

function MetricGroupTable({
  title,
  rows,
  keyFormatter,
}: {
  title: string;
  rows: Record<string, Record<string, number | null>> | undefined;
  keyFormatter?: (k: string) => string;
}) {
  const entries = Object.entries(rows ?? {});
  return (
    <div className="border border-[#262626] bg-[#101010] p-4">
      <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">{title}</div>
      {entries.length === 0 ? (
        <div className="mt-3">
          <EmptyPanel message="No reconciled live forecast records available yet for this breakdown." />
        </div>
      ) : (
        <div className="mt-2 overflow-x-auto">
          <table className="min-w-full divide-y divide-[#262626] text-left text-xs">
            <thead className="font-mono text-[10px] uppercase text-[#71717A]">
              <tr>
                <th className="py-2 pr-4">Segment</th>
                <th className="py-2 pr-4 text-right">Count</th>
                <th className="py-2 pr-4 text-right">MAE (VND)</th>
                <th className="py-2 pr-4 text-right">RMSE (VND)</th>
                <th className="py-2 pr-4 text-right">MAPE (%)</th>
                <th className="py-2 text-right">Dir. Acc</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1a1a1a] font-mono text-[11px] tabular-nums">
              {entries.map(([key, m]) => (
                <tr key={key} className="hover:bg-[#151515]">
                  <td className="py-2 pr-4 font-sans text-xs text-white">
                    {keyFormatter ? keyFormatter(key) : key}
                  </td>
                  <td className="py-2 pr-4 text-right text-[#A1A1AA]">{m.count ?? "—"}</td>
                  <td className="py-2 pr-4 text-right text-white">{fmtNum(m.mae)}</td>
                  <td className="py-2 pr-4 text-right text-white">{fmtNum(m.rmse)}</td>
                  <td className="py-2 pr-4 text-right text-[#A1A1AA]">{fmtNum(m.mape)}</td>
                  <td className="py-2 text-right text-[#A1A1AA]">
                    {typeof m.directional_accuracy === "number"
                      ? `${(m.directional_accuracy * 100).toFixed(1)}%`
                      : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function ModelPerformanceView({ metrics }: { metrics: MonitoringMetricsResponse | null }) {
  const live = metrics?.live_monitoring;
  const overall = live?.overall ?? {};
  const t42Rows = metrics?.independent_audit_t42?.price_metrics ?? [];

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <MetricCard label="Live Reconciled MAE" value={fmtNum(overall.mae)} sublabel="VND/liter" />
        <MetricCard label="Live Reconciled RMSE" value={fmtNum(overall.rmse)} sublabel="VND/liter" />
        <MetricCard label="Live Reconciled MAPE" value={fmtNum(overall.mape)} sublabel="%" />
        <MetricCard
          label="Reconciled Count"
          value={String(overall.count ?? 0)}
          sublabel="Matched forecasts"
        />
      </div>

      <MetricGroupTable
        title="LIVE METRICS · BY PRODUCT"
        rows={live?.by_product}
        keyFormatter={(k) => PRODUCT_LABELS[k] ?? k}
      />

      <div className="grid gap-4 lg:grid-cols-2">
        <MetricGroupTable title="LIVE METRICS · BY MODEL VERSION" rows={live?.by_model_version} />
        <MetricGroupTable title="LIVE METRICS · BY HORIZON" rows={live?.by_horizon} />
      </div>

      {/* T42 Independent Benchmark Reconciliation Table */}
      <div className="border border-[#262626] bg-[#101010] p-4">
        <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
          T42 INDEPENDENT BENCHMARK RECONCILIATION (OOF PRE-2026)
        </div>
        {t42Rows.length === 0 ? (
          <div className="mt-3">
            <EmptyPanel message="No T42 benchmark reconciliation rows returned." />
          </div>
        ) : (
          <div className="mt-2 overflow-x-auto">
            <table className="min-w-full divide-y divide-[#262626] text-left text-xs">
              <thead className="font-mono text-[10px] uppercase text-[#71717A]">
                <tr>
                  <th className="py-2 pr-3">Mode</th>
                  <th className="py-2 pr-3">Model</th>
                  <th className="py-2 pr-3 text-right">Reported MAE</th>
                  <th className="py-2 pr-3 text-right">Independent MAE</th>
                  <th className="py-2 pr-3 text-right">Reported RMSE</th>
                  <th className="py-2 text-right">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1a1a] font-mono text-[11px] tabular-nums">
                {t42Rows.slice(0, 12).map((row, idx) => (
                  <tr key={idx} className="hover:bg-[#151515]">
                    <td className="py-1.5 pr-3 text-[#A1A1AA]">{String(row.validation_mode ?? "—")}</td>
                    <td className="py-1.5 pr-3 text-white">{String(row.model_name ?? "—")}</td>
                    <td className="py-1.5 pr-3 text-right text-white">{fmtNum(row.reported_mae)}</td>
                    <td className="py-1.5 pr-3 text-right text-white">{fmtNum(row.independent_mae)}</td>
                    <td className="py-1.5 pr-3 text-right text-[#A1A1AA]">{fmtNum(row.reported_rmse)}</td>
                    <td className="py-1.5 text-right text-emerald-400">
                      {String(row.status ?? "MATCH")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

export function MLOpsMonitoringView({
  statusData,
  metrics,
}: {
  statusData: StatusResponse | null;
  metrics: MonitoringMetricsResponse | null;
}) {
  const t42 = (metrics?.independent_audit_t42?.summary ?? {}) as Record<string, unknown>;
  const policy = (statusData?.retrain_policy ?? {}) as Record<string, unknown>;
  const logSummary = statusData?.forecast_log_summary ?? {};
  const alerts = statusData?.alerts ?? [];

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <MetricCard
          label="T42 Audit Status"
          value={String(t42.overall_status ?? "—")}
          sublabel="Independent verification"
        />
        <MetricCard
          label="Forecast Log Total"
          value={String(logSummary.total ?? 0)}
          sublabel={`Pending: ${logSummary.pending_actual ?? 0} · Reconciled: ${logSummary.reconciled ?? 0}`}
        />
        <MetricCard
          label="Auto Retrain Policy"
          value={String(policy.auto_retrain_on_new_data ?? false).toUpperCase()}
          sublabel="Human approval required"
        />
        <MetricCard label="Active Alerts" value={String(alerts.length)} sublabel="Monitoring warnings" />
      </div>

      <div className="border border-[#262626] bg-[#101010] p-4">
        <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
          ACTIVE MONITORING ALERTS & WARNINGS
        </div>
        {alerts.length === 0 ? (
          <p className="mt-2 text-xs text-emerald-400">No active monitoring alerts.</p>
        ) : (
          <div className="mt-2 divide-y divide-[#1a1a1a]">
            {alerts.map((alert, i) => (
              <div key={i} className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs">
                <span className="font-mono text-amber-400">{String(alert.code ?? alert.type ?? "ALERT")}</span>
                <span className="text-[#D4D4D8]">{String(alert.message ?? JSON.stringify(alert))}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export function SystemHealthView({
  health,
  readyInfo,
  statusData,
}: {
  health: HealthResponse | null;
  readyInfo: { ok: boolean; status: number; body: ReadyResponse } | null;
  statusData: StatusResponse | null;
}) {
  const rows: Array<[string, string]> = [
    ["Service", health?.service ?? "petrotwin-api"],
    ["Health Status", health?.status ?? "—"],
    ["Readiness HTTP", readyInfo ? `${readyInfo.status} (${readyInfo.body.status})` : "—"],
    ["Readiness Reason", readyInfo?.body.reason ?? "Ready (package + DB verified)"],
    ["Model Package", `${health?.package_id ?? "—"} (${health?.package_version ?? "—"})`],
    ["Primary Model", health?.primary_model_version ?? "—"],
    ["Backup Model", health?.backup_model_version ?? "—"],
    ["Dataset Run ID", health?.dataset_run_id ?? "—"],
    ["Any Data Stale", String(health?.any_data_stale ?? "—")],
    ["Last Checked (UTC)", health?.checked_at_utc ?? "—"],
    ["Registry Load Error", statusData?.load_error ?? "None"],
  ];

  return (
    <div className="border border-[#262626] bg-[#101010] p-4">
      <div className="font-mono text-[10px] uppercase tracking-widest text-[#71717A]">
        SYSTEM HEALTH (/health) & READINESS (/ready)
      </div>
      <div className="mt-3 divide-y divide-[#1a1a1a] text-xs">
        {rows.map(([k, v]) => (
          <div key={k} className="grid grid-cols-1 gap-1 py-2 sm:grid-cols-3">
            <span className="font-mono text-[11px] uppercase text-[#71717A]">{k}</span>
            <span className="font-mono text-white sm:col-span-2">{v}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
