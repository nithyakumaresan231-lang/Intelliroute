import axios, { AxiosError } from "axios";
import type {
  ApiErrorInfo,
  BenchmarkReport,
  BenchmarkRunListResponse,
  ChatCompletionRequest,
  ChatCompletionResponse,
  HealthReport,
  ModelListResponse,
  RequestDetailResponse,
  RequestListResponse,
  ResourceSnapshot,
} from "../types/api";

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || "/api/v1").replace(
  /\/+$/,
  "",
);

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 120_000,
  headers: {
    "Content-Type": "application/json",
  },
});

export function extractApiError(error: unknown): ApiErrorInfo {
  if (axios.isAxiosError(error)) {
    const axiosErr = error as AxiosError<{
      error?: { code?: string; message?: string; request_id?: string | null };
    }>;
    const status = axiosErr.response?.status;
    const envelope = axiosErr.response?.data?.error;
    const retryAfter =
      (axiosErr.response?.headers?.["retry-after"] as string | undefined) ?? null;

    if (envelope?.message) {
      return {
        message: envelope.message,
        code: envelope.code || `http_${status ?? "error"}`,
        requestId: envelope.request_id ?? null,
        status,
        retryAfter,
      };
    }

    if (axiosErr.code === "ECONNABORTED") {
      return {
        message: "Request timed out while waiting for the gateway response.",
        code: "client_timeout",
        status,
      };
    }

    if (!axiosErr.response) {
      return {
        message: "Unable to reach the IntelliRoute backend API.",
        code: "network_error",
      };
    }

    return {
      message: axiosErr.message || "Unexpected API error.",
      code: `http_${status ?? "error"}`,
      status,
      retryAfter,
    };
  }

  if (error instanceof Error) {
    return {
      message: error.message,
      code: "unexpected_error",
    };
  }

  return {
    message: "An unknown error occurred.",
    code: "unknown_error",
  };
}

export async function fetchHealth(): Promise<HealthReport> {
  const { data } = await apiClient.get<HealthReport>("/health");
  return data;
}

export async function fetchReadiness(): Promise<{
  httpStatus: number;
  report: HealthReport;
}> {
  const response = await apiClient.get<HealthReport>("/health/ready", {
    validateStatus: (status) => status === 200 || status === 503,
  });
  return {
    httpStatus: response.status,
    report: response.data,
  };
}

export async function fetchModels(params?: {
  includeDisabled?: boolean;
  verifyLive?: boolean;
}): Promise<ModelListResponse> {
  const { data } = await apiClient.get<ModelListResponse>("/models", {
    params: {
      include_disabled: params?.includeDisabled ?? false,
      verify_live: params?.verifyLive ?? false,
    },
  });
  return data;
}

export async function createChatCompletion(
  payload: ChatCompletionRequest,
): Promise<ChatCompletionResponse> {
  const { data } = await apiClient.post<ChatCompletionResponse>(
    "/chat/completions",
    payload,
  );
  return data;
}

export async function fetchRequests(params?: {
  limit?: number;
  offset?: number;
  status?: string;
  model?: string;
  policy?: string;
}): Promise<RequestListResponse> {
  const { data } = await apiClient.get<RequestListResponse>("/requests", {
    params: {
      limit: params?.limit ?? 20,
      offset: params?.offset ?? 0,
      ...(params?.status ? { status: params.status } : {}),
      ...(params?.model ? { model: params.model } : {}),
      ...(params?.policy ? { policy: params.policy } : {}),
    },
  });
  return data;
}

export async function fetchRequestDetail(
  requestId: string,
): Promise<RequestDetailResponse> {
  const { data } = await apiClient.get<RequestDetailResponse>(
    `/requests/${encodeURIComponent(requestId)}`,
  );
  return data;
}

export async function fetchCurrentResources(
  forcePersist = false,
): Promise<ResourceSnapshot> {
  const { data } = await apiClient.get<ResourceSnapshot>("/resources/current", {
    params: forcePersist ? { force_persist: true } : undefined,
  });
  return data;
}

export async function fetchBenchmarkRuns(): Promise<BenchmarkRunListResponse> {
  const { data } = await apiClient.get<BenchmarkRunListResponse>("/benchmarks/runs");
  return data;
}

export async function fetchBenchmarkRunDetail(runId: string): Promise<BenchmarkReport> {
  const { data } = await apiClient.get<BenchmarkReport>(
    `/benchmarks/runs/${encodeURIComponent(runId)}`,
  );
  return data;
}
