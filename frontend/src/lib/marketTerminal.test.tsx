import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MarketTerminalView } from "@/components/MarketTerminalView";
import {
  buildMarketForecastTableRows,
  computeMarketMetricSnapshot,
} from "@/lib/marketTerminal";
import type {
  ForecastResponse,
  LoggedForecastRow,
  OfficialPricePoint,
  ProductsOverviewResponse,
} from "@/lib/types";

const OFFICIAL: OfficialPricePoint[] = [
  {
    product_id: "gasoline_e5_ron92_ii",
    effective_at_local: "2026-11-12T15:00:00+07:00",
    price_value: 19200,
    brent_usd_per_barrel: 71.5,
    usd_vnd_rate: 25320,
  },
  {
    product_id: "gasoline_e5_ron92_ii",
    effective_at_local: "2026-11-19T15:00:00+07:00",
    price_value: 19450,
    brent_usd_per_barrel: 72.8,
    usd_vnd_rate: 25380,
  },
  {
    product_id: "gasoline_e5_ron92_ii",
    effective_at_local: "2026-11-26T15:00:00+07:00",
    price_value: 18390,
    brent_usd_per_barrel: 73.1,
    usd_vnd_rate: 25410,
  },
];

const FORECASTS: LoggedForecastRow[] = [
  {
    forecast_id: "f-1",
    batch_id: "b-1",
    forecasted_at_utc: "2026-11-18T08:00:00Z",
    target_effective_at_local: "2026-11-19T15:00:00+07:00",
    product_id: "gasoline_e5_ron92_ii",
    unit_code: "VND/liter",
    horizon: 1,
    model_version: "sarimax-t31-tuned-v1",
    model_role: "primary",
    scenario_no_bog: 19380,
    scenario_with_bog: null,
    assumed_bog_amount: null,
    bog_probability: 0.0,
    actual_price: 19450,
    abs_error: 70,
    status: "reconciled",
    brent_usd_per_barrel: 72.8,
    usd_vnd_rate: 25380,
  },
  {
    forecast_id: "f-2",
    batch_id: "b-2",
    forecasted_at_utc: "2026-11-25T08:00:00Z",
    target_effective_at_local: "2026-11-26T15:00:00+07:00",
    product_id: "gasoline_e5_ron92_ii",
    unit_code: "VND/liter",
    horizon: 1,
    model_version: "sarimax-t31-tuned-v1",
    model_role: "primary",
    scenario_no_bog: 18590,
    scenario_with_bog: null,
    assumed_bog_amount: null,
    bog_probability: 0.0,
    actual_price: 18390,
    abs_error: 200,
    status: "reconciled",
    brent_usd_per_barrel: 73.1,
    usd_vnd_rate: 25410,
  },
  {
    forecast_id: "f-3",
    batch_id: "b-3",
    forecasted_at_utc: "2026-12-02T08:00:00Z",
    target_effective_at_local: "2026-12-03T15:00:00+07:00",
    product_id: "gasoline_e5_ron92_ii",
    unit_code: "VND/liter",
    horizon: 1,
    model_version: "sarimax-t31-tuned-v1",
    model_role: "primary",
    scenario_no_bog: 18650,
    scenario_with_bog: null,
    assumed_bog_amount: null,
    bog_probability: 0.0,
    actual_price: null,
    abs_error: null,
    status: "pending",
    brent_usd_per_barrel: 74.0,
    usd_vnd_rate: 25450,
  },
];

const PRODUCTS_DATA: ProductsOverviewResponse = {
  default_products: ["gasoline_e5_ron92_ii"],
  latest_market: {
    brent_usd_per_barrel: 74.0,
    brent_observation_date: "2026-12-02",
    usd_vnd_rate: 25450,
    fx_observation_date: "2026-12-02",
  },
  products: [
    {
      product_id: "gasoline_e5_ron92_ii",
      unit_code: "VND/liter",
      latest_price: 18390,
      latest_effective_at_local: "2026-11-26T15:00:00+07:00",
    },
  ],
};

