"use client";

import React from "react";
import { formatDelta, formatPct, formatShortTime, formatVnd } from "@/lib/format";
import { getProductLabel, type Locale } from "@/lib/i18n";
import type {
  LatestMarketSnapshot,
  ProductForecastItem,
  ShapFeatureContribution,
} from "@/lib/types";

interface ForecastExplanationPanelProps {
  productId: string;
  unitCode: string;
  latestActualPrice: number | null;
  forecast: ProductForecastItem | null;
  latestMarket: LatestMarketSnapshot | null;
  forecastedAtUtc: string | null;
  locale: Locale;
}

function findTopFeatureForGroups(
  features: ShapFeatureContribution[],
  groups: string[]
): ShapFeatureContribution | null {
  const matched = features.filter((f) => groups.includes(f.feature_group));
  if (matched.length === 0) return null;
  return matched.reduce((best, cur) =>
    Math.abs(cur.shap_value) > Math.abs(best.shap_value) ? cur : best
  );
}

function directionLabel(val: number, locale: Locale): string {
  if (val > 0) return locale === "en" ? "Upward contribution" : "Đóng góp tăng";
  if (val < 0) return locale === "en" ? "Downward contribution" : "Đóng góp giảm";
  return locale === "en" ? "Neutral" : "Trung tính";
}

function contributionTone(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) {
    return "text-slate-500 dark:text-[#848E9C]";
  }
  if (val > 0) return "text-emerald-700 dark:text-[#00C087]";
  if (val < 0) return "text-red-600 dark:text-[#F6465D]";
  return "text-slate-600 dark:text-[#B7BDC6]";
}

