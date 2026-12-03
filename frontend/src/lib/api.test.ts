import { describe, expect, it, vi, afterEach } from "vitest";
import { petroTwinApi, PetroTwinApiError, resolveApiBaseUrl } from "./api";

describe("PetroTwin API client", () => {
  const origEnv = process.env.NEXT_PUBLIC_API_BASE_URL;

  afterEach(() => {
    process.env.NEXT_PUBLIC_API_BASE_URL = origEnv;
    vi.restoreAllMocks();
  });

  it("resolves NEXT_PUBLIC_API_BASE_URL and strips trailing slash", () => {
    process.env.NEXT_PUBLIC_API_BASE_URL = "https://petrotwin-api.onrender.com/";
    expect(resolveApiBaseUrl()).toBe("https://petrotwin-api.onrender.com");
  });

  it("parses structured backend error envelopes", async () => {
    process.env.NEXT_PUBLIC_API_BASE_URL = "https://petrotwin-api.onrender.com";
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 503,
        json: async () => ({
          error: {
            code: "SERVICE_UNAVAILABLE",
            message: "Model package not loaded.",
            details: {},
          },
        }),
      })
    );

    await expect(petroTwinApi.getHealth()).rejects.toThrow(PetroTwinApiError);
    await expect(petroTwinApi.getHealth()).rejects.toMatchObject({
      statusCode: 503,
      code: "SERVICE_UNAVAILABLE",
    });
  });

  it("posts unified forecast requests and preserves fallback metadata", async () => {
    process.env.NEXT_PUBLIC_API_BASE_URL = "https://petrotwin-api.onrender.com";
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({
          batch_id: "b-1",
          forecasts: [
            {
              product_id: "gasoline_e10_ron95_iii",
              used_fallback: true,
              fallback_reason: "insufficient_history",
            },
          ],
        }),
      })
    );

    const res = await petroTwinApi.createForecast({ persist_to_log: false });
    expect(res.forecasts[0].used_fallback).toBe(true);
    expect(res.forecasts[0].fallback_reason).toBe("insufficient_history");
  });
});
