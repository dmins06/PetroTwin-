# T30 – SARIMAX and XGBoost Implementation

## 1. Thông tin chung

| Thuộc tính | Nội dung |
|---|---|
| Project | PetroTwin |
| Task | T30 |
| Responsible member | M4 |
| Branch | `feature/m4-t30-models` |
| Dataset run ID | `28b22922e761cb08a8d8` |
| Model versions | `sarimax-v1`, `xgboost-v1` |
| Status | Implemented and locally validated |

## 2. Mục tiêu và phạm vi

T30 xây dựng hai mô hình dự báo giá bán lẻ nhiên liệu trong nước:

- SARIMAX: mô hình chuỗi thời gian kết hợp biến ngoại sinh.
- XGBoost: mô hình học máy dựa trên các đặc trưng lịch sử và dữ liệu thị trường.

Hai mô hình được tích hợp với chiến lược validation T21, feature engineering T22 và baseline T25.

Benchmark trong T30 nhằm kiểm chứng khả năng hoạt động của các mô hình ban đầu. Tối ưu hyperparameter và lựa chọn mô hình chính thức không thuộc phạm vi triển khai này.

## 3. Cấu trúc triển khai

```text
configs/
    sarimax.yaml
    xgboost.yaml

src/petrotwin/
    models/
        market_alignment.py
        sarimax/
            __init__.py
            model.py
        xgboost/
            __init__.py
            model.py
    evaluation/
        model_benchmark.py
        model_comparison.py

tests/unit/
    test_market_alignment.py
    test_sarimax.py
    test_xgboost.py
    test_model_benchmark.py
    test_model_comparison.py

reports/t30/
```

## 4. Dữ liệu và chiến lược validation

Dataset được sử dụng từ processed run `28b22922e761cb08a8d8`.

- Số bản ghi development: 1.148.
- Khoảng thời gian development: 22/08/2018 – 31/12/2025.
- Final Test năm 2026 được giữ nguyên và không sử dụng trong T30.
- Forecast horizon: một kỳ điều chỉnh tiếp theo.
- Evaluation modes: Expanding Window và Rolling Window.

| Fold | Expanding train | Rolling train | Validation |
|---|---:|---:|---:|
| Fold 1 | 632 | 284 | 105 |
| Fold 2 | 737 | 321 | 118 |
| Fold 3 | 855 | 367 | 130 |
| Fold 4 | 985 | 429 | 163 |

Mỗi evaluation mode có 516 bản ghi validation trên bốn folds.

## 5. Market Alignment và kiểm soát Data Leakage

Module `market_alignment.py` thực hiện căn chỉnh dữ liệu Brent và USD/VND theo forecast origin mô phỏng.

Forecast origin được xác định bằng thời điểm hiệu lực của kỳ điều chỉnh trừ một giây, tương thích với benchmark T25.

Các quy tắc triển khai:

- Ngày quan sát thị trường phải nhỏ hơn ngày forecast origin.
- Không sử dụng quan sát thị trường cùng ngày hoặc trong tương lai.
- FX quá bảy ngày được đánh dấu missing.
- Giá mục tiêu không bị thay đổi trong quá trình alignment.
- Preprocessing được fit trên training data.
- Giá thực tế của kỳ hiện tại chỉ được cập nhật sau khi dự báo kỳ đó.

Kết quả alignment:

| Nội dung | Kết quả |
|---|---:|
| Số bản ghi trước alignment | 1.148 |
| Số bản ghi sau alignment | 1.148 |
| Brent date violations | 0 |
| FX date violations | 0 |
| Brent missing | 6 |
| FX missing | 15 |

Historical market data chưa có trường `available_at`. Vì vậy, cơ chế alignment hiện tại là historical prior-day proxy, chưa phải xác minh Point-in-Time đầy đủ.

## 6. SARIMAX

### 6.1. Cấu hình ban đầu

| Tham số | Giá trị |
|---|---|
| Order | (1, 1, 1) |
| Seasonal order | (0, 0, 0, 0) |
| Maximum iterations | 200 |
| Minimum training samples | 30 |
| Exogenous variables | Brent, USD/VND |
| Missing value strategy | Training median |
| Scaling | StandardScaler |

SARIMAX được huấn luyện riêng theo từng sản phẩm nhiên liệu.

