
"""Explainability components for PetroTwin."""

from .explanation_layer import (
    build_automated_explanation,
    compute_fold_rank_stability,
    generate_shap_charts,
)
from .shap_explainer import (
    XGBoostSHAPExplainer,
    calculate_feature_group_importance,
    calculate_global_importance,
    get_feature_group,
)

__all__ = [
    "XGBoostSHAPExplainer",
    "build_automated_explanation",
    "calculate_feature_group_importance",
    "calculate_global_importance",
    "compute_fold_rank_stability",
    "generate_shap_charts",
    "get_feature_group",
]
