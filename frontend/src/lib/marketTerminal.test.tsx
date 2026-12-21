import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MarketTerminalView } from "@/components/MarketTerminalView";
import { TradingSidebar } from "@/components/TradingSidebar";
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
      model_role: "backup",
      model_version: "xgboost-t31-tuned-v1",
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
          component_status: { price: "available", explanation: "available" },
          scenario_no_bog: {
            predicted_price: 18650,
            unit_code: "VND/liter",
            model_version: "xgboost-t31-tuned-v1",
            model_role: "backup",
          },
          scenario_with_bog: {
            available: false,
            predicted_price: null,
            assumed_bog_amount: null,
            scenario_delta: null,
            unit_code: "VND/liter",
            assumption_note: "With-BOG scenario not activated for NO_SPEND.",
          },
          bog_probability: {
            p_spend: 0,
            p_no_spend: 1,
            threshold: 0.5,
            predicted_label: "NO_SPEND",
            confidence_band: "low",
            calibration_verified: false,
            provisional_note: "Provisional",
          },
          explanation: {
            status: "available",
            unavailable_reason: null,
            explainer_model: "xgboost-t31-tuned-v1",
            base_value: 18400,
            y_pred_explained: 18650,
            top_driver: "brent_usd_per_barrel_lag_1",
            contributions_vnd: {
              brent_and_combined: 190,
              exchange_rate: -30,
              domestic_price_history: 90,
            },
            top_features: [
              {
                feature_name: "brent_usd_per_barrel_lag_1",
                feature_group: "brent",
                shap_value: 190,
                abs_shap_value: 190,
                direction: "up",
              },
              {
                feature_name: "usd_vnd_rate",
                feature_group: "exchange_rate",
                shap_value: -30,
                abs_shap_value: 30,
                direction: "down",
              },
              {
                feature_name: "price_value_lag_1",
                feature_group: "domestic_price_history",
                shap_value: 90,
                abs_shap_value: 90,
                direction: "up",
              },
            ],
            specification_status: { verified_count: 6 },
            answers: {
              q1_brent_impact: "Brent",
              q2_usd_vnd_impact: "FX",
              q3_historical_price_impact: "History",
              q4_bog_usage_reason: "BOG",
              q5_scenario_difference: "Scenario",
              q6_reliability_and_limitations: "Reliability",
            },
            causal_interpretation: false,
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
    expect(html).toContain("Vì sao dự báo thay đổi?");
    expect(html).toContain("Tóm tắt dự báo");
    expect(html).toContain("Động lực thị trường");
    expect(html).toContain("Xu hướng giá và kịch bản");
    expect(html).toContain("Độ tin cậy và giới hạn");
    expect(html).toContain("brent_usd_per_barrel_lag_1");
    expect(html).toContain(
      "SHAP mô tả mức đóng góp của feature trong mô hình, không chứng minh quan hệ nhân quả"
    );
    // Must NEVER expose raw technical Q1-Q6 labels to users
    for (const rawQ of ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6", "q1_brent_impact", "q6_reliability_and_limitations"]) {
      expect(html).not.toContain(rawQ);
    }
    expect(html).toContain("Brent Crude Oil");
    expect(html).toContain("USD/barrel");
    expect(html).toContain("USD / VND Exchange Rate");
    expect(html).toContain("VND/USD");
    expect(html).toContain("Giá thực tế");
    expect(html).toContain("Lịch sử dự đoán");
    expect(html).toContain("Dự đoán mới nhất");
    for (const preset of ["1M", "3M", "6M", "1Y", "ALL"]) {
      expect(html).toContain(`>${preset}<`);
    }
    expect(html).toContain("Đặt lại");
    expect(html).toContain("viewBox=\"0 0 1200 470\"");
    expect(html).toContain("viewBox=\"0 0 1200 450\"");
    expect(html).toContain("min-h-[320px]");
    expect(html).toContain("md:h-[440px]");
    expect(html).toContain("touch-pan-y");
    expect(html).toContain("w-full");
    expect(html).toContain("3 bản ghi dự báo đã lưu");
  });

  it("renders TradingSidebar with active indicator, collapse mode, mobile drawer, and light/dark support", () => {
    const expandedHtml = renderToStaticMarkup(
      <TradingSidebar
        section="market"
        onSelect={() => {}}
        readyOk={true}
        packageId="petrotwin-m4-v1"
        locale="vi"
        collapsed={false}
        onToggleCollapse={() => {}}
        mobileOpen={false}
        onCloseMobile={() => {}}
      />
    );
    expect(expandedHtml).toContain('data-collapsed="false"');
    expect(expandedHtml).toContain("w-[236px]");
    expect(expandedHtml).toContain('aria-checked="true"');
    expect(expandedHtml).toContain('data-glass-host=""');
    expect(expandedHtml).toContain("Thị trường");

    const collapsedHtml = renderToStaticMarkup(
      <TradingSidebar
        section="market"
        onSelect={() => {}}
        readyOk={true}
        packageId="petrotwin-m4-v1"
        locale="vi"
        collapsed={true}
        onToggleCollapse={() => {}}
        mobileOpen={true}
        onCloseMobile={() => {}}
      />
    );
    expect(collapsedHtml).toContain('data-collapsed="true"');
    expect(collapsedHtml).toContain("w-[68px]");
    expect(collapsedHtml).toContain('role="dialog"');
    expect(collapsedHtml).toContain('aria-modal="true"');
  });

  it("displays explicit error alert when E5 RON 92 >= E10 RON 95 without mutating values", () => {
    const badBatch: ForecastResponse = {
      batch_id: "b-err",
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
          forecast_id: "f-e5",
          product_id: "gasoline_e5_ron92_ii",
          horizon: 1,
          unit_code: "VND/liter",
          target_effective_at_local: "2026-12-03T15:00:00+07:00",
          latest_domestic_price: 18390,
          used_fallback: false,
          fallback_reason: null,
          component_status: { price: "available" },
          scenario_no_bog: {
            predicted_price: 21000,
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
        {
          forecast_id: "f-e10",
          product_id: "gasoline_e10_ron95_iii",
          horizon: 1,
          unit_code: "VND/liter",
          target_effective_at_local: "2026-12-03T15:00:00+07:00",
          latest_domestic_price: 18580,
          used_fallback: false,
          fallback_reason: null,
          component_status: { price: "available" },
          scenario_no_bog: {
            predicted_price: 20500,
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
        activeForecast={badBatch.forecasts[0]}
        forecastBatch={badBatch}
        unitCode="VND/liter"
        locale="vi"
        theme="light"
      />
    );
    expect(html).toContain('role="alert"');
    expect(html).toContain("Ràng buộc giá xăng bị vi phạm");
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
