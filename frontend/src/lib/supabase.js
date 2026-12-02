import { createClient } from '@supabase/supabase-js';

const url = import.meta.env.VITE_SUPABASE_URL;
const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY;

export const isSupabaseConfigured = Boolean(url && anonKey);

const REMEMBER_KEY = 'intellispeak.rememberMe';
const REMEMBER_UNTIL_KEY = 'intellispeak.rememberUntil';
export const REMEMBER_DAYS = 30;

// FR1.3 Remember me. When chosen, the session lives in localStorage (survives
// browser restarts) for up to 30 days. Otherwise it lives in sessionStorage and
// ends when the browser tab closes.
export function setRememberMe(remember) {
  window.localStorage.setItem(REMEMBER_KEY, remember ? '1' : '0');
  if (remember) {
    window.localStorage.setItem(REMEMBER_UNTIL_KEY, String(Date.now() + REMEMBER_DAYS * 86_400_000));
  } else {
    window.localStorage.removeItem(REMEMBER_UNTIL_KEY);
  }
}

function rememberMe() {
  return window.localStorage.getItem(REMEMBER_KEY) === '1';
}

// True when a remembered session has passed its 30-day limit and must end.
export function rememberedSessionExpired(now = Date.now()) {
  if (!rememberMe()) return false;
  const until = Number(window.localStorage.getItem(REMEMBER_UNTIL_KEY));
  return !until || now > until;
}

const authStorage = {
  getItem: (key) => window.localStorage.getItem(key) ?? window.sessionStorage.getItem(key),
  setItem: (key, value) => {
    const [keep, drop] = rememberMe()
      ? [window.localStorage, window.sessionStorage]
      : [window.sessionStorage, window.localStorage];
    keep.setItem(key, value);
    drop.removeItem(key);
  },
  removeItem: (key) => {
    window.localStorage.removeItem(key);
    window.sessionStorage.removeItem(key);
  },
};

export const supabase = createClient(url || 'http://localhost:54321', anonKey || 'missing-anon-key', {
  auth: {
    storage: authStorage,
    persistSession: true,
    autoRefreshToken: true,
    detectSessionInUrl: true,
  },
});
