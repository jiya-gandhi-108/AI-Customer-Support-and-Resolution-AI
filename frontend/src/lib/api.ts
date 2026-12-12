/**
 * Typed client for the ResolveAI API (served same-origin under /api via a Next.js rewrite).
 * The access token lives in memory only; the refresh token is an httpOnly cookie.
 */

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public fields?: { field: string; message: string }[],
    public requestId?: string,
  ) {
    super(message);
  }
}

type Session = { token: string | null; workspaceId: string | null };
const session: Session = { token: null, workspaceId: null };
let refreshHandler: (() => Promise<string | null>) | null = null;
let refreshing: Promise<string | null> | null = null;

export function setSession(update: Partial<Session>) {
  Object.assign(session, update);
}
export function getSession(): Readonly<Session> {
  return session;
}
/** Registered by the AuthProvider: refreshes the access token, returns null when the session is gone. */
export function onUnauthorized(handler: () => Promise<string | null>) {
  refreshHandler = handler;
}

export type Query = Record<string, string | number | boolean | null | undefined | (string | number)[]>;

export function toQuery(q?: Query): string {
  if (!q) return "";
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => p.append(k, String(x)));
    else p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

type Options = Omit<RequestInit, "body"> & { body?: unknown; query?: Query; auth?: boolean; retry?: boolean };

export async function api<T>(path: string, opts: Options = {}): Promise<T> {
  const { body, query, auth = true, retry = true, headers, ...rest } = opts;
  const res = await fetch(`/api${path}${toQuery(query)}`, {
    credentials: "same-origin",
    ...rest,
    headers: {
      Accept: "application/json",
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(auth && session.token ? { Authorization: `Bearer ${session.token}` } : {}),
      ...(auth && session.workspaceId ? { "X-Workspace-Id": session.workspaceId } : {}),
      ...headers,
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (res.status === 401 && auth && retry && refreshHandler) {
    refreshing ??= refreshHandler().finally(() => {
      refreshing = null;
    });
    const token = await refreshing;
    if (token) return api<T>(path, { ...opts, retry: false });
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!res.ok && !(res.status === 503 && path.startsWith("/health"))) {
    const err = (data as { error?: { code?: string; message?: string; fields?: [] } } | null)?.error ?? {};
    throw new ApiError(
      res.status,
      err.code ?? "http_error",
      err.message ?? (res.status >= 500 ? "Something went wrong on our side. Please try again." : res.statusText),
      err.fields,
      res.headers.get("X-Request-Id") ?? undefined,
    );
  }
  return data as T;
}

export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  if (e instanceof Error) return e.message;
  return "Something went wrong";
}

export type ReadinessCheck = { ok: boolean; [k: string]: unknown };
export type Readiness = { status: "ok" | "degraded"; checks: Record<string, ReadinessCheck> };
export const getReadiness = () => api<Readiness>("/health/ready", { auth: false, cache: "no-store" });

/** Download an authenticated file (e.g. CSV export). */
export async function downloadFile(path: string, query: Query, filename: string) {
  const res = await fetch(`/api${path}${toQuery(query)}`, {
    headers: {
      ...(session.token ? { Authorization: `Bearer ${session.token}` } : {}),
      ...(session.workspaceId ? { "X-Workspace-Id": session.workspaceId } : {}),
    },
  });
  if (!res.ok) throw new ApiError(res.status, "download_failed", "Export failed");
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

/** Multipart upload (FormData) with auth headers and the same error handling as `api`. */
export async function upload<T>(path: string, form: FormData): Promise<T> {
  const res = await fetch(`/api${path}`, {
    method: "POST",
    body: form,
    headers: {
      ...(session.token ? { Authorization: `Bearer ${session.token}` } : {}),
      ...(session.workspaceId ? { "X-Workspace-Id": session.workspaceId } : {}),
    },
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = (data as { error?: { code?: string; message?: string } } | null)?.error ?? {};
    throw new ApiError(res.status, err.code ?? "http_error", err.message ?? res.statusText);
  }
  return data as T;
}

/** Authenticated file download (attachments): returns a Blob, never exposes the token in a URL. */
export async function apiBlob(path: string, retry = true): Promise<Blob> {
  const res = await fetch(`/api${path}`, {
    credentials: "same-origin",
    headers: {
      ...(session.token ? { Authorization: `Bearer ${session.token}` } : {}),
      ...(session.workspaceId ? { "X-Workspace-Id": session.workspaceId } : {}),
    },
  });
  if (res.status === 401 && retry && refreshHandler) {
    refreshing ??= refreshHandler().finally(() => { refreshing = null; });
    if (await refreshing) return apiBlob(path, false);
  }
  if (!res.ok) throw new ApiError(res.status, "download_failed", res.status === 404 ? "That file is no longer available." : "Couldn't download the file.");
  return res.blob();
}
