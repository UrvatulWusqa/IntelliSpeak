import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, ChevronDown, ShieldCheck } from 'lucide-react';
import { usePageMeta } from '../components/PageMeta';
import FormField, { Alert } from '../components/FormField';
import StepHeader from '../components/content/StepHeader';
import ChipGroup from '../components/content/ChipGroup';
import ThemePicker from '../components/content/ThemePicker';
import UsageHint from '../components/content/UsageHint';
import useUsage, { remaining } from '../hooks/useUsage';
import { apiPost } from '../lib/api';
import { errorMessage, fieldErrors } from '../lib/errorMessages';
import {
  AUDIENCE_OPTIONS, GOALS, INITIAL_BRIEF, TONES, briefPayload, validateBrief,
} from '../lib/brief';

const BREADCRUMB = [{ label: 'Presentations', to: '/presentations' }, { label: 'New presentation' }];

// M2-2: the brief. Creating the outline uses 1 AI generation (FR2.2.1, FR2.2.2).
export default function NewPresentationPage() {
  usePageMeta({ title: 'New presentation', breadcrumb: BREADCRUMB });
  const navigate = useNavigate();
  const { usage, refresh } = useUsage();
  const [form, setForm] = useState(INITIAL_BRIEF);
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState('');
  const [moreOpen, setMoreOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const outOfGenerations = remaining(usage, 'generation') === 0;

  const set = (field) => (value) => {
    setForm((f) => ({ ...f, [field]: value }));
    if (errors[field]) setErrors((e) => ({ ...e, [field]: undefined }));
  };
  const onInput = (field) => (e) => set(field)(e.target.value);

  const submit = async (e) => {
    e.preventDefault();
    setFormError('');
    const found = validateBrief(form);
    setErrors(found);
    if (Object.keys(found).length) {
      if (found.notes) setMoreOpen(true);
      document.getElementById(Object.keys(found)[0])?.focus();
      return;
    }
    setBusy(true);
    try {
      const { presentation_id: id } = await apiPost('/api/content/presentations/outline', briefPayload(form));
      navigate(`/presentations/${id}/outline`);
    } catch (err) {
      setErrors(fieldErrors(err));
      setFormError(errorMessage(err));
      refresh();
      setBusy(false);
    }
  };

  const describedBy = (field) => (errors[field] ? `${field}-error` : undefined);

  return (
    <div className="content-page content-narrow">
      <StepHeader step={1} title="What is your presentation about?">
        You will check an outline before any script is written.
      </StepHeader>

      <form className="brief-form" onSubmit={submit} noValidate>
        {formError && <Alert kind="error">{formError}</Alert>}

        <FormField id="topic" label="Topic" error={errors.topic}>
          <input id="topic" value={form.topic} onChange={onInput('topic')} maxLength={200} autoFocus
            placeholder="For example, the impact of social media on student mental health"
            aria-invalid={Boolean(errors.topic)} aria-describedby={describedBy('topic')} />
        </FormField>

        <div className="grid-2 form-grid">
          <FormField id="audience" label="Audience">
            <select id="audience" value={form.audience} onChange={onInput('audience')}>
              {AUDIENCE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </FormField>
          <FormField id="duration_min" label="Length in minutes" error={errors.duration_min}>
            <input id="duration_min" type="number" inputMode="numeric" min={2} max={30} step={1}
              value={form.duration_min} onChange={onInput('duration_min')}
              aria-invalid={Boolean(errors.duration_min)} aria-describedby={describedBy('duration_min')} />
          </FormField>
        </div>

        {form.audience === 'other' && (
          <FormField id="audience_other" label="Who is your audience?" error={errors.audience_other}
            hint="For example, hospital staff or Grade 9 students">
            <input id="audience_other" value={form.audience_other} onChange={onInput('audience_other')} maxLength={100}
              aria-invalid={Boolean(errors.audience_other)}
              aria-describedby={describedBy('audience_other') ?? 'audience_other-hint'} />
          </FormField>
        )}

        <ChipGroup id="goal" label="Goal" options={GOALS} value={form.goal} onChange={set('goal')} error={errors.goal} />

        <div className="disclosure">
          <button type="button" className="disclosure-toggle" aria-expanded={moreOpen} aria-controls="more-options"
            onClick={() => setMoreOpen((o) => !o)}>
            More options: tone, slide theme, points to include
            <ChevronDown size={16} aria-hidden="true" className={moreOpen ? 'flip' : undefined} />
          </button>
          <div id="more-options" hidden={!moreOpen}>
            <FormField id="tone" label="Tone">
              <select id="tone" value={form.tone} onChange={onInput('tone')}>
                {TONES.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            </FormField>
            <ThemePicker value={form.theme} onChange={set('theme')} />
            <FormField id="notes" label="Points you want included" error={errors.notes}
              hint={`${form.notes.trim().length} / 1,000 characters`}>
              <textarea id="notes" rows={4} value={form.notes} onChange={onInput('notes')}
                aria-invalid={Boolean(errors.notes)} aria-describedby={describedBy('notes') ?? 'notes-hint'} />
            </FormField>
          </div>
        </div>

        <p className="small muted privacy-note">
          <ShieldCheck size={16} aria-hidden="true" />
          <span>
            Your brief is sent to Google’s Gemini AI to write the outline, with your skill level and the skills you want to
            improve. Your name and email are not sent. On the free plan, Google may use prompts to improve its products.
          </span>
        </p>

        <div className="form-footer">
          <UsageHint usage={usage} id="usage-hint" />
          <button type="submit" className="btn btn-primary btn-lg" disabled={busy || outOfGenerations}
            aria-describedby="usage-hint">
            {busy ? 'Creating outline…' : <>Create outline <ArrowRight size={18} aria-hidden="true" /></>}
          </button>
        </div>
      </form>
    </div>
  );
}
