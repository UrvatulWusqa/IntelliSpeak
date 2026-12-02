import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import FormField, { Alert } from '../components/FormField';
import AuthLayout from '../components/AuthLayout';
import Turnstile, { captchaEnabled } from '../components/Turnstile';
import { EMAIL_RE } from '../lib/constants';

// FR1.4, E15: the same message is shown whether or not the email is registered.
export default function ForgotPasswordPage() {
  const { sendPasswordReset } = useAuth();
  const captchaRef = useRef(null);
  const [email, setEmail] = useState('');
  const [touched, setTouched] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [captchaToken, setCaptchaToken] = useState(null);

  const fieldError = !email.trim() ? 'Email address is required.' : !EMAIL_RE.test(email.trim()) ? 'Enter a valid email address.' : '';
  const waitingForCaptcha = captchaEnabled && !captchaToken;

  const onSubmit = async (e) => {
    e.preventDefault();
    setTouched(true);
    setError('');
    if (fieldError || waitingForCaptcha) return;
    setSubmitting(true);
    const { error: err } = await sendPasswordReset(email.trim().toLowerCase(), captchaToken);
    setSubmitting(false);
    captchaRef.current?.reset();
    if (err && /rate|too many|security purposes/i.test(err.message)) {
      return setError('Too many requests. Please wait a few minutes and try again.');
    }
    if (err && /captcha/i.test(err.message)) return setError('The security check failed. Please complete it again.');
    setSent(true);
  };

  return (
    <AuthLayout title="Reset your password" subtitle="We will email you a link to choose a new one">
      {sent ? (
        <Alert kind="success">
          If an account exists for {email.trim()}, a reset link is on its way. The link works once and expires after an hour.
        </Alert>
      ) : (
        <form onSubmit={onSubmit} noValidate className="auth-form">
          {error && <Alert kind="error">{error}</Alert>}
          <FormField id="email" label="Email address" error={touched ? fieldError || undefined : undefined}>
            <input id="email" type="email" autoComplete="email" placeholder="Email Address" value={email}
              onChange={(e) => setEmail(e.target.value)} onBlur={() => setTouched(true)}
              aria-invalid={Boolean(touched && fieldError)} />
          </FormField>
          <Turnstile ref={captchaRef} onToken={setCaptchaToken} onError={setError} />
          <button className="btn btn-primary btn-block btn-lg" disabled={submitting || waitingForCaptcha}>
            {submitting ? 'Sending…' : 'Send reset link'}
          </button>
        </form>
      )}
      <p className="auth-switch"><Link to="/login">Back to sign in</Link></p>
    </AuthLayout>
  );
}
