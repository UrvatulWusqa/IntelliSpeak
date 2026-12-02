import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { supabase, setRememberMe, rememberedSessionExpired } from '../lib/supabase';
import { apiFetch, ApiError } from '../lib/api';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [session, setSession] = useState(null);
  const [profile, setProfile] = useState(null);
  const [profileError, setProfileError] = useState(false);
  const [loading, setLoading] = useState(true);
  const [recoveryMode, setRecoveryMode] = useState(false);
  const loadedUserId = useRef(null);

  const loadProfile = useCallback(async (userId) => {
    if (!userId) {
      loadedUserId.current = null;
      setProfile(null);
      return null;
    }
    const { data, error } = await supabase.from('profiles').select('*').eq('id', userId).single();
    if (error) {
      console.error('Could not load profile', error.message);
      setProfileError(true);
      return null;
    }
    loadedUserId.current = userId;
    setProfileError(false);
    setProfile(data);
    return data;
  }, []);

  useEffect(() => {
    let active = true;

    (async () => {
      // FR1.3: a remembered session ends after 30 days.
      if (rememberedSessionExpired()) await supabase.auth.signOut({ scope: 'local' });
      const { data } = await supabase.auth.getSession();
      if (!active) return;
      setSession(data.session);
      await loadProfile(data.session?.user.id);
      if (active) setLoading(false);
    })();

    const { data: sub } = supabase.auth.onAuthStateChange((event, newSession) => {
      setSession(newSession);
      if (event === 'PASSWORD_RECOVERY') setRecoveryMode(true);
      const userId = newSession?.user.id ?? null;
      // Supabase re-sends SIGNED_IN when a tab regains focus. Reloading the
      // profile then would wipe unsaved edits on the Profile page, so only
      // reload when the user actually changed or their account was updated.
      const userChanged = userId !== loadedUserId.current;
      if (event === 'SIGNED_OUT' || event === 'USER_UPDATED' || (event === 'SIGNED_IN' && userChanged)) {
        // Defer so we don't call Supabase inside its own callback.
        setTimeout(() => loadProfile(userId), 0);
      }
    });

    return () => {
      active = false;
      sub.subscription.unsubscribe();
    };
  }, [loadProfile]);

  const value = useMemo(
    () => ({
      session,
      user: session?.user ?? null,
      profile,
      profileError,
      loading,
      recoveryMode,
      setRecoveryMode,
      refreshProfile: () => loadProfile(session?.user.id),
      setProfile,

      // FR1.1, FR1.7: sign-in goes through the backend, which enforces the lockout.
      signIn: async ({ email, password, remember, captchaToken }) => {
        try {
          const tokens = await apiFetch('/api/auth/login', {
            auth: false,
            method: 'POST',
            body: JSON.stringify({ email, password, captcha_token: captchaToken || null }),
          });
          setRememberMe(remember);
          const { error } = await supabase.auth.setSession({
            access_token: tokens.access_token,
            refresh_token: tokens.refresh_token,
          });
          if (error) return { error: new ApiError('Sign-in could not be completed. Please try again.') };
          return { error: null };
        } catch (err) {
          return { error: err };
        }
      },

      // FR1.6, FR15.17
      signUp: async ({ email, password, fullName, captchaToken }) => {
        const { data, error } = await supabase.auth.signUp({
          email,
          password,
          options: {
            data: { full_name: fullName },
            emailRedirectTo: `${window.location.origin}/dashboard`,
            captchaToken: captchaToken || undefined,
          },
        });
        if (error) return { data, error };
        // With email confirmation on, Supabase answers a repeat sign-up with a
        // placeholder user that has no identities instead of an error.
        if (data.user && Array.isArray(data.user.identities) && data.user.identities.length === 0) {
          return {
            data,
            error: new ApiError('An account with this email already exists. Sign in or reset your password.', {
              code: 'email_taken',
            }),
          };
        }
        return { data, error: null };
      },

      signInWithGoogle: async () => {
        setRememberMe(true);
        return supabase.auth.signInWithOAuth({
          provider: 'google',
          // Back to /login: on success it forwards to the dashboard; on failure
          // it can show the error Supabase puts in the URL.
          options: { redirectTo: `${window.location.origin}/login` },
        });
      },

      sendPasswordReset: async (email, captchaToken) =>
        supabase.auth.resetPasswordForEmail(email, {
          redirectTo: `${window.location.origin}/reset-password`,
          captchaToken: captchaToken || undefined,
        }),

      updatePassword: async (password) => supabase.auth.updateUser({ password }),
      signOut: async () => supabase.auth.signOut(),
    }),
    [session, profile, profileError, loading, recoveryMode, loadProfile],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