export function ForecastExplanationPanel({
  productId,
  unitCode,
  latestActualPrice,
  forecast,
  latestMarket,
  forecastedAtUtc,
  locale,
}: ForecastExplanationPanelProps) {
  const numberLocale = locale === "en" ? "en-US" : "vi-VN";
  const productLabel = getProductLabel(productId, locale);
  const explanation = forecast?.explanation ?? null;
  const isAvailable = explanation?.status === "available";
  const contributions = isAvailable ? explanation?.contributions_vnd ?? {} : {};
  const topFeatures = isAvailable ? explanation?.top_features ?? [] : [];

  const brentContrib =
    isAvailable && typeof contributions.brent_and_combined === "number"
      ? contributions.brent_and_combined
      : null;
  const fxContrib =
    isAvailable && typeof contributions.exchange_rate === "number"
      ? contributions.exchange_rate
      : null;
  const histContrib =
    isAvailable && typeof contributions.domestic_price_history === "number"
      ? contributions.domestic_price_history
      : null;

  const topBrentFeature = findTopFeatureForGroups(topFeatures, ["brent", "combined_market"]);
  const topFxFeature = findTopFeatureForGroups(topFeatures, ["exchange_rate"]);
  const topHistFeature = findTopFeatureForGroups(topFeatures, ["domestic_price_history"]);

  const predictedPrice = forecast?.scenario_no_bog.predicted_price ?? null;
  const actualRef = latestActualPrice ?? forecast?.latest_domestic_price ?? null;
  const spread =
    predictedPrice !== null && actualRef !== null ? predictedPrice - actualRef : null;

  const buildSummarySentence = (): string => {
    if (!forecast || predictedPrice === null) {
      return locale === "en"
        ? `No persisted forecast explanation is loaded yet for ${productLabel}. Explanations refresh automatically once a new forecast is stored.`
        : `Chưa có dữ liệu giải thích dự báo cho ${productLabel}. Phần phân tích sẽ tự động hiển thị ngay khi có bản dự báo mới.`;
    }

    const dirClause =
      spread === null
        ? locale === "en"
          ? `The latest forecast for ${productLabel} is ${formatVnd(predictedPrice, unitCode)}.`
          : `Giá dự báo mới nhất cho ${productLabel} là ${formatVnd(predictedPrice, unitCode)}.`
        : spread > 0
          ? locale === "en"
            ? `The latest forecast is ${formatDelta(spread, unitCode)} above the latest actual price.`
            : `Giá dự báo hiện cao hơn giá thực tế gần nhất ${formatDelta(spread, unitCode)}.`
          : spread < 0
            ? locale === "en"
              ? `The latest forecast is ${formatDelta(spread, unitCode)} below the latest actual price.`
              : `Giá dự báo hiện thấp hơn giá thực tế gần nhất ${formatDelta(spread, unitCode)}.`
            : locale === "en"
              ? "The latest forecast is unchanged relative to the latest actual price."
              : "Giá dự báo hiện đi ngang so với giá thực tế gần nhất.";

    if (!isAvailable) {
      return locale === "en"
        ? `${dirClause} Local feature attribution is currently unavailable for the active model (${forecast.scenario_no_bog.model_version}), so no fabricated feature contributions are shown.`
        : `${dirClause} Đóng góp chi tiết theo từng nhóm biến hiện chưa khả dụng cho mô hình đang chạy (${forecast.scenario_no_bog.model_version}); hệ thống không tạo giá trị ước lượng thay thế.`;
    }

    const rankedGroups: Array<{ labelVi: string; labelEn: string; val: number }> = [];
    if (brentContrib !== null) {
      rankedGroups.push({ labelVi: "nhóm dầu Brent", labelEn: "Brent crude", val: brentContrib });
    }
    if (fxContrib !== null) {
      rankedGroups.push({ labelVi: "tỷ giá USD/VND", labelEn: "USD/VND exchange rate", val: fxContrib });
    }
    if (histContrib !== null) {
      rankedGroups.push({
        labelVi: "lịch sử giá bán lẻ",
        labelEn: "domestic retail price history",
        val: histContrib,
      });
    }
    rankedGroups.sort((a, b) => Math.abs(b.val) - Math.abs(a.val));
    const topTwo = rankedGroups.filter((g) => Math.abs(g.val) > 0).slice(0, 2);
    if (topTwo.length === 0) {
      return dirClause;
    }

    const driverNames = topTwo
      .map((g) => (locale === "en" ? g.labelEn : g.labelVi))
      .join(locale === "en" ? " and " : " và ");
    const leadSign = topTwo[0].val >= 0;

    return locale === "en"
      ? `${dirClause} Within the model, the largest ${leadSign ? "upward" : "downward"} contributions come from ${driverNames} (model attribution only, non-causal).`
      : `${dirClause} Đóng góp ${leadSign ? "tăng" : "giảm"} nổi bật trong mô hình đến từ ${driverNames} (chỉ phản ánh đóng góp trong mô hình, không phải quan hệ nhân quả).`;
  };

  return (
    <section
      id="market-forecast-explanation"
      aria-label={locale === "en" ? "Why did the forecast change?" : "Vì sao dự báo thay đổi?"}
      className="glass-panel scroll-mt-20 rounded-2xl p-4 sm:p-5"
    >
      {/* Section Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200/70 pb-3 dark:border-white/[0.08]">
        <div>
          <h3 className="text-base font-semibold tracking-tight text-slate-900 dark:text-white">
            {locale === "en" ? "Why did the forecast change?" : "Vì sao dự báo thay đổi?"}
          </h3>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-[#848E9C]">
            {locale === "en"
              ? `Model-grounded breakdown for ${productLabel} · ${forecast?.scenario_no_bog.model_version ?? "—"}`
              : `Phân tích dựa trên dữ liệu và mô hình thật cho ${productLabel} · ${forecast?.scenario_no_bog.model_version ?? "—"}`}
          </p>
        </div>
        <span
          className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 font-mono text-[11px] font-medium ${
            isAvailable
              ? "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-[#00C087]"
              : "border-slate-200 bg-slate-50 text-slate-600 dark:border-[#2B3139] dark:bg-[#0B0D10] dark:text-[#848E9C]"
          }`}
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              isAvailable ? "bg-emerald-500" : "bg-amber-400"
            }`}
          />
          {isAvailable
            ? locale === "en"
              ? `TreeSHAP · ${explanation?.explainer_model ?? "XGBoost"}`
              : `TreeSHAP · ${explanation?.explainer_model ?? "XGBoost"}`
            : locale === "en"
              ? "Attribution unavailable"
              : "Chưa có phân rã đặc trưng"}
        </span>
      </div>

      {/* 1. Forecast Summary */}
      <div className="mt-4 rounded-xl border border-slate-200/70 bg-white/55 p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
        <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
          {locale === "en" ? "Forecast Summary" : "Tóm tắt dự báo"}
        </div>
        <div className="mt-2 flex flex-wrap items-baseline gap-x-6 gap-y-1.5">
          <div className="text-xs">
            <span className="text-slate-500 dark:text-[#848E9C]">
              {locale === "en" ? "Latest Actual:" : "Giá thực tế gần nhất:"}{" "}
            </span>
            <strong className="font-mono font-semibold tabular-nums text-emerald-700 dark:text-[#00C087]">
              {formatVnd(actualRef, unitCode)}
            </strong>
          </div>
          <div className="text-xs">
            <span className="text-slate-500 dark:text-[#848E9C]">
              {locale === "en" ? "Latest Forecast:" : "Giá dự đoán mới nhất:"}{" "}
            </span>
            <strong className="font-mono font-semibold tabular-nums text-sky-700 dark:text-[#3B82F6]">
              {formatVnd(predictedPrice, unitCode)}
            </strong>
          </div>
          <div className="text-xs">
            <span className="text-slate-500 dark:text-[#848E9C]">
              {locale === "en" ? "Spread:" : "Chênh lệch:"}{" "}
            </span>
            <strong className={`font-mono font-semibold tabular-nums ${contributionTone(spread)}`}>
              {spread !== null ? formatDelta(spread, unitCode) : "—"}
            </strong>
          </div>
        </div>
        <p className="mt-2 text-xs leading-relaxed text-slate-700 dark:text-[#EAECEF]">
          {buildSummarySentence()}
        </p>
      </div>

      {/* Gentle unavailable notice when attribution is unavailable for active model */}
      {!isAvailable && explanation?.unavailable_reason && (
        <div
          role="status"
          className="mt-3 rounded-md border border-amber-200/80 bg-amber-50/60 px-3.5 py-2.5 text-xs text-amber-900 dark:border-amber-500/25 dark:bg-amber-500/[0.06] dark:text-amber-200"
        >
          <strong className="font-medium">
            {locale === "en" ? "Attribution status: " : "Trạng thái phân rã đặc trưng: "}
          </strong>
          {explanation.unavailable_reason}
        </div>
      )}

      {/* 2 & 3. Market Drivers + Price Trend & Scenarios */}
      <div className="mt-4 grid gap-3.5 lg:grid-cols-2">
        {/* Market Drivers: Brent & USD/VND */}
        <div className="rounded-xl border border-slate-200/70 bg-white/45 p-3.5 dark:border-white/[0.08] dark:bg-white/[0.03]">
          <h4 className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
            {locale === "en" ? "Market Drivers" : "Động lực thị trường"}
          </h4>

          <div className="mt-3 space-y-3">
            {/* Brent Row */}
            <div className="rounded-xl border border-slate-200/70 bg-white/70 p-3 dark:border-white/[0.08] dark:bg-white/[0.04]">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-xs font-semibold text-slate-900 dark:text-white">
                    Brent Crude Oil
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] tabular-nums text-slate-500 dark:text-[#848E9C]">
                    {latestMarket?.brent_usd_per_barrel !== null &&
                    latestMarket?.brent_usd_per_barrel !== undefined
                      ? `${latestMarket.brent_usd_per_barrel.toFixed(2)} USD/bbl`
                      : "—"}
                    {latestMarket?.brent_observation_date
                      ? ` · ${latestMarket.brent_observation_date}`
                      : ""}
                  </div>
                </div>
                <div className="text-right">
                  {brentContrib !== null ? (
                    <>
                      <div
                        className={`font-mono text-sm font-semibold tabular-nums ${contributionTone(brentContrib)}`}
                      >
                        {formatDelta(brentContrib, unitCode)}
                      </div>
                      <div className="text-[11px] text-slate-500 dark:text-[#848E9C]">
                        {directionLabel(brentContrib, locale)}
                      </div>
                    </>
                  ) : (
                    <span className="font-mono text-[11px] text-slate-400 dark:text-[#5E6673]">
                      {locale === "en" ? "Unavailable" : "Chưa khả dụng"}
                    </span>
                  )}
                </div>
              </div>
              {topBrentFeature && (
                <div className="mt-2 border-t border-slate-100 pt-1.5 font-mono text-[11px] text-slate-500 dark:border-[#1E232D] dark:text-[#848E9C]">
                  {locale === "en" ? "Top feature:" : "Biến nổi bật:"}{" "}
                  <span className="text-slate-700 dark:text-[#EAECEF]">
                    {topBrentFeature.feature_name}
                  </span>{" "}
                  ({formatDelta(topBrentFeature.shap_value, "")})
                </div>
              )}
            </div>

            {/* USD/VND Row */}
            <div className="rounded-xl border border-slate-200/70 bg-white/70 p-3 dark:border-white/[0.08] dark:bg-white/[0.04]">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-xs font-semibold text-slate-900 dark:text-white">
                    {locale === "en" ? "USD / VND Exchange Rate" : "Tỷ giá USD / VND"}
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] tabular-nums text-slate-500 dark:text-[#848E9C]">
                    {latestMarket?.usd_vnd_rate !== null &&
                    latestMarket?.usd_vnd_rate !== undefined
                      ? `${Math.round(latestMarket.usd_vnd_rate).toLocaleString(numberLocale)} VND`
                      : "—"}
                    {latestMarket?.fx_observation_date
                      ? ` · ${latestMarket.fx_observation_date}`
                      : ""}
                  </div>
                </div>
                <div className="text-right">
                  {fxContrib !== null ? (
                    <>
                      <div
                        className={`font-mono text-sm font-semibold tabular-nums ${contributionTone(fxContrib)}`}
                      >
                        {formatDelta(fxContrib, unitCode)}
                      </div>
                      <div className="text-[11px] text-slate-500 dark:text-[#848E9C]">
                        {directionLabel(fxContrib, locale)}
                      </div>
                    </>
                  ) : (
                    <span className="font-mono text-[11px] text-slate-400 dark:text-[#5E6673]">
                      {locale === "en" ? "Unavailable" : "Chưa khả dụng"}
                    </span>
                  )}
                </div>
              </div>
              {topFxFeature && (
                <div className="mt-2 border-t border-slate-100 pt-1.5 font-mono text-[11px] text-slate-500 dark:border-[#1E232D] dark:text-[#848E9C]">
                  {locale === "en" ? "Top feature:" : "Biến nổi bật:"}{" "}
                  <span className="text-slate-700 dark:text-[#EAECEF]">
                    {topFxFeature.feature_name}
                  </span>{" "}
                  ({formatDelta(topFxFeature.shap_value, "")})
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Price Trend & Scenarios (Domestic History + BOG + Scenario Comparison) */}
        <div className="rounded-xl border border-slate-200/70 bg-white/45 p-3.5 dark:border-white/[0.08] dark:bg-white/[0.03]">
          <h4 className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
            {locale === "en" ? "Price Trend & Scenarios" : "Xu hướng giá và kịch bản"}
          </h4>

          <div className="mt-3 space-y-3">
            {/* Domestic Price History */}
            <div className="rounded-xl border border-slate-200/70 bg-white/70 p-3 dark:border-white/[0.08] dark:bg-white/[0.04]">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-xs font-semibold text-slate-900 dark:text-white">
                    {locale === "en"
                      ? "Domestic Retail Price History"
                      : "Lịch sử giá bán lẻ nội địa"}
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-500 dark:text-[#848E9C]">
                    {locale === "en"
                      ? "Lag prices, rolling mean & prior adjustment cycle"
                      : "Giá trễ (lag), trung bình trượt & chu kỳ điều hành trước"}
                  </div>
                </div>
                <div className="text-right">
                  {histContrib !== null ? (
                    <>
                      <div
                        className={`font-mono text-sm font-semibold tabular-nums ${contributionTone(histContrib)}`}
                      >
                        {formatDelta(histContrib, unitCode)}
                      </div>
                      <div className="text-[11px] text-slate-500 dark:text-[#848E9C]">
                        {directionLabel(histContrib, locale)}
                      </div>
                    </>
                  ) : (
                    <span className="font-mono text-[11px] text-slate-400 dark:text-[#5E6673]">
                      {locale === "en" ? "Unavailable" : "Chưa khả dụng"}
                    </span>
                  )}
                </div>
              </div>
              {topHistFeature && (
                <div className="mt-2 border-t border-slate-100 pt-1.5 font-mono text-[11px] text-slate-500 dark:border-[#1E232D] dark:text-[#848E9C]">
                  {locale === "en" ? "Top feature:" : "Biến nổi bật:"}{" "}
                  <span className="text-slate-700 dark:text-[#EAECEF]">
                    {topHistFeature.feature_name}
                  </span>{" "}
                  ({formatDelta(topHistFeature.shap_value, "")})
                </div>
              )}
            </div>

            {/* BOG Signal & Scenario Comparison */}
            <div className="rounded-xl border border-slate-200/70 bg-white/70 p-3 dark:border-white/[0.08] dark:bg-white/[0.04]">
              <div className="grid gap-2.5 sm:grid-cols-2">
                <div>
                  <div className="text-[11px] font-medium text-slate-500 dark:text-[#848E9C]">
                    {locale === "en" ? "BOG Fund Signal" : "Tín hiệu Quỹ BOG"}
                  </div>
                  <div className="mt-1 flex items-baseline gap-2">
                    <span className="font-mono text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
                      {forecast ? formatPct(forecast.bog_probability.p_spend) : "—"}
                    </span>
                    <span className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[10px] text-slate-600 dark:border-[#2B3139] dark:bg-[#0B0D10] dark:text-[#B7BDC6]">
                      {forecast?.bog_probability.predicted_label ?? "N/A"}
                    </span>
                  </div>
                  <div className="mt-1 text-[11px] text-slate-500 dark:text-[#848E9C]">
                    {locale === "en"
                      ? `Threshold ${forecast?.bog_probability.threshold.toFixed(2) ?? "0.50"} · Provisional (calibration unverified)`
                      : `Ngưỡng ${forecast?.bog_probability.threshold.toFixed(2) ?? "0.50"} · Provisional (chưa kiểm chứng calibration)`}
                  </div>
                </div>

                <div>
                  <div className="text-[11px] font-medium text-slate-500 dark:text-[#848E9C]">
                    {locale === "en" ? "Scenario Comparison" : "So sánh kịch bản"}
                  </div>
                  <div className="mt-1 space-y-0.5 font-mono text-xs tabular-nums">
                    <div className="flex justify-between gap-2">
                      <span className="text-slate-500 dark:text-[#848E9C]">
                        {locale === "en" ? "No-BOG:" : "Không BOG:"}
                      </span>
                      <span className="font-semibold text-sky-700 dark:text-[#60A5FA]">
                        {formatVnd(predictedPrice, "")}
                      </span>
                    </div>
                    <div className="flex justify-between gap-2">
                      <span className="text-slate-500 dark:text-[#848E9C]">
                        {locale === "en" ? "With-BOG:" : "Có BOG:"}
                      </span>
                      <span className="text-slate-700 dark:text-[#EAECEF]">
                        {forecast?.scenario_with_bog.available
                          ? formatVnd(forecast.scenario_with_bog.predicted_price, "")
                          : locale === "en"
                            ? "Not activated"
                            : "Chưa kích hoạt"}
                      </span>
                    </div>
                  </div>
                  <div className="mt-1 text-[11px] text-slate-500 dark:text-[#848E9C]">
                    {forecast?.scenario_with_bog.available
                      ? `${locale === "en" ? "Delta" : "Chênh lệch"}: ${formatDelta(forecast.scenario_with_bog.scenario_delta, unitCode)}`
                      : (forecast?.scenario_with_bog.assumption_note ??
                        (locale === "en"
                          ? "Illustrative conditional scenario unavailable."
                          : "Kịch bản minh họa có điều kiện chưa khả dụng."))}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* 4. Reliability & Limitations */}
      <div className="mt-4 rounded-xl border border-slate-200/70 bg-white/45 p-3.5 dark:border-white/[0.08] dark:bg-white/[0.03]">
        <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
          {locale === "en" ? "Reliability & Limitations" : "Độ tin cậy và giới hạn"}
        </div>
        <div className="mt-2.5 grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-xl border border-slate-200/70 bg-white/70 px-3 py-2 dark:border-white/[0.08] dark:bg-white/[0.04]">
            <div className="text-[10px] uppercase text-slate-500 dark:text-[#848E9C]">
              {locale === "en" ? "Data Updated" : "Cập nhật dữ liệu"}
            </div>
            <div className="mt-0.5 font-mono text-[11px] tabular-nums text-slate-800 dark:text-[#EAECEF]">
              {forecastedAtUtc ? `${formatShortTime(forecastedAtUtc)} UTC` : "—"}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200/70 bg-white/70 px-3 py-2 dark:border-white/[0.08] dark:bg-white/[0.04]">
            <div className="text-[10px] uppercase text-slate-500 dark:text-[#848E9C]">
              {locale === "en" ? "Model Mode" : "Chế độ mô hình"}
            </div>
            <div className="mt-0.5 font-mono text-[11px] text-slate-800 dark:text-[#EAECEF]">
              {forecast?.used_fallback
                ? `Fallback (${forecast.fallback_reason ?? "active"})`
                : locale === "en"
                  ? "Direct inference"
                  : "Dự báo trực tiếp"}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200/70 bg-white/70 px-3 py-2 dark:border-white/[0.08] dark:bg-white/[0.04]">
            <div className="text-[10px] uppercase text-slate-500 dark:text-[#848E9C]">
              {locale === "en" ? "Attribution" : "Phân rã đặc trưng"}
            </div>
            <div className="mt-0.5 font-mono text-[11px] text-slate-800 dark:text-[#EAECEF]">
              {isAvailable
                ? locale === "en"
                  ? "Verified TreeSHAP"
                  : "TreeSHAP hợp lệ"
                : locale === "en"
                  ? "Unavailable"
                  : "Không khả dụng"}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200/70 bg-white/70 px-3 py-2 dark:border-white/[0.08] dark:bg-white/[0.04]">
            <div className="text-[10px] uppercase text-slate-500 dark:text-[#848E9C]">
              {locale === "en" ? "BOG Calibration" : "Hiệu chuẩn BOG"}
            </div>
            <div className="mt-0.5 font-mono text-[11px] text-slate-800 dark:text-[#EAECEF]">
              {forecast?.bog_probability.calibration_verified
                ? locale === "en"
                  ? "Verified"
                  : "Đã kiểm chứng"
                : locale === "en"
                  ? "Unverified (Provisional)"
                  : "Chưa kiểm chứng"}
            </div>
          </div>
        </div>

        <p className="mt-2.5 text-[11px] leading-relaxed text-slate-500 dark:text-[#848E9C]">
          {locale === "en"
            ? "SHAP describes feature contributions within the model; it does not prove causality and is not a calibrated statistical confidence interval."
            : "SHAP mô tả mức đóng góp của feature trong mô hình, không chứng minh quan hệ nhân quả và không phải khoảng tin cậy thống kê đã hiệu chuẩn."}
        </p>
      </div>
    </section>
  );
}
