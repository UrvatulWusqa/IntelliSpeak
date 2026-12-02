import { forwardRef, useEffect, useImperativeHandle, useRef } from 'react';

// Cloudflare Turnstile CAPTCHA. Supabase checks the token on sign-in, sign-up
// and password reset once CAPTCHA protection is turned on in the dashboard
// (Authentication > Attack Protection). Leave VITE_TURNSTILE_SITE_KEY empty to
// turn the widget off. Each token works once, so call reset() after every use.
export const TURNSTILE_SITE_KEY = import.meta.env.VITE_TURNSTILE_SITE_KEY || '';
export const captchaEnabled = Boolean(TURNSTILE_SITE_KEY);

const SCRIPT_SRC = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
let scriptPromise;

function loadScript() {
  if (window.turnstile) return Promise.resolve(window.turnstile);
  if (!scriptPromise) {
    scriptPromise = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = SCRIPT_SRC;
      script.async = true;
      script.onload = () => resolve(window.turnstile);
      script.onerror = () => {
        scriptPromise = null;
        reject(new Error('Could not load the security check.'));
      };
      document.head.appendChild(script);
    });
  }
  return scriptPromise;
}

const Turnstile = forwardRef(function Turnstile({ onToken, onError }, ref) {
  const container = useRef(null);
  const widgetId = useRef(null);
  const callbacks = useRef({ onToken, onError });
  callbacks.current = { onToken, onError };

  useImperativeHandle(ref, () => ({
    reset() {
      callbacks.current.onToken(null);
      if (window.turnstile && widgetId.current != null) window.turnstile.reset(widgetId.current);
    },
  }));

  useEffect(() => {
    if (!captchaEnabled) return undefined;
    let cancelled = false;
    loadScript()
      .then((turnstile) => {
        if (cancelled || !container.current) return;
        widgetId.current = turnstile.render(container.current, {
          sitekey: TURNSTILE_SITE_KEY,
          theme: 'light',
          callback: (token) => callbacks.current.onToken(token),
          'expired-callback': () => callbacks.current.onToken(null),
          'error-callback': () => {
            callbacks.current.onToken(null);
            callbacks.current.onError?.('The security check could not load. Please refresh the page.');
          },
        });
      })
      .catch((err) => callbacks.current.onError?.(err.message));
    return () => {
      cancelled = true;
      if (window.turnstile && widgetId.current != null) window.turnstile.remove(widgetId.current);
      widgetId.current = null;
    };
  }, []);

  if (!captchaEnabled) return null;
  return <div className="captcha" ref={container} aria-label="Security check" />;
});

export default Turnstile;
