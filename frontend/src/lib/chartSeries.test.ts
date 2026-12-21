import { describe, expect, it } from "vitest";
import { buildDualPriceSeries } from "./chartSeries";
import type { LoggedForecastRow, OfficialPricePoint, ProductForecastItem } from "./types";

const OFFICIAL: OfficialPricePoint[] = [
  { product_id: "gasoline_e5_ron92_ii", effective_at_local: "2026-11-12T15:00:00+07:00", price_value: 19200, brent_usd_per_barrel: null, usd_vnd_rate: null },
  { product_id: "gasoline_e5_ron92_ii", effective_at_local: "2026-11-19T15:00:00+07:00", price_value: 19450, brent_usd_per_barrel: null, usd_vnd_rate: null },
  { product_id: "gasoline_e5_ron92_ii", effective_at_local: "2026-11-26T15:00:00+07:00", price_value: 18390, brent_usd_per_barrel: null, usd_vnd_rate: null },
  { product_id: "diesel_005s_ii", effective_at_local: "2026-11-26T15:00:00+07:00", price_value: 24780, brent_usd_per_barrel: null, usd_vnd_rate: null },
];

const FORECASTS: LoggedForecastRow[] = [
  {
    forecast_id: "f-old",
    batch_id: "b-1",
    forecasted_at_utc: "2026-11-17T08:00:00Z",
    target_effective_at_local: "2026-11-19T15:00:00+07:00",
    product_id: "gasoline_e5_ron92_ii",
    unit_code: "VND/liter",
    horizon: 1,
    model_version: "sarimax-t31-tuned-v1",
    model_role: "primary",
    scenario_no_bog: 19300,
    scenario_with_bog: null,
    assumed_bog_amount: null,
    bog_probability: 0.0,
    actual_price: 19450,
    abs_error: 150,
    status: "reconciled",
  },
  {
    forecast_id: "f-newer-same-target",
    batch_id: "b-2",
    forecasted_at_utc: "2026-11-18T12:00:00Z",
    target_effective_at_local: "2026-11-19T15:00:00+07:00",
    product_id: "gasoline_e5_ron92_ii",
    unit_code: "VND/liter",
    horizon: 1,
    model_version: "sarimax-t31-tuned-v1",
    model_role: "primary",
    scenario_no_bog: 19410,
    scenario_with_bog: null,
    assumed_bog_amount: null,
    bog_probability: 0.0,
    actual_price: 19450,
    abs_error: 40,
    status: "reconciled",
  },
  {
    forecast_id: "f-next",
    batch_id: "b-3",
    forecasted_at_utc: "2026-11-25T10:00:00Z",
    target_effective_at_local: "2026-11-26T15:00:00+07:00",
    product_id: "gasoline_e5_ron92_ii",
    unit_code: "VND/liter",
    horizon: 1,
    model_version: "sarimax-t31-tuned-v1",
    model_role: "primary",
    scenario_no_bog: 18600,
    scenario_with_bog: null,
    assumed_bog_amount: null,
    bog_probability: 0.0,
    actual_price: 18390,
    abs_error: 210,
    status: "reconciled",
  },
  {
    forecast_id: "f-other-product",
    batch_id: "b-3",
    forecasted_at_utc: "2026-11-25T10:00:00Z",
    target_effective_at_local: "2026-11-26T15:00:00+07:00",
    product_id: "diesel_005s_ii",
    unit_code: "VND/liter",
    horizon: 1,
    model_version: "sarimax-t31-tuned-v1",
    model_role: "primary",
    scenario_no_bog: 24900,
    scenario_with_bog: null,
    assumed_bog_amount: null,
    bog_probability: 0.0,
    actual_price: 24780,
    abs_error: 120,
    status: "reconciled",
  },
];

describe("buildDualPriceSeries", () => {
  it("builds full actual series and full forecast history filtered by product_id", () => {
    const liveForecast: ProductForecastItem = {
      forecast_id: "f-future",
      product_id: "gasoline_e5_ron92_ii",
      horizon: 1,
      unit_code: "VND/liter",
      target_effective_at_local: "2026-12-03T15:00:00+07:00",
      latest_domestic_price: 18390,
      used_fallback: false,
      fallback_reason: null,
      component_status: { price: "available" },
      scenario_no_bog: {
        predicted_price: 18520,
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

    const res = buildDualPriceSeries({
      official: OFFICIAL,
      forecasts: FORECASTS,
      liveForecast,
      productId: "gasoline_e5_ron92_ii",
      range: "all",
      locale: "vi",
    });

    // Actual series contains only the 3 E5 points in ascending order
    expect(res.actual.points.map((p) => p.value)).toEqual([19200, 19450, 18390]);
    // Forecast series keeps newest forecast on duplicate target (19410 over 19300) + history + future
    expect(res.hasForecastHistory).toBe(true);
    expect(res.forecast.points.map((p) => p.value)).toEqual([19410, 18600, 18520]);
    expect(res.forecast.points[0].tsMs).toBeLessThan(res.forecast.points[1].tsMs);
    expect(res.forecast.points[1].tsMs).toBeLessThan(res.forecast.points[2].tsMs);
    expect(res.forecast.points[2].isLatestForecast).toBe(true);
    expect(res.forecast.points[0].modelVersion).toBe("sarimax-t31-tuned-v1");
    expect(res.forecast.points[0].pairedActualValue).toBe(19450);
    expect(res.separatorMs).not.toBeNull();

    // 7d calendar window keeps only recent observations relative to latest timestamp
    const res7d = buildDualPriceSeries({
      official: OFFICIAL,
      forecasts: FORECASTS,
      liveForecast,
      productId: "gasoline_e5_ron92_ii",
      range: "7d",
      locale: "vi",
    });
    expect(res7d.forecast.points.length).toBeLessThanOrEqual(res.forecast.points.length);
    expect(res7d.forecast.points[res7d.forecast.points.length - 1].value).toBe(18520);
  });

  it("handles empty forecast history cleanly while keeping actual series intact", () => {
    const res = buildDualPriceSeries({
      official: OFFICIAL,
      forecasts: [],
      liveForecast: null,
      productId: "gasoline_e5_ron92_ii",
      range: "all",
      locale: "vi",
    });

    expect(res.actual.points).toHaveLength(3);
    expect(res.forecast.points).toHaveLength(0);
    expect(res.hasForecastHistory).toBe(false);
    expect(res.separatorMs).toBeNull();
  });
});
