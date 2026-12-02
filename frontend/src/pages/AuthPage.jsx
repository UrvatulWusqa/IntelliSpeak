import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { supabase } from '../lib/supabase';
import FormField, { Alert } from '../components/FormField';
import AuthLayout from '../components/AuthLayout';
import PasswordInput, { PasswordRules } from '../components/PasswordInput';
import Turnstile, { captchaEnabled } from '../components/Turnstile';
import { EMAIL_RE } from '../lib/constants';
import { passwordError } from '../lib/password';

function validate(mode, values) {
  const errors = {};
  if (mode === 'register' && !values.fullName.trim()) errors.fullName = 'Full name is required.';
  if (!values.email.trim()) errors.email = 'Email address is required.';
  else if (!EMAIL_RE.test(values.email.trim())) errors.email = 'Enter a valid email address.';
  if (mode === 'register') {
    const pwError = passwordError(values.password);
    if (pwError) errors.password = pwError;
    if (!values.confirm) errors.confirm = 'Confirm your password.';
    else if (values.confirm !== values.password) errors.confirm = 'Passwords do not match.';
  } else if (!values.password) {
    errors.password = 'Password is required.';
  }
  return errors;
}

function GoogleIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3 0 5.8 1.1 7.9 3l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3 0 5.8 1.1 7.9 3l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  );
}

