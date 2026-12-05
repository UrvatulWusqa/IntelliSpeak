import { useEffect, useRef, useState } from 'react';
import { Link, Navigate, useParams } from 'react-router-dom';
import { arrayMove } from '@dnd-kit/sortable';
import { ArrowRight, CircleCheck } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { usePageMeta } from '../components/PageMeta';
import { Alert } from '../components/FormField';
import ConfirmDialog from '../components/ConfirmDialog';
import StepHeader from '../components/content/StepHeader';
import JobProgress from '../components/content/JobProgress';
import OutlineList, { MAX_SLIDES, MIN_SLIDES } from '../components/content/OutlineList';
import SaveStatus from '../components/content/SaveStatus';
import UsageHint from '../components/content/UsageHint';
import usePresentation from '../hooks/usePresentation';
import useAutosave from '../hooks/useAutosave';
import useUsage, { remaining } from '../hooks/useUsage';
import { supabase } from '../lib/supabase';
import { apiPost } from '../lib/api';
import { errorMessage } from '../lib/errorMessages';
import { presentationPage, presentationPath } from '../lib/presentationStatus';

const CRUMB = { label: 'Presentations', to: '/presentations' };
const STRUCTURE_ERROR = 'That change could not be saved, so the outline was reloaded. Try again.';
const UNSAVED_ERROR = 'Your latest changes aren’t saved yet. Check your connection, then try again.';
const POLL_MS = 5000; // backup for Realtime while a job runs

// Title edits save through the autosaver, keyed "slideId:title" (spec 6.5).
async function saveTitle(key, title) {
  const [slideId] = key.split(':');
  const { error } = await supabase.from('presentation_slides').update({ title }).eq('id', slideId);
  if (error) throw error;
}

async function savePositions(presentationId, ordered) {
  const { error } = await supabase.rpc('reorder_slides', { p_presentation: presentationId, p_ordered: ordered.map((s) => s.id) });
  if (error) throw error;
}

// Shown instead of jumping to the editor when the script finished while this
// tab was in the background (agreed in Phase 4).
function ScriptReady({ presentation }) {
  return (
    <div className="content-page content-narrow">
      <section className="card script-ready" aria-labelledby="ready-heading">
        <CircleCheck size={32} aria-hidden="true" />
        <h1 id="ready-heading">Your script is ready</h1>
        <p className="muted">
          {presentation.slide_count} slides for “{presentation.title}”. Review it in the editor, then practise.
        </p>
        <Link to={presentationPath(presentation)} className="btn btn-primary btn-lg">
          Open the editor <ArrowRight size={18} aria-hidden="true" />
        </Link>
      </section>
    </div>
  );
}

function NotFound() {
  return (
    <div className="content-page content-narrow">
      <section className="card empty-state">
        <p><strong>We couldn’t find that presentation</strong></p>
        <p className="muted">It may have been deleted, or it belongs to another account.</p>
        <Link to="/presentations" className="btn btn-outline">Back to presentations</Link>
      </section>
    </div>
  );
}

