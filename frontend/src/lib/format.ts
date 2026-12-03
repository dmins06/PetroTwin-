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

export const Q_LABELS: Record<string, string> = {
  q1_brent_impact: "Q1 · Tác động giá dầu Brent quốc tế",
  q2_usd_vnd_impact: "Q2 · Tác động tỷ giá USD/VND",
  q3_historical_price_impact: "Q3 · Tác động lịch sử giá trong nước",
  q4_bog_usage_reason: "Q4 · Khả năng & tín hiệu sử dụng Quỹ BOG",
  q5_scenario_difference: "Q5 · Chênh lệch Kịch bản 1 vs Kịch bản 2",
  q6_reliability_and_limitations: "Q6 · Độ tin cậy đầu vào, Fallback & Giới hạn (Supplementary)",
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
