# Hướng dẫn Tái lập Kết quả (Reproducibility Guide)

1. **Runtime chuẩn**: Sử dụng `/usr/bin/python3.13` (`Python 3.13.15`) khớp [requirements.json](file:///home/dmin/PetroTwin-/artifacts/models/petrotwin-m4-v1/requirements.json) (`scikit-learn 1.9.0`, `pandas 3.0.3`, `numpy 2.5.1`, `xgboost 3.4.1`, `shap 0.54.1`, `statsmodels 0.15.0`).
2. **Xác minh tính toàn vẹn gói mô hình T35**:
   ```bash
   PYTHONPATH=.:src /usr/bin/python3.13 -c "from petrotwin.models.packaging.loader import load_model_package; pkg = load_model_package('artifacts/models/petrotwin-m4-v1', trusted=True); print(pkg.package_id, pkg.package_version)"
   ```
3. **Tái lập kiểm toán độc lập T42**:
   ```bash
   PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.evaluation.independent_reconciliation
   ```
4. **Tái lập kiểm thử hồi quy toàn bộ repository**:
   ```bash
   PYTHONPATH=.:src /usr/bin/python3.13 -m pytest -q
   ```
5. **Tái lập kiểm tra lint (Ruff)**:
   ```bash
   .venv/bin/ruff check src/petrotwin/db/ backend/app/ dashboard/ src/petrotwin/evaluation/independent_reconciliation.py src/petrotwin/models/explainability/explanation_layer.py src/petrotwin/monitoring/ tests/unit/test_tidb_database_layer.py tests/unit/test_deployment_and_frontend_contract.py
   ```
