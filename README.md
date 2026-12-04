<div align="center">

<img src="frontend/public/petrotwin-logo.jpg" alt="PetroTwin Orbital Energy" width="220" />

# PetroTwin

### Vietnamese Fuel Price Intelligence & Forecasting Platform

A data and machine-learning platform for tracking Vietnamese retail fuel prices, monitoring global market drivers, and exploring next-period price scenarios.

[Live Dashboard](https://petro-twin-three.vercel.app/) · [API](https://petrotwin-api.onrender.com/docs) · [API Readiness](https://petrotwin-api.onrender.com/ready) · [Repository](https://github.com/dmins06/PetroTwin-)

</div>

---

## Overview

PetroTwin brings together domestic fuel-price observations, Brent crude benchmarks, and USD/VND exchange-rate data in one forecasting and monitoring workflow.

The platform provides:

- A dashboard for current supported fuel prices and market inputs.
- Forecast scenarios with and without assumed BOG spending.
- Model explanations and scenario context when available.
- API access to products, forecasts, history, and monitoring metrics.
- Forecast logging and reconciliation against subsequently published prices.
- Automated source-change detection and data ingestion through GitHub Actions.

PetroTwin is a research and decision-support project. Forecasts and BOG scenarios are estimates—not official price announcements, investment advice, or guaranteed outcomes.

## Product Flow

```mermaid
flowchart LR
    A["Market sources<br/>COMECO · FRED/EIA · SBV/Algolab"] --> B["GitHub Actions<br/>Change detection"]
    B -->|Source fingerprint changed| C["Event-driven collector"]
    C --> D["Validate, normalize<br/>and publish"]
    D --> E[("TiDB Cloud<br/>MySQL-compatible")]
    E --> F["Verified model package<br/>Forecast · BOG scenarios · XAI"]
    F --> G["FastAPI service<br/>Render"]
    E --> G
    G --> H["Next.js dashboard<br/>Vercel"]
    E --> I["Actual-price reconciliation"]
    I --> J["Forecast monitoring<br/>MAE · RMSE · freshness"]
    J --> G
```

### Data and inference lifecycle

1. A lightweight GitHub Actions workflow checks configured market sources for meaningful changes.
2. When a source changes, the event-driven workflow collects, validates, and publishes data.
3. The pipeline updates TiDB Cloud and maintains reproducible source snapshots.
4. The API reads current observations and serves dashboard and forecast endpoints.
5. Forecasts are associated with model and input metadata for traceability.
6. When official actual prices become available, reconciliation updates forecast-monitoring metrics.

Dashboard freshness depends on the upstream collection and publication schedule. It is not a tick-by-tick market feed.

## Technology Stack

| Area | Technologies |
|---|---|
| Frontend | Next.js 15, React 19, TypeScript, Tailwind CSS |
| Backend API | Python, FastAPI, Uvicorn |
| Data and features | Pandas, NumPy |
| Forecasting | SARIMAX, XGBoost, scikit-learn, statsmodels |
| Explainability | SHAP |
| Model packaging | Joblib, manifest and dependency verification |
| Database | TiDB Cloud (MySQL-compatible), SQLAlchemy, PyMySQL |
| Automation | GitHub Actions, scheduled change detection, repository dispatch |
| Hosting | Vercel (frontend), Render (API) |
| Quality | pytest, Ruff, TypeScript checks, Vitest |

Runtime versions and dependency pins are maintained in `pyproject.toml`, `frontend/package.json`, and `render.yaml`.

## Forecasting and Governance

The model package supports next-adjustment-event forecasting and related scenario outputs. The API contract includes:

- A primary forecast and available backup/fallback behavior.
- Estimated BOG spending probability and illustrative with-/without-BOG scenarios.
- XAI explanation data when supported by the active package.
- Model package/version and input provenance for traceability.

Model selection, package verification, and retraining are governed separately from routine data updates. A successful collector run does not itself mean the model was retrained. SHAP explanations describe model attribution; they do not establish causality. BOG outputs are conditional scenarios, not verified policy outcomes.

See [docs/MODEL_CARD.md](docs/MODEL_CARD.md), [docs/MODELING.md](docs/MODELING.md), and [docs/T40_MLOps_Workflow.md](docs/T40_MLOps_Workflow.md).

## Repository Structure

```text
.
├── backend/app/                  # FastAPI routes, schemas, and service layer
├── configs/                      # Non-secret collector, model, and MLOps settings
├── database/mysql/                # MySQL/TiDB schema and migrations
├── docs/                          # API, data, modeling, and operations documentation
├── frontend/                      # Next.js dashboard
│   ├── public/                    # Public frontend assets
│   └── src/                       # App routes, components, and API client
├── notebooks/                     # Exploratory and model experiments
├── src/petrotwin/                 # Data, collectors, DB, models, and pipeline package
├── tests/                         # Unit and integration tests
├── .github/workflows/             # Change detector and data-update workflows
├── pyproject.toml                 # Python package and optional dependencies
└── render.yaml                    # Render API service configuration
```

For module ownership and development workflow, see [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md).

## API

Interactive OpenAPI documentation is available at [`/docs`](https://petrotwin-api.onrender.com/docs).

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/health` | Liveness and basic service health |
| `GET` | `/ready` | Readiness and model-package status |
| `GET` | `/status` | Detailed service and MLOps status |
| `GET` | `/api/v1/products` | Supported products and latest market observations |
| `POST` | `/api/v1/forecast` | Forecast, scenario, and available explanation output |
| `GET` | `/api/v1/forecasts/history` | Historical actuals and forecast series |
| `GET` | `/api/v1/monitoring/metrics` | Reconciliation, error, freshness, and monitoring metrics |
| `POST` | `/api/v1/monitoring/reconcile` | Reconcile forecasts against available actual prices |

API behavior and request/response contracts are documented in [docs/T43_API_Specification.md](docs/T43_API_Specification.md).

## Getting Started

### Prerequisites

- Git
- Python 3.11 or newer
- Node.js 22 for the frontend

### Backend

From the repository root:

```bash
python -m venv .venv

# macOS/Linux
source .venv/bin/activate

# Windows PowerShell
# .venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -e ".[api,models,mysql,dev,collectors]"
```

Copy `.env.example` to `.env` and configure only the services needed for local development. Leave TiDB settings empty to use the configured local-development path. Never commit `.env` or credentials.

Start the API:

```bash
uvicorn backend.app.main:app --reload --host 0.0.0.0 --port 8000
```

Local API documentation: <http://127.0.0.1:8000/docs>

### Frontend

In a second terminal:

```bash
cd frontend
npm ci
```

Copy `frontend/.env.example` to `frontend/.env.local`. For local development, set the API URL to:

```dotenv
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
```

Run the frontend:

```bash
npm run dev
```

Open <http://localhost:3000>.

## Quality Checks

From the repository root:

```bash
pytest
ruff check .
```

For frontend checks:

```bash
cd frontend
npm run typecheck
npm test
npm run build
```

## Deployment

- **Frontend:** Vercel, rooted at `frontend/`.
- **Backend:** Render Web Service configured by `render.yaml`.
- **Database:** Existing TiDB Cloud instance; it is not provisioned by this repository's Render Blueprint.
- **Data automation:** GitHub Actions workflows under `.github/workflows/`.

Configure secrets in the relevant hosting or GitHub settings—not in source files. Use `.env.example` as a list of variable names, never as a place to store real credentials. Render injects the service port at runtime.

The API service uses a free Render instance in the current deployment configuration. Free instances may sleep when idle and can take time to wake; the first request after inactivity may be slower.

## Data Integrity and Limitations

- Preserve source provenance, units, effective timestamps, and update-run metadata.
- Distinguish observed prices from forecasts and hypothetical scenarios.
- Do not bridge missing time periods or present stale observations as live quotes.
- Unknown BOG labels are not treated as verified zero-spending labels.
- Forecasts may be affected by limited history, source delays, policy changes, and market behavior.
- Model explanations are not causal claims.
- The platform is not a substitute for official price notices.

## Security

- Never commit database passwords, API tokens, or populated environment files.
- Use least-privilege credentials for external integrations.
- Keep database and model artifacts intact unless a reviewed change explicitly requires otherwise.
- Do not run migrations against production without reviewing the migration and obtaining approval.

## Documentation

- [Project structure](docs/PROJECT_STRUCTURE.md)
- [Data dictionary](docs/DATA_DICTIONARY.md)
- [Database guide](docs/M2_DATABASE_GUIDE.md)
- [Modeling](docs/MODELING.md)
- [Model card](docs/MODEL_CARD.md)
- [MLOps workflow](docs/T40_MLOps_Workflow.md)
- [Forecast monitoring](docs/T41_Forecast_Monitoring.md)
- [API specification](docs/T43_API_Specification.md)
- [Event-driven ingestion](docs/EVENT_DRIVEN_INGESTION.md)

## License

No license file was present in the repository when this README was prepared. Unless a license is added, all rights remain with the repository owner and reuse is not automatically granted.