describe("MarketTerminalView & helpers", () => {
  it("computes real Brent and USD/VND deltas against previous observations", () => {
    const brent = computeMarketMetricSnapshot({
      official: OFFICIAL,
      forecasts: FORECASTS,
      latestValue: 74.0,
      latestDate: "2026-12-02",
      field: "brent_usd_per_barrel",
    });
    expect(brent.latestValue).toBe(74.0);
    expect(brent.previousValue).toBe(73.1);
    expect(brent.delta).toBeCloseTo(0.9, 5);

    const fx = computeMarketMetricSnapshot({
      official: OFFICIAL,
      forecasts: FORECASTS,
      latestValue: 25450,
      latestDate: "2026-12-02",
      field: "usd_vnd_rate",
    });
    expect(fx.latestValue).toBe(25450);
    expect(fx.previousValue).toBe(25410);
    expect(fx.delta).toBe(40);
  });

  it("sorts forecast history newest-first and preserves all persisted records", () => {
    const rows = buildMarketForecastTableRows({
      forecasts: FORECASTS,
      official: OFFICIAL,
      productId: "gasoline_e5_ron92_ii",
    });
    expect(rows).toHaveLength(3);
    expect(rows.map((r) => r.forecastId)).toEqual(["f-3", "f-2", "f-1"]);
    expect(rows[1].errorValue).toBe(200);
    expect(rows[2].errorValue).toBe(-70);
  });

  it("renders MarketTerminalView with responsive chart, 3-item legend, multiple forecasts, and no RUN FORECAST placeholder", () => {
    const batch: ForecastResponse = {
      batch_id: "b-3",
      forecasted_at_utc: "2026-12-02T08:00:00Z",
      timezone: "Asia/Ho_Chi_Minh",
      currency: "VND",
      package_id: "petrotwin-m4-v1",
      package_version: "1.0.0",
      model_role: "primary",
      model_version: "sarimax-t31-tuned-v1",
      dataset_run_id: "run-1",
      disclaimer: "",
      forecasts: [
        {
          forecast_id: "f-3",
          product_id: "gasoline_e5_ron92_ii",
          horizon: 1,
          unit_code: "VND/liter",
          target_effective_at_local: "2026-12-03T15:00:00+07:00",
          latest_domestic_price: 18390,
          used_fallback: false,
          fallback_reason: null,
          component_status: { price: "available" },
          scenario_no_bog: {
            predicted_price: 18650,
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
        },
      ],
    };

    const html = renderToStaticMarkup(
      <MarketTerminalView
        selectedProduct="gasoline_e5_ron92_ii"
        onSelectProduct={() => {}}
        productsData={PRODUCTS_DATA}
        official={OFFICIAL}
        forecasts={FORECASTS}
        activeForecast={batch.forecasts[0]}
        forecastBatch={batch}
        unitCode="VND/liter"
        locale="vi"
        theme="dark"
      />
    );

    expect(html).not.toContain("RUN FORECAST");
    expect(html).toContain("Brent Crude Oil");
    expect(html).toContain("USD / VND");
    expect(html).toContain("Giá thực tế");
    expect(html).toContain("Lịch sử dự đoán");
    expect(html).toContain("Dự đoán mới nhất");
    expect(html).toContain("7 ngày");
    expect(html).toContain("30 ngày");
    expect(html).toContain("90 ngày");
    expect(html).toContain("Tất cả");
    expect(html).toContain("Đặt lại");
    expect(html).toContain("viewBox=\"0 0 1040 470\"");
    expect(html).toContain("w-full");
    expect(html).toContain("3 bản ghi dự báo đã lưu");
  });

  it("renders friendly empty state with zero RUN FORECAST prompt when no forecast history exists", () => {
    const html = renderToStaticMarkup(
      <MarketTerminalView
        selectedProduct="gasoline_e5_ron92_ii"
        onSelectProduct={() => {}}
        productsData={PRODUCTS_DATA}
        official={OFFICIAL}
        forecasts={[]}
        activeForecast={null}
        forecastBatch={null}
        unitCode="VND/liter"
        locale="vi"
        theme="dark"
      />
    );

    expect(html).not.toContain("RUN FORECAST");
    expect(html).toContain("Chưa có lịch sử dự báo đã lưu");
  });
});
