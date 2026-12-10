import type { TimeRangePreset } from "./chartViewport";
import type { Locale } from "./i18n";
import type { LoggedForecastRow, OfficialPricePoint, ProductForecastItem } from "./types";

export type ChartSeriesKey = "actual" | "forecast";
export type ChartRangeKey = TimeRangePreset | "7d" | "30d" | "90d" | "all";

export interface ChartPoint {
  tsMs: number;
  dateText: string;
  detailNote?: string;
  modelVersion?: string;
  forecastedAtText?: string;
  pairedActualValue?: number | null;
  pairedForecastValue?: number | null;
  value: number;
  delta: number | null;
  series: ChartSeriesKey;
  isLive?: boolean;
  isLatestForecast?: boolean;
}

export interface ChartSegment {
  x1Ms: number;
  y1Val: number;
  x2Ms: number;
  y2Val: number;
  isBridge?: boolean;
}

export interface ChartSeriesBundle {
  actual: { points: ChartPoint[]; segments: ChartSegment[] };
  forecast: { points: ChartPoint[]; segments: ChartSegment[] };
  separatorMs: number | null;
  hasForecastHistory: boolean;
}

const DAY_MS = 24 * 60 * 60 * 1000;
const MAX_SEGMENT_GAP_MS = 90 * DAY_MS;

const RANGE_DAYS: Record<Exclude<ChartRangeKey, "all" | "ALL">, number> = {
  "7d": 7,
  "30d": 30,
  "90d": 90,
  "1M": 30,
  "3M": 90,
  "6M": 180,
  "1Y": 365,
};

export function formatChartDateTime(tsStr: string, locale: Locale): string {
  const ms = Date.parse(tsStr);
  if (!Number.isFinite(ms)) return tsStr;
  const d = new Date(ms);
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yyyy = d.getFullYear();
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return locale === "en" ? `${yyyy}-${mm}-${dd} ${hh}:${mi}` : `${dd}/${mm}/${yyyy} ${hh}:${mi}`;
}

export function formatChartAxisDate(ms: number, locale: Locale): string {
  const d = new Date(ms);
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yy = String(d.getFullYear()).slice(-2);
  return locale === "en" ? `${mm}/${dd}/${yy}` : `${dd}/${mm}/${yy}`;
}

interface RawPoint {
  tsMs: number;
  forecastedAtMs: number;
  dateText: string;
  detailNote?: string;
  modelVersion?: string;
  forecastedAtText?: string;
  actualPriceHint?: number | null;
  value: number;
  isLive?: boolean;
}

function compileSeries(
  rawPoints: RawPoint[],
  series: ChartSeriesKey,
  bridgeAnchor: { tsMs: number; value: number } | null
): { points: ChartPoint[]; segments: ChartSegment[] } {
  // Sort chronologically ascending; for identical target timestamps, sort by forecastedAtMs
  // ascending so the newest persisted forecast wins during deduplication.
  const sorted = [...rawPoints].sort((a, b) => {
    if (a.tsMs !== b.tsMs) return a.tsMs - b.tsMs;
    return a.forecastedAtMs - b.forecastedAtMs;
  });

  const deduped: RawPoint[] = [];
  for (const pt of sorted) {
    if (deduped.length > 0 && deduped[deduped.length - 1].tsMs === pt.tsMs) {
      deduped[deduped.length - 1] = pt;
    } else {
      deduped.push(pt);
    }
  }

  const points: ChartPoint[] = [];
  const segments: ChartSegment[] = [];

  for (let i = 0; i < deduped.length; i++) {
    const cur = deduped[i];
    let delta: number | null = null;
    if (i > 0) {
      const prev = deduped[i - 1];
      delta = cur.value - prev.value;
      if (cur.tsMs - prev.tsMs <= MAX_SEGMENT_GAP_MS) {
        segments.push({
          x1Ms: prev.tsMs,
          y1Val: prev.value,
          x2Ms: cur.tsMs,
          y2Val: cur.value,
        });
      }
    } else if (bridgeAnchor !== null) {
      delta = cur.value - bridgeAnchor.value;
    }

    points.push({
      tsMs: cur.tsMs,
      dateText: cur.dateText,
      detailNote: cur.detailNote,
      modelVersion: cur.modelVersion,
      forecastedAtText: cur.forecastedAtText,
      pairedActualValue: cur.actualPriceHint ?? null,
      pairedForecastValue: null,
      value: cur.value,
      delta,
      series,
      isLive: cur.isLive,
      isLatestForecast: series === "forecast" && i === deduped.length - 1,
    });
  }

  // Connect latest official actual to the first future forecast point if no earlier forecast connects it
  if (bridgeAnchor !== null && points.length > 0) {
    const firstFuture = points.find((p) => p.tsMs > bridgeAnchor.tsMs);
    if (firstFuture) {
      const hasPrevConnected = points.some(
        (p) => p.tsMs <= bridgeAnchor.tsMs && firstFuture.tsMs - p.tsMs <= MAX_SEGMENT_GAP_MS
      );
      if (!hasPrevConnected) {
        segments.unshift({
          x1Ms: bridgeAnchor.tsMs,
          y1Val: bridgeAnchor.value,
          x2Ms: firstFuture.tsMs,
          y2Val: firstFuture.value,
          isBridge: true,
        });
      }
    }
  }

  return { points, segments };
}

function dayKey(tsMs: number): string {
  return new Date(tsMs).toISOString().slice(0, 10);
}

