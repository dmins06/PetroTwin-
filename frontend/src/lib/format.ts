export const TARGET_PRODUCTS = [
  "gasoline_e10_ron95_iii",
  "gasoline_e5_ron92_ii",
  "diesel_0001s_v",
  "diesel_005s_ii",
] as const;

export const PRODUCT_LABELS: Record<string, string> = {
  gasoline_e10_ron95_iii: "Xăng E10 RON95-III",
  gasoline_e5_ron92_ii: "Xăng E5 RON92-II",
  diesel_0001s_v: "Dầu DO 0,001S-V",
  diesel_005s_ii: "Dầu DO 0,05S-II",
  gasoline_ron95_iii: "Xăng RON95-III",
  kerosene_ko: "Dầu hỏa (KO)",
};

export function formatVnd(value: number | null | undefined, unit = "VND/liter"): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "Chưa khả dụng";
  }
  return `${Math.round(value).toLocaleString("vi-VN")} ${unit}`;
}

export function formatDelta(value: number | null | undefined, unit = "VND/liter"): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  const sign = value > 0 ? "+" : "";
  return `${sign}${Math.round(value).toLocaleString("vi-VN")} ${unit}`;
}

export function formatPct(prob: number | null | undefined): string {
  if (prob === null || prob === undefined || Number.isNaN(prob)) {
    return "N/A";
  }
  return `${(prob * 100).toFixed(2)}%`;
}

export function formatShortTime(ts: string | null | undefined): string {
  if (!ts) return "—";
  return ts.replace("T", " ").slice(0, 19);
}