// M2-3: check and edit the outline before the script is written (FR2.2.4, FR2.2.5).
export default function OutlinePage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { presentation, slides, setSlides, state, reload } = usePresentation(id);
  const { saver, status: saveStatus } = useAutosave(saveTitle);
  const { usage, refresh: refreshUsage } = useUsage();
  const [busy, setBusy] = useState(false); // a structure change is being saved
  const [error, setError] = useState('');
  const [focusId, setFocusId] = useState(null);
  const [confirming, setConfirming] = useState(false);
  const [regenerating, setRegenerating] = useState(false);
  const [starting, setStarting] = useState(false);
  // Set once a job is seen running here; then a finished job either jumps to the
  // editor (tab visible) or shows ScriptReady (tab hidden), decided once.
  const watching = useRef(false);
  const stayOnReady = useRef(null);
  if (presentation?.status === 'generating') watching.current = true;

  // Realtime pushes progress; polling and a reload on return cover a dropped connection.
  const generatingNow = presentation?.status === 'generating';
  useEffect(() => {
    if (!generatingNow) return undefined;
    const timer = setInterval(reload, POLL_MS);
    const onShow = () => document.visibilityState === 'visible' && reload();
    document.addEventListener('visibilitychange', onShow);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onShow);
    };
  }, [generatingNow, reload]);

  usePageMeta({ title: presentation?.title ?? 'Outline', breadcrumb: [CRUMB, { label: presentation?.title ?? 'Outline' }] });

  if (state === 'not_found') return <NotFound />;
  if (state === 'error') {
    return (
      <div className="content-page content-narrow">
        <Alert kind="error">
          This outline could not be loaded.{' '}
          <button type="button" className="link-button" onClick={reload}>Try again</button>
        </Alert>
      </div>
    );
  }
  if (state === 'loading') {
    return (
      <div className="content-page content-narrow" aria-busy="true">
        <span className="skeleton skeleton-line short" />
        <section className="card outline-card">
          {[0, 1, 2, 3].map((i) => <span key={i} className="skeleton skeleton-line outline-skeleton" />)}
        </section>
      </div>
    );
  }
  if (presentationPage(presentation) !== 'outline') {
    if (watching.current && stayOnReady.current === null) stayOnReady.current = document.visibilityState === 'hidden';
    if (stayOnReady.current) return <ScriptReady presentation={presentation} />;
    return <Navigate to={presentationPath(presentation)} replace />;
  }

  const generating = presentation.status === 'generating';
  const failed = presentation.status === 'failed';
  const locked = busy || regenerating || starting;

  // Saves a structure change; on failure the server's copy is loaded again.
  const structural = async (optimistic, write) => {
    setError('');
    setBusy(true);
    const before = slides;
    setSlides(optimistic);
    try {
      await write();
    } catch {
      setSlides(before);
      setError(STRUCTURE_ERROR);
      reload();
    } finally {
      setBusy(false);
    }
  };

  const rename = (slideId, title) => {
    setSlides((list) => list.map((s) => (s.id === slideId ? { ...s, title } : s)));
    saver.change(`${slideId}:title`, title);
  };

  const move = (from, to) => {
    if (to < 0 || to >= slides.length || from === to) return;
    const next = arrayMove(slides, from, to);
    structural(next, () => savePositions(id, next));
  };

  const remove = (slideId) => {
    if (slides.length <= MIN_SLIDES) return;
    const next = slides.filter((s) => s.id !== slideId);
    structural(next, async () => {
      const { error: err } = await supabase.from('presentation_slides').delete().eq('id', slideId);
      if (err) throw err;
      await savePositions(id, next);
    });
  };

  const add = async () => {
    if (slides.length >= MAX_SLIDES) return;
    setError('');
    setBusy(true);
    const position = Math.max(0, ...slides.map((s) => s.position)) + 1;
    const { data, error: err } = await supabase
      .from('presentation_slides')
      .insert({ presentation_id: id, user_id: user.id, position, title: 'New slide' })
      .select('id, position, title, bullets, script, talking_points, points_stale, layout, layout_data, word_count')
      .single();
    setBusy(false);
    if (err) {
      setError(STRUCTURE_ERROR);
      reload();
      return;
    }
    setSlides((list) => [...list, data]);
    setFocusId(data.id);
  };

  const regenerate = async () => {
    setRegenerating(true);
    setError('');
    saver.cancel(); // every slide is about to be replaced
    try {
      await apiPost(`/api/content/presentations/${id}/outline/regenerate`);
      setConfirming(false);
      await reload();
    } catch (err) {
      setConfirming(false);
      setError(errorMessage(err));
    } finally {
      setRegenerating(false);
      refreshUsage();
    }
  };

  const outOfGenerations = remaining(usage, 'generation') === 0;

  // FR2.2.6: saves pending title edits first, so the job reads the latest outline.
  const writeScript = async () => {
    setError('');
    setStarting(true);
    await saver.flush();
    if (saver.hasUnsaved()) {
      setError(UNSAVED_ERROR);
      setStarting(false);
      return;
    }
    try {
      await apiPost(`/api/content/presentations/${id}/script`);
      watching.current = true;
      await reload();
    } catch (err) {
      setError(errorMessage(err));
      if (err.code === 'job_in_progress' || err.code === 'invalid_state') reload();
    } finally {
      setStarting(false);
      refreshUsage();
    }
  };

  return (
    <div className="content-page content-narrow">
      <div className="row-between step-row">
        <StepHeader step={2} title="Check the outline">
          Edit a title by clicking it, drag to reorder, or remove slides you don’t need.
        </StepHeader>
        <SaveStatus status={saveStatus} />
      </div>

      {(generating || failed) && (
        <JobProgress presentation={presentation} onRetry={writeScript} retrying={starting}
          retryDisabled={locked || outOfGenerations} />
      )}
      {error && <Alert kind="error">{error}</Alert>}

      <OutlineList slides={slides} onRename={rename} onRemove={remove} onMove={move} onAdd={add}
        readOnly={generating} structureLocked={locked} focusId={focusId} />

      <div className="outline-footer">
        <p className="outline-summary">
          <strong>{slides.length} {slides.length === 1 ? 'slide' : 'slides'}</strong>
          {' · '}about {presentation.duration_min} minutes
        </p>
        {!generating && presentation.source === 'ai' && (
          <button type="button" className="link-button" disabled={locked || outOfGenerations}
            onClick={() => setConfirming(true)} aria-describedby="outline-usage">
            Try a different outline
          </button>
        )}
        {!generating && (
          <button type="button" className="btn btn-primary btn-lg outline-next" onClick={writeScript}
            disabled={locked || outOfGenerations} aria-describedby="outline-usage">
            {starting ? 'Starting…' : <>Write the script <ArrowRight size={18} aria-hidden="true" /></>}
          </button>
        )}
      </div>
      {!generating && <p className="outline-usage"><UsageHint usage={usage} id="outline-usage" /></p>}

      <ConfirmDialog open={confirming} title="Try a different outline?" confirmLabel="Replace outline"
        busy={regenerating} onConfirm={regenerate} onCancel={() => setConfirming(false)}>
        <p>All {slides.length} slides, including your changes, will be replaced by a new outline. This uses 1 AI generation.</p>
      </ConfirmDialog>
    </div>
  );
}
