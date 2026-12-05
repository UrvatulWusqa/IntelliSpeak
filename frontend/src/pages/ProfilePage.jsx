import { useEffect, useState } from 'react';
import { Check } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { supabase } from '../lib/supabase';
import { useToast } from '../components/Toast';
import FormField, { Alert } from '../components/FormField';
import SignOutButton from '../components/SignOutButton';
import { EMAIL_RE, PRESENTATION_GOALS, SKILL_LEVELS, initials } from '../lib/constants';

const EDITABLE = [
  'full_name', 'role', 'institution', 'skill_level', 'presentation_goals',
  'concise_cues', 'practice_reminders', 'alert_pace', 'alert_filler_words', 'alert_pauses',
];

const TOGGLES = [
  { key: 'concise_cues', label: 'Concise coaching cues', description: 'Prioritize short, actionable recommendations.' },
  { key: 'practice_reminders', label: 'Practice reminders', description: 'Show gentle in-app reminders when you return.' },
  { key: 'alert_pace', label: 'Real-time alerts — Pace', description: 'Highlight pacing issues during rehearsal.' },
  { key: 'alert_filler_words', label: 'Real-time alerts — Filler words', description: 'Highlight filler words during rehearsal.' },
  { key: 'alert_pauses', label: 'Real-time alerts — Pauses', description: 'Highlight long pauses during rehearsal.' },
];

function toForm(profile, user) {
  return {
    email: user?.email ?? '',
    full_name: profile?.full_name ?? '',
    role: profile?.role ?? '',
    institution: profile?.institution ?? '',
    skill_level: profile?.skill_level ?? 'beginner',
    presentation_goals: profile?.presentation_goals ?? [],
    concise_cues: profile?.concise_cues ?? true,
    practice_reminders: profile?.practice_reminders ?? false,
    alert_pace: profile?.alert_pace ?? false,
    alert_filler_words: profile?.alert_filler_words ?? false,
    alert_pauses: profile?.alert_pauses ?? false,
  };
}

function Toggle({ id, label, description, checked, onChange }) {
  return (
    <div className="toggle-row">
      <div>
        <label htmlFor={id}><strong>{label}</strong></label>
        <p className="muted small" id={`${id}-desc`}>{description}</p>
      </div>
      <input id={id} type="checkbox" role="switch" className="switch" checked={checked}
        aria-describedby={`${id}-desc`} onChange={(e) => onChange(e.target.checked)} />
    </div>
  );
}

