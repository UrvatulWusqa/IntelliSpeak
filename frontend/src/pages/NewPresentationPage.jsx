import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, ChevronDown, Lightbulb, ShieldCheck } from 'lucide-react';
import { usePageMeta } from '../components/PageMeta';
import FormField, { Alert } from '../components/FormField';
import StepHeader from '../components/content/StepHeader';
import ChipGroup from '../components/content/ChipGroup';
import ThemePicker from '../components/content/ThemePicker';
import UsageHint from '../components/content/UsageHint';
import useUsage, { remaining } from '../hooks/useUsage';
import { apiPost } from '../lib/api';
import {
  errorMessage, fieldErrors, invalidBriefLimitMessage, verdictMessage,
} from '../lib/errorMessages';
import {
  AUDIENCE_OPTIONS, DURATION_OPTIONS, GOALS, INITIAL_BRIEF, TONES, briefPayload, validateBrief,
} from '../lib/brief';
import { briefWordsState, loadBriefWords } from '../lib/briefRules';

const BREADCRUMB = [{ label: 'Presentations', to: '/presentations' }, { label: 'New presentation' }];
// A field's error shows once the user pauses typing, leaves the field or tries to send.
const SHOW_ERROR_AFTER_MS = 700;
const samePayload = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// M2-2: the brief. Creating the outline uses 1 AI generation (FR2.2.1, FR2.2.2).
// The brief is checked as the user types (once the word lists have loaded, or
// without them if they don't arrive within 5 seconds: the server checks again)
// and is sent only when it passes. The AI's check may still stop it: the server then
// answers 200 with a verdict (invalid, needs_clarification or rejected) instead
// of the outline. Briefs the server refuses have their own daily allowance (FR2.8.5).
export default function NewPresentationPage() {
  usePageMeta({ title: 'New presentation', breadcrumb: BREADCRUMB });
  const navigate = useNavigate();
  const { usage, refresh } = useUsage();
  const [form, setForm] = useState(INITIAL_BRIEF);
  const [shown, setShown] = useState({}); // fields whose errors are visible
  const [serverErrors, setServerErrors] = useState({});
  const [formError, setFormError] = useState('');
  const [clarify, setClarify] = useState(null); // { reason, suggestions, payload } from the AI
  const [moreOpen, setMoreOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [words, setWords] = useState(briefWordsState()); // the word lists: loading, ready or unavailable
  const timers = useRef({});
  const clarifyRef = useRef(null);
  const outOfGenerations = remaining(usage, 'generation') === 0;
  const invalid = usage?.invalid_briefs;
  const atInvalidLimit = Boolean(invalid && invalid.used >= invalid.limit);

  const found = useMemo(() => (words === 'loading' ? {} : validateBrief(form)), [form, words]);
  const valid = words !== 'loading' && Object.keys(found).length === 0;
  const errors = Object.fromEntries(Object.keys(shown).map((f) => [f, found[f] ?? serverErrors[f]]));

  useEffect(() => () => Object.values(timers.current).forEach(clearTimeout), []);
  useEffect(() => {
    let live = true;
    loadBriefWords().then((ok) => live && setWords(ok ? 'ready' : 'unavailable'));
    return () => { live = false; };
  }, []);
  useEffect(() => {
    if (clarify) clarifyRef.current?.focus();
  }, [clarify]);

  const show = (field) => setShown((s) => (s[field] ? s : { ...s, [field]: true }));
  const set = (field) => (value) => {
    setForm((f) => ({ ...f, [field]: value }));
    if (serverErrors[field]) setServerErrors((e) => ({ ...e, [field]: undefined }));
    clearTimeout(timers.current[field]);
    timers.current[field] = setTimeout(() => show(field), SHOW_ERROR_AFTER_MS);
  };
  const onInput = (field) => (e) => set(field)(e.target.value);
  const onBlur = (field) => () => show(field);

  // The AI's verdict (a 200, not an error): a question with suggestions, or a block.
  const showVerdict = (result, payload) => {
    if (result.status === 'needs_clarification') {
      setClarify({ reason: verdictMessage(result), suggestions: result.suggestions ?? [], payload });
    } else {
      setClarify(null);
      setFormError(verdictMessage(result));
    }
  };

  const send = async (payload) => {
    setFormError('');
    setBusy(true);
    try {
      const result = await apiPost('/api/content/presentations/outline', payload);
      if (result?.presentation_id) {
        navigate(`/presentations/${result.presentation_id}/outline`);
        return;
      }
      showVerdict(result ?? {}, payload);
    } catch (err) { // a real 4xx/5xx: rule codes go to their fields, anything else is a message
      const fields = fieldErrors(err);
      setServerErrors(fields);
      setShown((s) => ({ ...s, ...Object.fromEntries(Object.keys(fields).map((f) => [f, true])) }));
      setClarify(null);
      setFormError(Object.keys(fields).length ? errorMessage({ code: 'validation_error' }) : errorMessage(err));
    }
    refresh();
    setBusy(false);
  };

  const submit = (e) => {
    e.preventDefault();
    if (atInvalidLimit) return; // no new outline today (FR2.8.5)
    if (!valid) { // never sent, so it counts toward no limit
      setShown((s) => ({ ...s, ...Object.fromEntries(Object.keys(found).map((f) => [f, true])) }));
      if (found.notes) setMoreOpen(true);
      document.getElementById(Object.keys(found)[0])?.focus();
      return;
    }
    send(briefPayload(form));
  };

  const pickSuggestion = (topic) => {
    set('topic')(topic);
    setFormError('');
    document.getElementById('topic')?.focus();
  };

  // The AI's question stays while the topic is the one it flagged or one of its
  // suggestions; "Generate anyway" only for the exact brief it flagged.
  const topic = form.topic.trim();
  const showClarify = clarify && (topic === clarify.payload.topic || clarify.suggestions.includes(topic));
  const canGenerateAnyway = clarify && valid && samePayload(briefPayload(form), clarify.payload);
  const describedBy = (field) => (errors[field] ? `${field}-error` : undefined);
  let disabledReason = '';
  if (atInvalidLimit) disabledReason = 'New outlines are paused until tomorrow.';
  else if (words === 'loading') disabledReason = 'Getting the topic checks ready…';
  else if (!valid && !busy && !outOfGenerations) {
    disabledReason = topic ? 'Fix the fields above to create the outline.' : 'Enter your topic to create the outline.';
  }

  return (
    <div className="content-page content-narrow">
      <StepHeader step={1} title="What is your presentation about?">
        You will check an outline before any script is written.
      </StepHeader>

      <form className="brief-form" onSubmit={submit} noValidate>
        {formError && <Alert kind="error">{formError}</Alert>}
        {!formError && atInvalidLimit && (
          <Alert kind="warning">
            {invalidBriefLimitMessage(invalid.limit)}
          </Alert>
        )}

        <FormField id="topic" label="Topic" error={errors.topic}>
          <input id="topic" value={form.topic} onChange={onInput('topic')} onBlur={onBlur('topic')} maxLength={200}
            autoFocus placeholder="For example, the impact of social media on student mental health"
            aria-invalid={Boolean(errors.topic)} aria-describedby={describedBy('topic')} />
        </FormField>

        {showClarify && (
          <section className="clarify-panel" aria-labelledby="clarify-title" tabIndex={-1} ref={clarifyRef}>
            <h2 id="clarify-title" className="clarify-title">
              <Lightbulb size={18} aria-hidden="true" /> The AI needs a clearer topic
            </h2>
            {clarify.reason && <p className="clarify-reason">{clarify.reason}</p>}
            {clarify.suggestions.length > 0 && (
              <>
                <p className="small muted" id="clarify-suggestions">Try one of these (it fills in the topic):</p>
                <div className="chips" role="group" aria-labelledby="clarify-suggestions">
                  {clarify.suggestions.map((s) => (
                    <button key={s} type="button" className={`chip ${topic === s ? 'selected' : ''}`}
                      aria-pressed={topic === s} onClick={() => pickSuggestion(s)}>
                      {s}
                    </button>
                  ))}
                </div>
              </>
            )}
            {canGenerateAnyway && (
              <div className="clarify-anyway">
                <button type="button" className="btn btn-outline" disabled={busy || outOfGenerations || atInvalidLimit}
                  onClick={() => send(briefPayload(form, { skipAiCheck: true }))}>
                  Generate anyway
                </button>
                <span className="small muted">Uses 1 AI generation, with your topic as it is.</span>
              </div>
            )}
          </section>
        )}

        <div className="grid-2 form-grid">
          <FormField id="audience" label="Audience">
            <select id="audience" value={form.audience} onChange={onInput('audience')}>
              {AUDIENCE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </FormField>
          <FormField id="duration_min" label="Length" error={errors.duration_min}>
            <select id="duration_min" value={form.duration_min} onChange={onInput('duration_min')}
              onBlur={onBlur('duration_min')} aria-invalid={Boolean(errors.duration_min)}
              aria-describedby={describedBy('duration_min')}>
              {DURATION_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </FormField>
        </div>

        {form.audience === 'other' && (
          <FormField id="audience_other" label="Who is your audience?" error={errors.audience_other}
            hint="For example, hospital staff or Grade 9 students">
            <input id="audience_other" value={form.audience_other} onChange={onInput('audience_other')}
              onBlur={onBlur('audience_other')} maxLength={100} aria-invalid={Boolean(errors.audience_other)}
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
              <textarea id="notes" rows={4} value={form.notes} onChange={onInput('notes')} onBlur={onBlur('notes')}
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
          <div className="form-footer-hints">
            <UsageHint usage={usage} id="usage-hint" />
            {disabledReason && <span id="create-hint" className="small muted">{disabledReason}</span>}
          </div>
          <button type="submit" className="btn btn-primary btn-lg" disabled={busy || outOfGenerations || atInvalidLimit || !valid}
            aria-describedby={disabledReason ? 'usage-hint create-hint' : 'usage-hint'}>
            {busy ? 'Creating outline…' : <>Create outline <ArrowRight size={18} aria-hidden="true" /></>}
          </button>
        </div>
      </form>
    </div>
  );
}