export function buildDualPriceSeries(params: {
  official: OfficialPricePoint[];
  forecasts: LoggedForecastRow[];
  liveForecast?: ProductForecastItem | null;
  liveForecastedAtUtc?: string | null;
  productId?: string;
  range?: ChartRangeKey;
  locale?: Locale;
}): ChartSeriesBundle {
  const {
    official,
    forecasts,
    liveForecast,
    liveForecastedAtUtc,
    productId,
    range = "all",
    locale = "vi",
  } = params;

  const filteredActual = productId
    ? official.filter((d) => d.product_id === productId)
    : official;
  const sortedActual = [...filteredActual]
    .filter((d) => Number.isFinite(d.price_value))
    .sort((a, b) => a.effective_at_local.localeCompare(b.effective_at_local));

  const allRawActual: RawPoint[] = [];
  for (const pt of sortedActual) {
    const ms = Date.parse(pt.effective_at_local);
    if (!Number.isFinite(ms)) continue;
    allRawActual.push({
      tsMs: ms,
      forecastedAtMs: ms,
      dateText: formatChartDateTime(pt.effective_at_local, locale),
      value: pt.price_value,
    });
  }

  const latestActualAll = allRawActual.length > 0 ? allRawActual[allRawActual.length - 1] : null;

  const filteredForecasts = productId
    ? forecasts.filter((r) => r.product_id === productId)
    : forecasts;

  const allRawForecast: RawPoint[] = [];
  for (const row of filteredForecasts) {
    if (!Number.isFinite(row.scenario_no_bog)) continue;
    const tsStr = row.target_effective_at_local || row.forecasted_at_utc;
    const ms = Date.parse(tsStr);
    if (!Number.isFinite(ms)) continue;
    const fAtMs = Date.parse(row.forecasted_at_utc);
    allRawForecast.push({
      tsMs: ms,
      forecastedAtMs: Number.isFinite(fAtMs) ? fAtMs : ms,
      dateText: formatChartDateTime(tsStr, locale),
      detailNote: row.model_version,
      modelVersion: row.model_version,
      forecastedAtText: row.forecasted_at_utc
        ? formatChartDateTime(row.forecasted_at_utc, locale)
        : undefined,
      actualPriceHint: row.actual_price ?? null,
      value: row.scenario_no_bog,
    });
  }

  if (liveForecast && (!productId || liveForecast.product_id === productId)) {
    const noBogVal = liveForecast.scenario_no_bog.predicted_price;
    if (Number.isFinite(noBogVal)) {
      let liveMs = Date.parse(liveForecast.target_effective_at_local);
      if (!Number.isFinite(liveMs) && latestActualAll) {
        liveMs = latestActualAll.tsMs + 7 * DAY_MS;
      }
      if (latestActualAll && liveMs <= latestActualAll.tsMs) {
        liveMs = latestActualAll.tsMs + 7 * DAY_MS;
      }
      if (Number.isFinite(liveMs)) {
        allRawForecast.push({
          tsMs: liveMs,
          forecastedAtMs: Number.MAX_SAFE_INTEGER,
          dateText: formatChartDateTime(liveForecast.target_effective_at_local, locale),
          detailNote: liveForecast.scenario_no_bog.model_version,
          modelVersion: liveForecast.scenario_no_bog.model_version,
          forecastedAtText: liveForecastedAtUtc
            ? formatChartDateTime(liveForecastedAtUtc, locale)
            : undefined,
          actualPriceHint: null,
          value: noBogVal,
          isLive: true,
        });
      }
    }
  }

  // Apply calendar time-window filter (1M, 3M, 6M, 1Y, 7d, 30d, 90d, or ALL/all)
  let rawActual = allRawActual;
  let rawForecast = allRawForecast;
  if (range !== "all" && range !== "ALL") {
    const allTimestamps = [
      ...allRawActual.map((p) => p.tsMs),
      ...allRawForecast.map((p) => p.tsMs),
    ];
    const anchorMs = allTimestamps.length > 0 ? Math.max(...allTimestamps) : Date.now();
    const cutoffMs = anchorMs - RANGE_DAYS[range] * DAY_MS;
    const filteredA = allRawActual.filter((p) => p.tsMs >= cutoffMs);
    const filteredF = allRawForecast.filter((p) => p.tsMs >= cutoffMs);
    rawActual =
      filteredA.length > 0
        ? filteredA
        : allRawActual.slice(-Math.min(2, allRawActual.length));
    rawForecast = filteredF;
  }

  const latestActual = rawActual.length > 0 ? rawActual[rawActual.length - 1] : null;
  const bridgeAnchor = latestActual
    ? { tsMs: latestActual.tsMs, value: latestActual.value }
    : null;

  const actual = compileSeries(rawActual, "actual", null);
  const forecast = compileSeries(rawForecast, "forecast", bridgeAnchor);

  // Cross-link actual & forecast values on matching calendar dates for unified hover tooltips
  const actualByDay = new Map<string, number>();
  for (const pt of actual.points) {
    actualByDay.set(dayKey(pt.tsMs), pt.value);
  }
  const forecastByDay = new Map<string, number>();
  for (const pt of forecast.points) {
    forecastByDay.set(dayKey(pt.tsMs), pt.value);
  }
  for (const pt of forecast.points) {
    if (pt.pairedActualValue === null || pt.pairedActualValue === undefined) {
      pt.pairedActualValue = actualByDay.get(dayKey(pt.tsMs)) ?? null;
    }
  }
  for (const pt of actual.points) {
    pt.pairedForecastValue = forecastByDay.get(dayKey(pt.tsMs)) ?? null;
  }

  const hasFutureForecast =
    latestActual !== null && forecast.points.some((p) => p.tsMs > latestActual.tsMs);

  return {
    actual,
    forecast,
    separatorMs: hasFutureForecast && latestActual ? latestActual.tsMs : null,
    hasForecastHistory: forecast.points.length > 0,
  };
}
