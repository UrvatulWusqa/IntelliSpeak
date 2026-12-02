import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { useToast } from '../components/Toast';
import FormField, { Alert } from '../components/FormField';
import AuthLayout from '../components/AuthLayout';
import PasswordInput, { PasswordRules } from '../components/PasswordInput';
import { passwordError } from '../lib/password';

export default function ResetPasswordPage() {
  const { session, loading, updatePassword, setRecoveryMode } = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [touched, setTouched] = useState({});
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  const errors = {
    password: passwordError(password),
    confirm: !confirm ? 'Confirm your new password.' : confirm !== password ? 'Passwords do not match.' : '',
  };

  if (loading) return null;

  if (!session) {
    return (
      <AuthLayout title="Link expired" subtitle="This reset link is invalid or has already been used">
        <Alert kind="warning">Reset links work once and expire after an hour. Please request a new one.</Alert>
        <p className="auth-switch"><Link to="/forgot-password">Request a new link</Link></p>
      </AuthLayout>
    );
  }

  const onSubmit = async (e) => {
    e.preventDefault();
    setTouched({ password: true, confirm: true });
    setError('');
    if (errors.password || errors.confirm) return;
    setSaving(true);
    const { error: err } = await updatePassword(password);
    setSaving(false);
    if (err) {
      return setError(
        /different|same/i.test(err.message)
          ? 'Choose a password that is different from your current one.'
          : 'Your password could not be updated. Please try again.',
      );
    }
    setRecoveryMode(false);
    toast('Password updated.');
    navigate('/dashboard', { replace: true });
  };

  return (
    <AuthLayout title="Choose a new password" subtitle="Use a password you don't use anywhere else">
      {error && <Alert kind="error">{error}</Alert>}
      <form onSubmit={onSubmit} noValidate className="auth-form">
        <FormField id="password" label="New password" error={touched.password ? errors.password || undefined : undefined}>
          <PasswordInput id="password" autoComplete="new-password" value={password} placeholder="New password"
            onChange={(e) => setPassword(e.target.value)} onBlur={() => setTouched((t) => ({ ...t, password: true }))}
            invalid={Boolean(touched.password && errors.password)} describedBy="password-rules" />
          <PasswordRules id="password-rules" password={password} />
        </FormField>
        <FormField id="confirm" label="Confirm new password" error={touched.confirm ? errors.confirm || undefined : undefined}>
          <PasswordInput id="confirm" autoComplete="new-password" value={confirm} placeholder="Confirm new password"
            onChange={(e) => setConfirm(e.target.value)} onBlur={() => setTouched((t) => ({ ...t, confirm: true }))}
            invalid={Boolean(touched.confirm && errors.confirm)} />
        </FormField>
        <button className="btn btn-primary btn-block btn-lg" disabled={saving}>
          {saving ? 'Saving…' : 'Update password'}
        </button>
      </form>
    </AuthLayout>
  );
}
