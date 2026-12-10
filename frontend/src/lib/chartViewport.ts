import type { ProductForecastItem } from "./types";

export type TimeRangePreset = "1M" | "3M" | "6M" | "1Y" | "ALL";

export interface ViewportWindow {
  startMs: number;
  endMs: number;
}

export const DAY_MS = 24 * 60 * 60 * 1000;
export const MIN_ZOOM_SPAN_MS = 7 * DAY_MS;

export const PRESET_DAYS: Record<Exclude<TimeRangePreset, "ALL">, number> = {
  "1M": 30,
  "3M": 90,
  "6M": 180,
  "1Y": 365,
};

export const TIME_RANGE_PRESETS: TimeRangePreset[] = ["1M", "3M", "6M", "1Y", "ALL"];

/**
 * Compute initial viewport window for a time-range preset anchored to the latest timestamp.
 */
export function computePresetViewport(
  fullMinTs: number,
  fullMaxTs: number,
  preset: TimeRangePreset
): ViewportWindow {
  const safeMax = Number.isFinite(fullMaxTs) ? fullMaxTs : Date.now();
  const safeMin = Number.isFinite(fullMinTs) ? Math.min(fullMinTs, safeMax) : safeMax - DAY_MS;
  const fullSpan = Math.max(safeMax - safeMin, DAY_MS);

  if (preset === "ALL") {
    return { startMs: safeMin, endMs: safeMin + fullSpan };
  }

  const desiredSpan = PRESET_DAYS[preset] * DAY_MS;
  if (desiredSpan >= fullSpan) {
    return { startMs: safeMin, endMs: safeMin + fullSpan };
  }

  const startMs = Math.max(safeMin, safeMax - desiredSpan);
  return { startMs, endMs: safeMax };
}

/**
 * Pan viewport horizontally by pixel delta.
 * Dragging right (deltaPx > 0) reveals older historical data to the left;
 * dragging left (deltaPx < 0) moves forward toward latest observations & forecast.
 */
export function panViewport(
  current: ViewportWindow,
  deltaPx: number,
  plotWidthPx: number,
  fullMinTs: number,
  fullMaxTs: number
): ViewportWindow {
  const safeWidth = Math.max(plotWidthPx, 1);
  const fullSpan = Math.max(fullMaxTs - fullMinTs, DAY_MS);
  const curSpan = Math.min(Math.max(current.endMs - current.startMs, MIN_ZOOM_SPAN_MS), fullSpan);

  // Drag right (+deltaPx) -> shift window backward in time (-dt)
  const dt = -(deltaPx / safeWidth) * curSpan;
  let nextStart = current.startMs + dt;
  let nextEnd = nextStart + curSpan;

  if (nextStart < fullMinTs) {
    nextStart = fullMinTs;
    nextEnd = Math.min(fullMaxTs, nextStart + curSpan);
  }
  if (nextEnd > fullMaxTs) {
    nextEnd = fullMaxTs;
    nextStart = Math.max(fullMinTs, nextEnd - curSpan);
  }

  return { startMs: nextStart, endMs: nextEnd };
}

/**
 * Zoom viewport horizontally around an anchor ratio [0..1].
 * factor < 1 zooms in (narrower time window); factor > 1 zooms out (wider time window).
 */
export function zoomViewport(
  current: ViewportWindow,
  factor: number,
  anchorRatio: number,
  fullMinTs: number,
  fullMaxTs: number,
  minSpanMs: number = MIN_ZOOM_SPAN_MS
): ViewportWindow {
  const fullSpan = Math.max(fullMaxTs - fullMinTs, DAY_MS);
  const curSpan = Math.max(current.endMs - current.startMs, DAY_MS);
  const clampedFactor = Math.min(Math.max(factor, 0.2), 5);
  const clampedAnchor = Math.min(Math.max(anchorRatio, 0), 1);

  const effectiveMinSpan = Math.min(minSpanMs, fullSpan);
  const nextSpan = Math.min(Math.max(curSpan * clampedFactor, effectiveMinSpan), fullSpan);

  const anchorTs = current.startMs + curSpan * clampedAnchor;
  let nextStart = anchorTs - nextSpan * clampedAnchor;
  let nextEnd = nextStart + nextSpan;

  if (nextStart < fullMinTs) {
    nextStart = fullMinTs;
    nextEnd = Math.min(fullMaxTs, nextStart + nextSpan);
  }
  if (nextEnd > fullMaxTs) {
    nextEnd = fullMaxTs;
    nextStart = Math.max(fullMinTs, nextEnd - nextSpan);
  }

  return { startMs: nextStart, endMs: nextEnd };
}

export interface GasolineOrderingCheck {
  valid: boolean;
  e5Price: number | null;
  e10Price: number | null;
  errorMessage: string | null;
}

/**
 * Strictly verify E5 RON 92 < E10 RON 95 on forecast payloads without silently mutating values.
 */
export function validateGasolineForecastOrdering(
  forecasts: ProductForecastItem[] | null | undefined
): GasolineOrderingCheck {
  if (!forecasts || forecasts.length === 0) {
    return { valid: true, e5Price: null, e10Price: null, errorMessage: null };
  }
  const e5 = forecasts.find((f) => f.product_id === "gasoline_e5_ron92_ii");
  const e10 = forecasts.find((f) => f.product_id === "gasoline_e10_ron95_iii");
  if (!e5 || !e10) {
    return {
      valid: true,
      e5Price: e5?.scenario_no_bog.predicted_price ?? null,
      e10Price: e10?.scenario_no_bog.predicted_price ?? null,
      errorMessage: null,
    };
  }
  const e5Price = e5.scenario_no_bog.predicted_price;
  const e10Price = e10.scenario_no_bog.predicted_price;
  if (Number.isFinite(e5Price) && Number.isFinite(e10Price) && e5Price >= e10Price) {
    return {
      valid: false,
      e5Price,
      e10Price,
      errorMessage: `Ràng buộc giá xăng bị vi phạm: E5 RON 92-II (${Math.round(e5Price).toLocaleString("vi-VN")} VND) >= E10 RON 95-III (${Math.round(e10Price).toLocaleString("vi-VN")} VND).`,
    };
  }
  return { valid: true, e5Price, e10Price, errorMessage: null };
}
