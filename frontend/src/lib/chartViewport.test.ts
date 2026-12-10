import { describe, expect, it } from "vitest";
import {
  computePresetViewport,
  DAY_MS,
  panViewport,
  validateGasolineForecastOrdering,
  zoomViewport,
} from "./chartViewport";
import type { ProductForecastItem } from "./types";

describe("chartViewport pan & zoom engine", () => {
  const fullMin = Date.parse("2024-01-01T00:00:00Z");
  const fullMax = Date.parse("2026-12-03T15:00:00+07:00");

  it("computes preset windows for 1M, 3M, 6M, 1Y, and ALL anchored at latest timestamp", () => {
    const winAll = computePresetViewport(fullMin, fullMax, "ALL");
    expect(winAll.startMs).toBe(fullMin);
    expect(winAll.endMs).toBe(fullMax);

    const win1M = computePresetViewport(fullMin, fullMax, "1M");
    expect(win1M.endMs).toBe(fullMax);
    expect(win1M.endMs - win1M.startMs).toBeCloseTo(30 * DAY_MS, -2);

    const win3M = computePresetViewport(fullMin, fullMax, "3M");
    expect(win3M.endMs - win3M.startMs).toBeCloseTo(90 * DAY_MS, -2);

    const win6M = computePresetViewport(fullMin, fullMax, "6M");
    expect(win6M.endMs - win6M.startMs).toBeCloseTo(180 * DAY_MS, -2);

    const win1Y = computePresetViewport(fullMin, fullMax, "1Y");
    expect(win1Y.endMs - win1Y.startMs).toBeCloseTo(365 * DAY_MS, -2);
  });

  it("pans horizontally into past history on right-drag and back to forecast on left-drag", () => {
    const initial = computePresetViewport(fullMin, fullMax, "3M");
    // Drag right (+200px out of 1000px) -> shifts window earlier in time
    const pannedPast = panViewport(initial, 200, 1000, fullMin, fullMax);
    expect(pannedPast.startMs).toBeLessThan(initial.startMs);
    expect(pannedPast.endMs).toBeLessThan(initial.endMs);
    expect(pannedPast.endMs - pannedPast.startMs).toBeCloseTo(
      initial.endMs - initial.startMs,
      -2
    );

    // Drag left (-200px) -> returns to latest/forecast end
    const pannedBack = panViewport(pannedPast, -200, 1000, fullMin, fullMax);
    expect(pannedBack.endMs).toBeCloseTo(initial.endMs, -2);

    // Clamps cleanly at fullMin when over-dragged
    const clampedStart = panViewport(initial, 50000, 1000, fullMin, fullMax);
    expect(clampedStart.startMs).toBe(fullMin);
  });

  it("zooms horizontally in and out while clamping within full history bounds", () => {
    const initial = computePresetViewport(fullMin, fullMax, "6M");
    const zoomedIn = zoomViewport(initial, 0.5, 0.5, fullMin, fullMax);
    expect(zoomedIn.endMs - zoomedIn.startMs).toBeCloseTo(
      (initial.endMs - initial.startMs) * 0.5,
      -2
    );

    const zoomedOut = zoomViewport(zoomedIn, 2.0, 0.5, fullMin, fullMax);
    expect(zoomedOut.endMs - zoomedOut.startMs).toBeCloseTo(
      initial.endMs - initial.startMs,
      -2
    );
  });
});

function makeItem(pid: string, price: number): ProductForecastItem {
  return {
    forecast_id: `f-${pid}`,
    product_id: pid,
    horizon: 1,
    unit_code: "VND/liter",
    target_effective_at_local: "2026-12-10T15:00:00+07:00",
    latest_domestic_price: price - 100,
    used_fallback: false,
    fallback_reason: null,
    component_status: { price: "available" },
    scenario_no_bog: {
      predicted_price: price,
      unit_code: "VND/liter",
      model_version: "sarimax-t31-tuned-v1",
      model_role: "primary",
    },
    scenario_with_bog: {
      available: false,
      predicted_price: null,
      assumed_bog_amount: null,
      scenario_delta: null,
      unit_code: "VND/liter",
      assumption_note: "",
    },
    bog_probability: {
      p_spend: 0,
      p_no_spend: 1,
      threshold: 0.5,
      predicted_label: "NO_SPEND",
      confidence_band: "low",
      calibration_verified: false,
      provisional_note: "",
    },
  };
}

describe("validateGasolineForecastOrdering", () => {
  it("passes when E5 RON 92 < E10 RON 95", () => {
    const res = validateGasolineForecastOrdering([
      makeItem("gasoline_e5_ron92_ii", 19500),
      makeItem("gasoline_e10_ron95_iii", 20200),
    ]);
    expect(res.valid).toBe(true);
    expect(res.errorMessage).toBeNull();
  });

  it("reports explicit error without mutating values when E5 >= E10", () => {
    const items = [
      makeItem("gasoline_e5_ron92_ii", 20500),
      makeItem("gasoline_e10_ron95_iii", 20200),
    ];
    const res = validateGasolineForecastOrdering(items);
    expect(res.valid).toBe(false);
    expect(res.errorMessage).toContain("E5 RON 92-II");
    // Must never silently rewrite the original forecast numbers
    expect(items[0].scenario_no_bog.predicted_price).toBe(20500);
    expect(items[1].scenario_no_bog.predicted_price).toBe(20200);
  });
});