export default function ProfilePage() {
  const { profile, profileError, user, setProfile } = useAuth();
  const toast = useToast();
  const [initial, setInitial] = useState(() => toForm(profile, user));
  const [form, setForm] = useState(initial);
  const [touched, setTouched] = useState({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  // Reset the form only when the saved profile really changes (a save, or a
  // different user), never on routine auth refreshes, so edits are not lost.
  const version = `${profile?.id}:${profile?.updated_at}:${user?.email}`;
  useEffect(() => {
    const fresh = toForm(profile, user);
    setInitial(fresh);
    setForm(fresh);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version]);

  const errors = {
    full_name: !form.full_name.trim() ? 'Full name is required.' : form.full_name.length > 100 ? 'Use at most 100 characters.' : '',
    email: !EMAIL_RE.test(form.email.trim()) ? 'Enter a valid email address.' : '',
  };
  const dirty = JSON.stringify(form) !== JSON.stringify(initial);

  // Warn before leaving the page with unsaved changes.
  useEffect(() => {
    if (!dirty) return undefined;
    const warn = (e) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  const set = (key) => (value) => setForm((f) => ({ ...f, [key]: value }));
  const blur = (key) => () => setTouched((t) => ({ ...t, [key]: true }));
  const fieldError = (key) => (touched[key] ? errors[key] || undefined : undefined);

  const toggleGoal = (goal) =>
    setForm((f) => ({
      ...f,
      presentation_goals: f.presentation_goals.includes(goal)
        ? f.presentation_goals.filter((g) => g !== goal)
        : [...f.presentation_goals, goal],
    }));

  const onCancel = () => {
    setForm(initial);
    setTouched({});
    setError('');
  };

  const onSave = async (e) => {
    e.preventDefault();
    setTouched({ full_name: true, email: true });
    setError('');
    setNotice('');
    if (errors.full_name || errors.email) return;

    setSaving(true);
    const updates = Object.fromEntries(EDITABLE.map((k) => [k, form[k]]));
    updates.full_name = form.full_name.trim();
    updates.role = form.role.trim() || null;
    updates.institution = form.institution.trim() || null;

    const { data, error: err } = await supabase
      .from('profiles')
      .update(updates)
      .eq('id', user.id)
      .select()
      .single();

    if (err) {
      setSaving(false);
      return setError('Your changes could not be saved. Please try again.');
    }

    // Email changes go through Supabase Auth and need confirmation by email.
    const newEmail = form.email.trim().toLowerCase();
    if (newEmail !== (user.email || '').toLowerCase()) {
      const { error: emailErr } = await supabase.auth.updateUser({ email: newEmail });
      if (emailErr) {
        setError(
          /already|registered|exists/i.test(emailErr.message)
            ? 'Profile saved, but that email address is already used by another account.'
            : 'Profile saved, but the email address could not be changed. Please try again later.',
        );
      } else {
        setNotice(`Check ${newEmail} for a link to confirm your new email address. Until then, keep using ${user.email}.`);
      }
    }

    setSaving(false);
    setProfile(data);
    toast('Changes saved.');
  };

  if (!profile) {
    return (
      <Alert kind="error">
        {profileError ? 'Your profile could not be loaded. Please refresh the page.' : 'Loading your profile…'}
      </Alert>
    );
  }

  return (
    <form className="profile" onSubmit={onSave} noValidate>
      <div className="row-between">
        <div className="page-heading">
          <p className="eyebrow">Account</p>
          <h1>Settings</h1>
          <p className="muted">Manage your profile and coaching preferences.</p>
        </div>
        {/* The top bar has no account menu any more (FR2.7.2), so signing out lives here. */}
        <SignOutButton />
      </div>

      {error && <Alert kind="error">{error}</Alert>}
      {notice && <Alert kind="info">{notice}</Alert>}

      <section className="card" aria-labelledby="personal-heading">
        <div className="profile-summary">
          <div className="avatar avatar-lg" aria-hidden="true">{initials(profile.full_name, user.email)}</div>
          <div>
            <strong>{profile.full_name || 'Your name'}</strong>
            <p className="muted small">{profile.role || 'Add your role or field below'}</p>
          </div>
        </div>

        <h2 id="personal-heading">Personal information</h2>
        <div className="grid-2 form-grid">
          <FormField id="full_name" label="Full name" error={fieldError('full_name')}>
            <input id="full_name" autoComplete="name" value={form.full_name} maxLength={100}
              onChange={(e) => set('full_name')(e.target.value)} onBlur={blur('full_name')}
              aria-invalid={Boolean(fieldError('full_name'))} />
          </FormField>
          <FormField id="email" label="Email address" error={fieldError('email')}
            hint="Changing it sends a confirmation link to the new address.">
            <input id="email" type="email" autoComplete="email" value={form.email}
              onChange={(e) => set('email')(e.target.value)} onBlur={blur('email')}
              aria-invalid={Boolean(fieldError('email'))} />
          </FormField>
          <FormField id="role" label="Role or field">
            <input id="role" placeholder="e.g. Computer Science student" value={form.role} maxLength={100}
              onChange={(e) => set('role')(e.target.value)} />
          </FormField>
          <FormField id="institution" label="Institution">
            <input id="institution" placeholder="e.g. COMSATS University" value={form.institution} maxLength={150}
              onChange={(e) => set('institution')(e.target.value)} />
          </FormField>
        </div>

        <h3 id="skill-heading">Skill level</h3>
        <div className="chips" role="radiogroup" aria-labelledby="skill-heading">
          {SKILL_LEVELS.map((s) => {
            const on = form.skill_level === s.value;
            return (
              <label key={s.value} className={`chip ${on ? 'selected' : ''}`}>
                <input type="radio" name="skill_level" value={s.value} checked={on}
                  onChange={() => set('skill_level')(s.value)} />
                {on && <Check size={14} aria-hidden="true" />}
                {s.label}
              </label>
            );
          })}
        </div>
      </section>

      <section className="card" aria-labelledby="goals-heading">
        <h2 id="goals-heading">Presentation goals</h2>
        <p className="muted small" id="goals-desc">Choose the skills you want to prioritize. You can pick several.</p>
        <h3 id="categories-heading">Preferred feedback categories</h3>
        <div className="chips" role="group" aria-labelledby="categories-heading" aria-describedby="goals-desc">
          {PRESENTATION_GOALS.map((g) => {
            const on = form.presentation_goals.includes(g.value);
            return (
              <label key={g.value} className={`chip ${on ? 'selected' : ''}`}>
                <input type="checkbox" checked={on} onChange={() => toggleGoal(g.value)} />
                {on && <Check size={14} aria-hidden="true" />}
                {g.label}
              </label>
            );
          })}
        </div>

        <h2 className="section-gap" id="coaching-heading">Coaching preferences</h2>
        {TOGGLES.map((t) => (
          <Toggle key={t.key} id={t.key} label={t.label} description={t.description}
            checked={form[t.key]} onChange={set(t.key)} />
        ))}

        <div className="form-actions">
          <button type="button" className="btn btn-outline" onClick={onCancel} disabled={!dirty || saving}>Cancel</button>
          <button type="submit" className="btn btn-primary" disabled={!dirty || saving}>
            {saving ? 'Saving…' : 'Save Changes'}
          </button>
        </div>
      </section>
    </form>
  );
}