Median và scaler chỉ được fit trên training data của từng fold.

### 6.2. Walk-forward prediction

Mô hình dự báo một bước tại mỗi kỳ điều chỉnh. Sau khi dự báo, giá thực tế được cập nhật vào lịch sử và trạng thái mô hình mà không tối ưu lại tham số.

### 6.3. Fallback

Khi không đủ lịch sử hoặc không thể sử dụng mô hình, hệ thống sử dụng:

- Naive Persistence nếu sản phẩm đã có giá lịch sử.
- Global Median của training data nếu chưa có lịch sử sản phẩm.

## 7. XGBoost

### 7.1. Cấu hình ban đầu

| Tham số | Giá trị |
|---|---|
| Objective | reg:squarederror |
| n_estimators | 200 |
| max_depth | 4 |
| learning_rate | 0.05 |
| subsample | 0.8 |
| colsample_bytree | 0.8 |
| min_child_weight | 3 |
| reg_alpha | 0.0 |
| reg_lambda | 1.0 |
| random_state | 42 |

Các tham số trên là cấu hình khởi tạo, chưa được hyperparameter tuning.

### 7.2. Feature Engineering

XGBoost sử dụng FoldFeaturePipeline của T22 kết hợp với:

- Price lags: 1, 2, 3 và 5.
- Rolling windows: 3, 5 và 7.
- Brent và USD/VND.
- Các đặc trưng lịch sử của Brent và USD/VND.
- Brent quy đổi sang VND.
- One-hot encoding cho product ID.

Giá mục tiêu hiện tại và các biến phụ thuộc trực tiếp vào kết quả điều chỉnh hiện tại không được đưa vào feature matrix.

Missing values được xử lý bằng cơ chế native NaN của XGBoost.

### 7.3. Walk-forward prediction

Feature pipeline, product encoder và mô hình được fit trên training data của từng fold.

Lịch sử giá được cập nhật sau mỗi kỳ dự báo. Mô hình và encoder không được fit lại trong validation fold.

Các sản phẩm chưa xuất hiện trong training data sử dụng fallback.

## 8. Benchmark Results

### 8.1. Expanding Window

| Model | MAE | RMSE | MAPE (%) |
|---|---:|---:|---:|
| Naive Persistence | 374.6027 | 499.6872 | 1.9030 |
| Seasonal Naive | 378.1686 | 508.3078 | 1.9218 |
| SARIMAX | 366.1894 | 485.1459 | 1.8579 |
| XGBoost | 384.1748 | 510.8679 | 1.9547 |

### 8.2. Rolling Window

| Model | MAE | RMSE | MAPE (%) |
|---|---:|---:|---:|
| Naive Persistence | 383.8275 | 557.7303 | 1.9548 |
| Seasonal Naive | 387.3934 | 565.4667 | 1.9736 |
| SARIMAX | 380.8285 | 552.4375 | 1.9356 |
| XGBoost | 420.8405 | 589.1787 | 2.1525 |

Các kết quả trên sử dụng metric scope `t25_compatible`, giữ nguyên đơn vị theo dataset nguồn.

### 8.3. Nhận xét sơ bộ

SARIMAX giảm MAE so với Naive Persistence khoảng 2.2459% trên Expanding Window và 0.7813% trên Rolling Window.

XGBoost với cấu hình ban đầu chưa vượt qua Naive Persistence.

Đây là kết quả kiểm chứng mô hình ban đầu, không phải kết luận lựa chọn mô hình chính thức.

### 8.4. Unit sensitivity

Đơn vị đo của sản phẩm `fuel_oil_35s` cần được xác minh từ nguồn dữ liệu.

Benchmark cung cấp thêm metric scope `excluding_fuel_oil` để đánh giá độ nhạy của kết quả khi loại trừ sản phẩm này.

Thứ hạng MAE của bốn mô hình không thay đổi trong hai evaluation modes khi loại trừ fuel oil.

## 9. Fallback Analysis

| Model | Total | Direct | Fallback | Fallback rate |
|---|---:|---:|---:|---:|
| SARIMAX | 1032 | 904 | 128 | 12.40% |
| XGBoost | 1032 | 956 | 76 | 7.36% |

