import type { Compare, Report } from "./types";

const TOKEN_KEY = "reviewmoa_token";
export const auth = {
  get: () => (typeof window === "undefined" ? null : localStorage.getItem(TOKEN_KEY)),
  set: (t: string, email: string) => { localStorage.setItem(TOKEN_KEY, t); localStorage.setItem("reviewmoa_email", email); },
  email: () => (typeof window === "undefined" ? null : localStorage.getItem("reviewmoa_email")),
  clear: () => { localStorage.removeItem(TOKEN_KEY); localStorage.removeItem("reviewmoa_email"); },
};

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const t = auth.get();
  const headers: Record<string, string> = { ...(init.headers as Record<string, string>) };
  if (init.body) headers["Content-Type"] = "application/json";
  if (t) headers.Authorization = `Bearer ${t}`;
  let res: Response;
  try {
    res = await fetch(`/api${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "서버에 연결할 수 없습니다. 백엔드가 실행 중인지 확인해 주세요.");
  }
  if (!res.ok) {
    let msg = `요청 실패 (${res.status})`;
    try { const j = await res.json(); if (typeof j.detail === "string") msg = j.detail; else if (Array.isArray(j.detail)) msg = "입력값을 확인해 주세요."; } catch { /* noop */ }
    throw new ApiError(res.status, msg);
  }
  return res.json();
}

export const search = (q: string, category?: string, refresh = false) =>
  api<Report>(`/search?q=${encodeURIComponent(q)}${category ? `&category=${category}` : ""}${refresh ? "&refresh=true" : ""}`);
export const getDetail = (id: number) => api<Report>(`/reports/${id}/detail`);
export const getCompare = (id: number) => api<Compare>(`/reports/${id}/compare`);