// Errors Supabase puts in the URL when a Google sign-in is cancelled or fails.
function readOAuthError() {
  const params = new URLSearchParams(window.location.search);
  const hash = new URLSearchParams(window.location.hash.replace(/^#/, ''));
  const error = params.get('error') || hash.get('error');
  if (!error) return '';
  window.history.replaceState(null, '', window.location.pathname);
  return error === 'access_denied'
    ? 'Google sign-in was cancelled.'
    : 'Google sign-in could not be completed. Please try again or use email and password.';
}

export default function AuthPage({ mode }) {
  const isRegister = mode === 'register';
  const { signIn, signUp, signInWithGoogle } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const captchaRef = useRef(null);

  const [values, setValues] = useState({ fullName: '', email: '', password: '', confirm: '', remember: false });
  const [touched, setTouched] = useState({});
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState(null);
  const [notice, setNotice] = useState('');
  const [captchaToken, setCaptchaToken] = useState(null);
  const [resent, setResent] = useState(false);

  useEffect(() => {
    const oauthError = readOAuthError();
    if (oauthError) setFormError({ message: oauthError });
  }, []);

  // Reset the form when switching between sign-in and sign-up.
  useEffect(() => {
    setTouched({});
    setFormError(null);
    setNotice('');
  }, [mode]);

  const errors = validate(mode, values);
  const fieldError = (name) => (touched[name] ? errors[name] : undefined);
  const set = (name) => (e) =>
    setValues((v) => ({ ...v, [name]: e.target.type === 'checkbox' ? e.target.checked : e.target.value }));
  const blur = (name) => () => setTouched((t) => ({ ...t, [name]: true }));
  const waitingForCaptcha = captchaEnabled && !captchaToken;

  const onSubmit = async (e) => {
    e.preventDefault();
    setTouched({ fullName: true, email: true, password: true, confirm: true });
    setFormError(null);
    setResent(false);
    if (Object.keys(errors).length || waitingForCaptcha) return;

    setSubmitting(true);
    const email = values.email.trim().toLowerCase();
    try {
      if (isRegister) {
        const { data, error } = await signUp({
          email,
          password: values.password,
          fullName: values.fullName.trim(),
          captchaToken,
        });
        if (error) {
          setFormError({
            message: error.code === 'email_taken' ? error.message : friendlySignUpError(error.message),
            code: error.code,
          });
          return;
        }
        if (!data.session) {
          setNotice(`We sent a confirmation link to ${email}. Open it to activate your account, then sign in.`);
          return;
        }
        navigate('/dashboard', { replace: true });
      } else {
        const { error } = await signIn({ email, password: values.password, remember: values.remember, captchaToken });
        if (error) {
          setFormError({ message: error.message, code: error.code });
          return;
        }
        navigate(location.state?.from || '/dashboard', { replace: true });
      }
    } finally {
      setSubmitting(false);
      captchaRef.current?.reset(); // tokens are single-use
    }
  };

  const onResend = async () => {
    const { error } = await supabase.auth.resend({
      type: 'signup',
      email: values.email.trim().toLowerCase(),
      options: { emailRedirectTo: `${window.location.origin}/dashboard`, captchaToken: captchaToken || undefined },
    });
    captchaRef.current?.reset();
    if (error) setFormError({ message: 'The confirmation email could not be sent. Please try again in a few minutes.' });
    else setResent(true);
  };

  const onGoogle = async () => {
    setFormError(null);
    const { error } = await signInWithGoogle();
    if (error) setFormError({ message: 'Google sign-in is not available right now. Please use email and password.' });
  };

  return (
    <AuthLayout
      title={isRegister ? 'Create your account' : 'Welcome Back'}
      subtitle={isRegister ? 'Start practising with your AI presentation coach' : 'Sign in to continue your journey'}
    >
      {notice ? (
        <Alert kind="success">
          {notice} <Link to="/login">Go to sign in</Link>
        </Alert>
      ) : (
        <>
          {formError && (
            <Alert kind="error">
              {formError.message}{' '}
              {formError.code === 'account_locked' && <Link to="/forgot-password">Reset your password</Link>}
              {formError.code === 'email_taken' && <Link to="/login">Sign in</Link>}
              {formError.code === 'email_not_confirmed' && !resent && (
                <button type="button" className="link-button" onClick={onResend} disabled={waitingForCaptcha}>
                  Resend confirmation email
                </button>
              )}
            </Alert>
          )}
          {resent && <Alert kind="success">A new confirmation link is on its way.</Alert>}

          <form onSubmit={onSubmit} noValidate className="auth-form">
            {isRegister && (
              <FormField id="fullName" label="Full name" error={fieldError('fullName')}>
                <input id="fullName" autoComplete="name" placeholder="Full name" value={values.fullName}
                  onChange={set('fullName')} onBlur={blur('fullName')} aria-invalid={Boolean(fieldError('fullName'))} />
              </FormField>
            )}

            <FormField id="email" label="Email address" error={fieldError('email')}>
              <input id="email" type="email" autoComplete="email" placeholder="Email Address" value={values.email}
                onChange={set('email')} onBlur={blur('email')} aria-invalid={Boolean(fieldError('email'))} />
            </FormField>

            <FormField id="password" label="Password" error={fieldError('password')}>
              <PasswordInput
                id="password"
                placeholder="Password"
                autoComplete={isRegister ? 'new-password' : 'current-password'}
                value={values.password}
                onChange={set('password')}
                onBlur={blur('password')}
                invalid={Boolean(fieldError('password'))}
                describedBy={isRegister ? 'password-rules' : undefined}
              />
              {isRegister && <PasswordRules id="password-rules" password={values.password} />}
            </FormField>

            {isRegister && (
              <FormField id="confirm" label="Confirm password" error={fieldError('confirm')}>
                <PasswordInput id="confirm" placeholder="Confirm password" autoComplete="new-password"
                  value={values.confirm} onChange={set('confirm')} onBlur={blur('confirm')}
                  invalid={Boolean(fieldError('confirm'))} />
              </FormField>
            )}

            {!isRegister && (
              <div className="row-between auth-options">
                <label className="checkbox">
                  <input type="checkbox" checked={values.remember} onChange={set('remember')} /> Remember me
                </label>
                <Link to="/forgot-password">Forgot Password?</Link>
              </div>
            )}

            <Turnstile ref={captchaRef} onToken={setCaptchaToken} onError={(message) => setFormError({ message })} />

            <button type="submit" className="btn btn-primary btn-block btn-lg" disabled={submitting || waitingForCaptcha}>
              {submitting ? 'Please wait…' : isRegister ? 'Create account' : 'Sign in'}
            </button>
          </form>

          <div className="divider"><span>or</span></div>

          <button type="button" className="btn btn-outline btn-block btn-lg" onClick={onGoogle}>
            <GoogleIcon /> Continue with Google
          </button>

          <p className="auth-switch">
            {isRegister ? (
              <>Already have an account? <Link to="/login">Sign in</Link></>
            ) : (
              <>Don&apos;t have an account? <Link to="/register">Sign up</Link></>
            )}
          </p>
        </>
      )}
    </AuthLayout>
  );
}

function friendlySignUpError(message = '') {
  if (/password/i.test(message)) return 'This password is too weak. Follow the requirements below the field.';
  if (/captcha/i.test(message)) return 'The security check failed. Please complete it again.';
  if (/rate|too many|security purposes/i.test(message)) return 'Too many attempts. Please wait a few minutes and try again.';
  if (/already registered|already exists/i.test(message)) return 'An account with this email already exists. Sign in or reset your password.';
  return 'Your account could not be created. Please try again.';
}
