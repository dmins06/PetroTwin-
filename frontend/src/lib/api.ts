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

const DEFAULT_TIMEOUT_MS = 65_000;
const LONG_TIMEOUT_MS = 90_000;

function isTransientColdStartError(err: unknown): boolean {
  if (!(err instanceof PetroTwinApiError)) {
    return false;
  }
  return (
    err.code === "TIMEOUT" ||
    err.code === "NETWORK_ERROR" ||
    err.code === "HTTP_502" ||
    err.code === "HTTP_503" ||
    err.code === "HTTP_504"
  );
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function requestJson<T>(
  path: string,
  options: RequestInit = {},
  timeoutMs = DEFAULT_TIMEOUT_MS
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
  wakeUpHealth: async (maxAttempts = 2, retryDelayMs = 2000): Promise<HealthResponse> => {
    let lastError: unknown;
    for (let attempt = 1; attempt <= Math.max(1, maxAttempts); attempt += 1) {
      try {
        return await requestJson<HealthResponse>("/health", {}, DEFAULT_TIMEOUT_MS);
      } catch (err) {
        lastError = err;
        if (attempt < maxAttempts && isTransientColdStartError(err)) {
          await sleep(retryDelayMs);
          continue;
        }
        throw err;
      }
    }
    throw lastError;
  },
  getReady: async (): Promise<{ ok: boolean; status: number; body: ReadyResponse }> => {
    const baseUrl = resolveApiBaseUrl();
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), DEFAULT_TIMEOUT_MS);
    try {
      const res = await fetch(`${baseUrl}/ready`, {
        cache: "no-store",
        signal: controller.signal,
      });
      const body = (await res.json().catch(() => null)) as ReadyResponse | null;
      if (!body || typeof body !== "object") {
        throw new PetroTwinApiError(
          `HTTP ${res.status} error from PetroTwin API`,
          res.status,
          `HTTP_${res.status}`
        );
      }
      return { ok: res.ok, status: res.status, body };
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
  },
  getStatus: () => requestJson<StatusResponse>("/status"),
  getProducts: () => requestJson<ProductsOverviewResponse>("/api/v1/products"),
  createForecast: (payload: ForecastRequest) =>
    requestJson<ForecastResponse>(
      "/api/v1/forecast",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      LONG_TIMEOUT_MS
    ),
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
    requestJson<Record<string, unknown>>(
      "/api/v1/monitoring/reconcile",
      {
        method: "POST",
        body: JSON.stringify({ tolerance_hours: toleranceHours }),
      },
      LONG_TIMEOUT_MS
    ),
  getReconciliationHistory: (limit = 50) =>
    requestJson<ReconciliationHistoryResponse>(
      `/api/v1/monitoring/reconciliation/history?limit=${limit}`
    ),
};
