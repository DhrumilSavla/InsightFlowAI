/* Typed client for the InsightFlow FastAPI backend. Tokens are bearer JWTs kept in localStorage. */

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1").replace(/\/$/, "");
const TOKEN_KEY = "insightflow.token";

export class ApiError extends Error {
  status: number;
  code: string;
  details?: unknown;
  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export const tokenStore = {
  get: () => (typeof window === "undefined" ? null : window.localStorage.getItem(TOKEN_KEY)),
  set: (t: string) => window.localStorage.setItem(TOKEN_KEY, t),
  clear: () => window.localStorage.removeItem(TOKEN_KEY),
};

let onUnauthorized: (() => void) | null = null;
export function setUnauthorizedHandler(fn: (() => void) | null) {
  onUnauthorized = fn;
}

type Options = Omit<RequestInit, "body"> & { body?: unknown; query?: Record<string, string | number | undefined | null> };

async function request<T>(path: string, opts: Options = {}): Promise<T> {
  const { body, query, headers, ...rest } = opts;
  const url = new URL(API_URL + path);
  if (query) {
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, String(v));
  }
  const h = new Headers(headers);
  const token = tokenStore.get();
  if (token) h.set("Authorization", `Bearer ${token}`);
  let payload: BodyInit | undefined;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) {
    h.set("Content-Type", "application/json");
    payload = JSON.stringify(body);
  }
  let res: Response;
  try {
    res = await fetch(url, { ...rest, headers: h, body: payload });
  } catch {
    throw new ApiError(0, "network_error", "Cannot reach the InsightFlow API. Is the backend running?");
  }
  if (res.status === 401 && token) {
    tokenStore.clear();
    onUnauthorized?.();
  }
  if (!res.ok) {
    let code = "http_error";
    let message = `Request failed (${res.status})`;
    let details: unknown;
    try {
      const data = await res.json();
      code = data?.error?.code ?? code;
      message = data?.error?.message ?? message;
      details = data?.error?.details;
      if (Array.isArray(details) && details.length && code === "validation_error") {
        const first = details[0] as { msg?: string; loc?: string[] };
        if (first?.msg) message = `${first.msg.replace(/^Value error, /, "")}`;
      }
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(res.status, code, message, details);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  get: <T>(path: string, query?: Options["query"]) => request<T>(path, { method: "GET", query }),
  post: <T>(path: string, body?: unknown) => request<T>(path, { method: "POST", body }),
  put: <T>(path: string, body?: unknown) => request<T>(path, { method: "PUT", body }),
  patch: <T>(path: string, body?: unknown) => request<T>(path, { method: "PATCH", body }),
  del: <T>(path: string) => request<T>(path, { method: "DELETE" }),
  /** Authenticated file download (reports are protected, so a plain <a href> cannot be used). */
  async download(path: string, fallbackName: string) {
    const token = tokenStore.get();
    const res = await fetch(API_URL + path, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
    if (!res.ok) {
      let msg = "Download failed.";
      try {
        msg = (await res.json())?.error?.message ?? msg;
      } catch {}
      throw new ApiError(res.status, "download_failed", msg);
    }
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") || "";
    const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
    const name = match ? decodeURIComponent(match[1]) : fallbackName;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  },
};

export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  if (e instanceof Error) return e.message;
  return "Something went wrong.";
}

/** Poll a background task until it completes or fails. */
export async function waitForTask(taskId: string, { intervalMs = 800, timeoutMs = 300_000 } = {}) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const t = await api.get<{ status: string; error: string | null; result: Record<string, unknown> | null }>(`/tasks/${taskId}/status`);
    if (t.status === "COMPLETED") return t;
    if (t.status === "FAILED") throw new ApiError(422, "task_failed", t.error || "Processing failed.");
    await new Promise((r) => setTimeout(r, intervalMs));
  }
  throw new ApiError(408, "timeout", "Processing is taking longer than expected.");
}
