/**
 * Thin typed client for the ResolveAI API.
 * Auth (Bearer token) and workspace selection (X-Workspace-Id) are attached here once Phase 2 lands.
 */

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public requestId?: string,
  ) {
    super(message);
  }
}

type RequestOptions = Omit<RequestInit, "body"> & { body?: unknown; workspaceId?: string; token?: string };

export async function apiFetch<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const { body, workspaceId, token, headers, ...rest } = opts;
  const res = await fetch(`${API_URL}/api${path}`, {
    ...rest,
    headers: {
      Accept: "application/json",
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(workspaceId ? { "X-Workspace-Id": workspaceId } : {}),
      ...headers,
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  // Readiness returns a structured body with 503; let callers inspect it.
  if (!res.ok && !(res.status === 503 && path.startsWith("/health"))) {
    const err = data?.error ?? data?.detail ?? {};
    throw new ApiError(
      res.status,
      err.code ?? "http_error",
      err.message ?? (typeof err === "string" ? err : res.statusText),
      res.headers.get("X-Request-Id") ?? undefined,
    );
  }
  return data as T;
}

export type ReadinessCheck = { ok: boolean; [k: string]: unknown };
export type Readiness = { status: "ok" | "degraded"; checks: Record<string, ReadinessCheck> };

export const getReadiness = () => apiFetch<Readiness>("/health/ready", { cache: "no-store" });