| Fallback reason | SARIMAX | XGBoost |
|---|---:|---:|
| Cold start – Global Median | 6 | 6 |
| Cold start – Naive Persistence | 70 | 70 |
| Insufficient History | 52 | 0 |

Metrics chính được tính trên toàn bộ dự báo hợp lệ, bao gồm fallback.

## 10. Baseline Compatibility

Hai baseline của T25 được chạy lại trên cùng dataset snapshot và validation folds.

- Advanced model predictions: 2.064.
- Baseline predictions: 2.064.
- Total comparison predictions: 4.128.
- Mỗi mô hình có 1.032 dự báo trên hai evaluation modes.
- Evaluation keys và actual targets khớp giữa bốn mô hình.
- Không phát hiện sai khác về previous actual price (`y_prev`).

## 11. Testing

| Test module | Passed |
|---|---:|
| SARIMAX | 12 |
| XGBoost | 15 |
| Market Alignment | 9 |
| Feature Engineering | 15 |
| T25 Benchmark | 1 |
| Model Benchmark | 12 |
| Model Comparison artifacts | 12 |
| Total | 76 |

Kết quả kiểm thử trên Windows:

```text
76 passed in 17.98s
```

Đây là bộ kiểm thử liên quan đến T30 và các module phụ thuộc, bao gồm kiểm thử tích hợp trên report artifacts.

Toàn bộ unit test suite của dự án chưa được xác nhận PASS do các collector sử dụng module `fcntl`, không được hỗ trợ trên Windows.

## 12. Reproduction

Từ project root, sử dụng Python environment đã cài đặt các dependencies cần thiết và processed dataset run tương ứng.

```bash
python -m pip install -e .
python -m pip install scikit-learn statsmodels xgboost pytest
```

Chạy benchmark:

```bash
python -m petrotwin.evaluation.model_benchmark --run-id 28b22922e761cb08a8d8 --output-dir reports/t30
```

Chạy comparison:

```bash
python -m petrotwin.evaluation.model_comparison
```

Chạy bộ kiểm thử liên quan:

```bash
python -m pytest tests/unit/test_sarimax.py tests/unit/test_market_alignment.py tests/unit/test_xgboost.py tests/unit/test_feature_engineering.py tests/unit/test_benchmark_t25.py tests/unit/test_model_benchmark.py tests/unit/test_model_comparison.py -q
```

Model Comparison artifact tests yêu cầu các file CSV đã được tạo trong `reports/t30`.

## 13. Output Artifacts

| File | Nội dung |
|---|---|
| oof_predictions.csv | SARIMAX và XGBoost predictions |
| baseline_oof_predictions.csv | T25 baseline predictions |
| comparison_oof_predictions.csv | Combined predictions |
| metrics_per_fold.csv | Metrics theo fold |
| metrics_per_product.csv | Metrics theo sản phẩm |
| metrics_pooled.csv | Pooled metrics |
| metrics_summary.csv | Tổng hợp metrics giữa các folds |
| fallback_summary.csv | Fallback statistics |
| comparison_pooled.csv | So sánh tổng hợp bốn mô hình |
| comparison_per_fold.csv | So sánh theo fold |
| comparison_per_product.csv | So sánh theo sản phẩm |
| metadata.json | Dataset, configuration, library versions và limitations |

## 14. Limitations

1. Historical market availability timestamps chưa đầy đủ.
2. Forecast origin là thời điểm mô phỏng, không phải live event-driven trigger.
3. Đơn vị đo fuel oil cần xác minh.
4. Kết quả sử dụng một processed dataset snapshot cố định.
5. Fallback được sử dụng đối với sản phẩm thiếu lịch sử.
6. Chưa xác nhận toàn bộ test suite trên Linux hoặc CI.
7. Chưa thực hiện hyperparameter tuning.
8. Final Test 2026 chưa được sử dụng.

## 15. Conclusion

T30 đã triển khai SARIMAX và XGBoost với cấu hình ban đầu, tích hợp quy trình feature engineering, validation và fallback.

Hai mô hình đã hoàn thành benchmark trên tám validation splits và được đối chiếu với baseline T25.

Kết quả triển khai là nền tảng cho các task tiếp theo. Hyperparameter tuning, lựa chọn mô hình chính thức, explainability và model packaging được giữ ngoài phạm vi T30.