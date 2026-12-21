import type {
  ForecastHistoryResponse,
  ForecastRequest,
  ForecastResponse,
  HealthResponse,
  LatestForecastsResponse,
  MonitoringMetricsResponse,
  ProductsOverviewResponse,
  ReadyResponse,
  ReconciliationHistoryResponse,
  StatusResponse,
} from "./types";

export class PetroTwinApiError extends Error {
  public readonly statusCode: number;
  public readonly code: string;

  constructor(message: string, statusCode: number, code = "API_ERROR") {
    super(message);
    this.name = "PetroTwinApiError";
    this.statusCode = statusCode;
    this.code = code;
  }
}

export function resolveApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  if (configured) {
    return configured.replace(/\/+$/, "");
  }
  if (typeof window !== "undefined" && window.location.hostname === "localhost") {
    return "http://127.0.0.1:8000";
  }
  throw new PetroTwinApiError(
    "Missing NEXT_PUBLIC_API_BASE_URL environment variable for production API requests.",
    0,
    "MISSING_API_BASE_URL"
  );
}

async function requestJson<T>(
  path: string,
  options: RequestInit = {},
  timeoutMs = 20000
): Promise<T> {
  const baseUrl = resolveApiBaseUrl();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const res = await fetch(`${baseUrl}${path}`, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...(options.headers ?? {}),
      },
      signal: controller.signal,
      cache: "no-store",
    });

    const payload = await res.json().catch(() => null);
    if (!res.ok) {
      const errObj = payload?.error;
      const msg =
        (typeof errObj?.message === "string" && errObj.message) ||
        (typeof payload?.detail === "string" && payload.detail) ||
        `HTTP ${res.status} error from PetroTwin API`;
      const code =
        (typeof errObj?.code === "string" && errObj.code) || `HTTP_${res.status}`;
      throw new PetroTwinApiError(msg, res.status, code);
    }
    return payload as T;
  } catch (err) {
    if (err instanceof PetroTwinApiError) {
      throw err;
    }
    if (err instanceof Error && err.name === "AbortError") {
      throw new PetroTwinApiError("PetroTwin API request timed out.", 504, "TIMEOUT");
    }
    throw new PetroTwinApiError(
      err instanceof Error ? err.message : "Network error contacting PetroTwin API.",
      0,
      "NETWORK_ERROR"
    );
  } finally {
    clearTimeout(timer);
  }
}

export const petroTwinApi = {
  getHealth: () => requestJson<HealthResponse>("/health"),
  getReady: async (): Promise<{ ok: boolean; status: number; body: ReadyResponse }> => {
    const baseUrl = resolveApiBaseUrl();
    const res = await fetch(`${baseUrl}/ready`, { cache: "no-store" });
    const body = (await res.json()) as ReadyResponse;
    return { ok: res.ok, status: res.status, body };
  },
  getStatus: () => requestJson<StatusResponse>("/status"),
  getProducts: () => requestJson<ProductsOverviewResponse>("/api/v1/products"),
  createForecast: (payload: ForecastRequest) =>
    requestJson<ForecastResponse>("/api/v1/forecast", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getLatestForecasts: (modelRole?: "primary" | "backup") => {
    const query = modelRole ? `?model_role=${encodeURIComponent(modelRole)}` : "";
    return requestJson<LatestForecastsResponse>(`/api/v1/forecasts/latest${query}`);
  },
  getForecastHistory: (productId?: string, limit = 500, officialTail = 500) => {
    const params = new URLSearchParams({
      limit: String(limit),
      official_tail: String(officialTail),
    });
    if (productId) params.set("product_id", productId);
    return requestJson<ForecastHistoryResponse>(`/api/v1/forecasts/history?${params}`);
  },
  getMonitoringMetrics: (productId?: string) => {
    const query = productId ? `?product_id=${encodeURIComponent(productId)}` : "";
    return requestJson<MonitoringMetricsResponse>(`/api/v1/monitoring/metrics${query}`);
  },
  runReconciliation: (toleranceHours = 48.0) =>
    requestJson<Record<string, unknown>>("/api/v1/monitoring/reconcile", {
      method: "POST",
      body: JSON.stringify({ tolerance_hours: toleranceHours }),
    }),
  getReconciliationHistory: (limit = 50) =>
    requestJson<ReconciliationHistoryResponse>(
      `/api/v1/monitoring/reconciliation/history?limit=${limit}`
    ),
};
