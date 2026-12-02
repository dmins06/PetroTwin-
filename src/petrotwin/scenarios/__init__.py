"""PetroTwin what-if scenario analysis."""

from petrotwin.scenarios.market_scenarios import (
    MarketScenarioGenerator,
)

from petrotwin.scenarios.scenario_engine import (
    ScenarioEngine,
)

from petrotwin.scenarios.bog_what_if import (
    BOGWhatIfEngine,
)

from petrotwin.scenarios.comparison import (
    summarize_market_scenarios,
    compare_model_sensitivity,
    calculate_market_interactions,
    summarize_bog_scenarios,
)

__all__ = [
    "MarketScenarioGenerator",
    "ScenarioEngine",
    "BOGWhatIfEngine",
    "summarize_market_scenarios",
    "compare_model_sensitivity",
    "calculate_market_interactions",
    "summarize_bog_scenarios",
]