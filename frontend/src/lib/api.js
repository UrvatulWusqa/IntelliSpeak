import { supabase } from './supabase';

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');

export class ApiError extends Error {
  constructor(message, { status, code, retryAfter } = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

// Calls the FastAPI backend. Sends the signed-in user's Supabase access token
// unless `auth: false` is passed (for public endpoints such as sign-in).
export async function apiFetch(path, { auth = true, ...options } = {}) {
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

  const body = res.headers.get('content-type')?.includes('application/json') ? await res.json() : null;
  if (!res.ok) {
    const detail = typeof body?.detail === 'string' ? body.detail : `Request failed with status ${res.status}`;
    throw new ApiError(detail, {
      status: res.status,
      code: body?.code,
      retryAfter: Number(res.headers.get('retry-after')) || undefined,
    });
  }
  return body;
}
