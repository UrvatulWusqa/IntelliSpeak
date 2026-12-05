import { supabase } from './supabase';

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');

export class ApiError extends Error {
  // `data` is the whole error body, e.g. `resets_at` on quota errors or `errors`
  // (field messages) on validation errors.
  constructor(message, { status, code, retryAfter, data } = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
    this.data = data ?? {};
  }
}

// Calls the FastAPI backend. Sends the signed-in user's Supabase access token
// unless `auth: false` is passed (for public endpoints such as sign-in).
export async function apiFetch(path, { auth = true, raw = false, ...options } = {}) {
  const headers = new Headers(options.headers);
  if (auth) {
    const { data } = await supabase.auth.getSession();
    const token = data.session?.access_token;
    if (token) headers.set('Authorization', `Bearer ${token}`);
  }
  if (options.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');

  let res;
  try {
    res = await fetch(`${API_BASE_URL}${path}`, { ...options, headers });
  } catch {
    throw new ApiError('Could not reach the IntelliSpeak server. Check your connection and try again.', {
      status: 0,
      code: 'network_error',
    });
  }

  if (raw && res.ok) return res; // file downloads read the body themselves
  const body = res.headers.get('content-type')?.includes('application/json') ? await res.json() : null;
  if (!res.ok) {
    const detail = typeof body?.detail === 'string' ? body.detail : `Request failed with status ${res.status}`;
    throw new ApiError(detail, {
      status: res.status,
      code: body?.code,
      retryAfter: Number(res.headers.get('retry-after')) || undefined,
      data: body,
    });
  }
  return body;
}

export const apiGet = (path) => apiFetch(path);

export const apiPost = (path, body) =>
  apiFetch(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) });

export const apiDelete = (path) => apiFetch(path, { method: 'DELETE' });

// Downloads a file the API returns (e.g. export.pptx) and saves it under the
// name the server gives in Content-Disposition.
export async function apiDownload(path, fallbackName = 'download') {
  const res = await apiFetch(path, { raw: true });
  const blob = await res.blob();
  const match = /filename="([^"]+)"/.exec(res.headers.get('content-disposition') || '');
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = match ? match[1] : fallbackName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
