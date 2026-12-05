import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CircleCheck, FilePlus2, PenLine, Video } from 'lucide-react';
import { supabase } from '../lib/supabase';
import { FOCUS_AREAS } from '../lib/constants';
import { pickNextStep } from '../lib/nextStep';
import { formatHHMM, useCooldown } from './CooldownIndicator';

const PRESENTATION_COLUMNS = 'id, title, status, job_progress, job_label, updated_at';

function useNextStepData(userId) {
  const [presentations, setPresentations] = useState([]);
  const [coaching, setCoaching] = useState({ exercises: [], focusAreas: [] });
  const [state, setState] = useState('loading'); // loading | ready | error

  const load = useCallback(async () => {
    setState('loading');
    const [decks, exercises, areas] = await Promise.all([
      supabase.from('presentations').select(PRESENTATION_COLUMNS).order('updated_at', { ascending: false }).limit(100),
      supabase.from('user_exercises').select('focus_area, completed_at'),
      supabase.from('user_focus_areas').select('area, rank'),
    ]);
    if (decks.error || exercises.error || areas.error) return setState('error');
    setPresentations(decks.data);
    setCoaching({ exercises: exercises.data, focusAreas: areas.data });
    setState('ready');
  }, []);

  useEffect(() => {
    if (!userId) return undefined;
    load();
    // Script progress arrives live (spec 4.4); apply each change without reloading.
    const channel = supabase
      .channel(`next-step-presentations:${userId}`)
      .on('postgres_changes', { event: '*', schema: 'public', table: 'presentations', filter: `user_id=eq.${userId}` },
        ({ eventType, new: row, old }) => {
          setPresentations((list) => {
            const rest = list.filter((p) => p.id !== (row?.id ?? old?.id));
            return eventType === 'DELETE' ? rest : [row, ...rest];
          });
        })
      .subscribe();
    return () => {
      supabase.removeChannel(channel);
    };
  }, [userId, load]);

  return { presentations, ...coaching, state, reload: load };
}

function StepLayout({ icon: Icon, title, children, actions }) {
  return (
    <section className="card next-step" aria-labelledby="next-step-heading">
      <span className="quick-icon" aria-hidden="true"><Icon size={20} /></span>
      <div className="next-step-body">
        <p className="eyebrow">Next step</p>
        <h2 id="next-step-heading">{title}</h2>
        {children}
      </div>
      {actions && <div className="next-step-actions">{actions}</div>}
    </section>
  );
}

function PractiseAction({ presentationId }) {
  const { active, remaining } = useCooldown();
  if (active) {
    return (
      <>
        <button type="button" className="btn btn-primary" disabled aria-describedby="next-step-locked">
          <Video size={16} aria-hidden="true" /> Start practice
        </button>
        <span id="next-step-locked" className="small muted">Available in {formatHHMM(remaining)}</span>
      </>
    );
  }
  return (
    <Link to={`/practice?presentation=${presentationId}`} className="btn btn-primary">
      <Video size={16} aria-hidden="true" /> Start practice
    </Link>
  );
}

// FR2.7.3, spec 8.4: one card with the most useful action right now.
export default function NextStepCard({ userId, sessions, sessionsLoading }) {
  const { presentations, exercises, focusAreas, state, reload } = useNextStepData(userId);

  if (state === 'loading' || sessionsLoading) {
    return (
      <section className="card next-step" aria-label="Next step" aria-busy="true">
        <span className="quick-icon skeleton" aria-hidden="true" />
        <div className="next-step-body">
          <span className="skeleton skeleton-line short" />
          <span className="skeleton skeleton-line" />
        </div>
      </section>
    );
  }

  if (state === 'error') {
    return (
      <StepLayout icon={FilePlus2} title="We couldn’t load your next step"
        actions={<button type="button" className="btn btn-outline" onClick={reload}>Try again</button>}>
        <p className="muted small">Check your connection, then try again.</p>
      </StepLayout>
    );
  }

  const step = pickNextStep({ presentations, sessions, exercises, focusAreas });

  if (step.kind === 'generating') {
    const { id, title, job_progress: progress, job_label: label } = step.presentation;
    return (
      <StepLayout icon={PenLine} title="Your script is being written"
        actions={<Link to={`/presentations/${id}`} className="btn btn-outline">View progress</Link>}>
        <p className="muted small" aria-live="polite">“{title}” · {label || 'Getting started'}</p>
        <div className="score-bar thin" role="progressbar" aria-label={`Writing the script for ${title}`}
          aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}>
          <span style={{ width: `${progress}%` }} />
        </div>
      </StepLayout>
    );
  }

  if (step.kind === 'practise') {
    const { id, title } = step.presentation;
    return (
      <StepLayout icon={Video} title={`Practise “${title}”`} actions={<PractiseAction presentationId={id} />}>
        <p className="muted small">Your script is ready. Rehearse it to get feedback on your delivery.</p>
      </StepLayout>
    );
  }

  if (step.kind === 'exercises') {
    const area = (FOCUS_AREAS[step.area] ?? step.area).toLowerCase();
    return (
      <StepLayout icon={CircleCheck}
        title={`${step.left} ${step.left === 1 ? 'exercise' : 'exercises'} left for ${area}`}
        actions={<Link to="/exercises" className="btn btn-primary">Open exercises</Link>}>
        <p className="muted small">Short drills picked for your focus areas.</p>
      </StepLayout>
    );
  }

  return (
    <StepLayout icon={FilePlus2} title={step.first ? 'Create your first presentation' : 'Create a new presentation'}
      actions={(
        <>
          <Link to="/presentations/import" className="btn btn-outline">Import PPTX</Link>
          <Link to="/presentations/new" className="btn btn-primary">New presentation</Link>
        </>
      )}>
      <p className="muted small">Give a topic and an audience, and AI drafts an outline and a script timed to your slot.</p>
    </StepLayout>
  );
}
