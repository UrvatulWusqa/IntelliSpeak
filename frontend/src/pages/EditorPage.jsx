import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { arrayMove } from '@dnd-kit/sortable';
import { CircleAlert, Download, History, MoreHorizontal, Play, Sparkles, Trash2 } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { usePageMeta } from '../components/PageMeta';
import { Alert } from '../components/FormField';
import { useToast } from '../components/Toast';
import ConfirmDialog from '../components/ConfirmDialog';
import SaveStatus from '../components/content/SaveStatus';
import SlideRail from '../components/content/SlideRail';
import SlidePreview from '../components/content/SlidePreview';
import LayoutFields from '../components/content/LayoutFields';
import SlideFields from '../components/content/SlideFields';
import RevisionDialog from '../components/content/RevisionDialog';
import EditorThemeSelect from '../components/content/EditorThemeSelect';
import MoreMenu from '../components/content/MoreMenu';
import RefinePanel from '../components/content/RefinePanel';
import ChatDrawer from '../components/content/ChatDrawer';
import JobProgress from '../components/content/JobProgress';
import RenderStatus from '../components/content/RenderStatus';
import SlideImage from '../components/content/SlideImage';
import UsageHint from '../components/content/UsageHint';
import usePresentation from '../hooks/usePresentation';
import useAutosave from '../hooks/useAutosave';
import useRefineChat from '../hooks/useRefineChat';
import useUsage, { remaining } from '../hooks/useUsage';
import useElementWidth from '../hooks/useElementWidth';
import { supabase } from '../lib/supabase';
import { apiDelete, apiDownload, apiPost } from '../lib/api';
import { errorMessage } from '../lib/errorMessages';
import { presentationPage, presentationPath } from '../lib/presentationStatus';
import { LAYOUTS, compose, deckContexts, defaultSubtitle } from '../lib/slideDesign';
import { switchLayout } from '../lib/slideLayouts';
import { PANEL_KEY, selectionFrom } from '../lib/refine';
import { editorLayout, usesDrawer } from '../lib/editorLayout';
import { MAX_SLIDES, MIN_SLIDES, estSeconds, formatDeckTime, suggestedMinutes, wordCount } from '../lib/timing';

const CRUMB = { label: 'Presentations', to: '/presentations' };
const STRUCTURE_ERROR = 'That change could not be saved, so the slides were reloaded. Try again.';
const UNSAVED_ERROR = 'Your latest changes aren’t saved yet. Check your connection, then try again.';
const LAYOUT_ERROR = 'The layout could not be changed. Try again.';
const SLIDE_COLUMNS = 'id, position, title, bullets, script, talking_points, points_stale, layout, layout_data, word_count, image_path, speaker_notes';
const POLL_MS = 5000;
const JOB_COLUMNS = 'status, job_progress, job_label, job_error, render_status';
const HEADER_FITS = 760; // px of content width the full header row needs in narrow mode
const LAYOUT_NAME = Object.fromEntries(LAYOUTS.map((l) => [l.key, l.name]));

// What each autosaved field writes (spec 6.5). Editing the script marks the
// teleprompter points out of date; editing the points makes them current.
const PATCH = {
  title: (title) => ({ title }),
  bullets: (bullets) => ({ bullets }),
  script: (script) => ({ script, points_stale: true }),
  talking_points: (points) => ({ talking_points: points, points_stale: false }),
  layout_data: (data) => ({ layout_data: data }),
};
const FIELDS = Object.keys(PATCH);

// Keys are "slideId:field", so each field of each slide saves on its own.
async function saveField(key, value) {
  const [slideId, field] = key.split(':');
  const { error } = await supabase.from('presentation_slides').update(PATCH[field](value)).eq('id', slideId);
  if (error) throw error;
}

async function savePositions(presentationId, ordered) {
  const { error } = await supabase.rpc('reorder_slides', { p_presentation: presentationId, p_ordered: ordered.map((s) => s.id) });
  if (error) throw error;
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

// A slide drawn as text: imported slides before (or without) their image.
function TextSlide({ slide }) {
  const bullets = (slide.bullets || []).filter((b) => b.trim());
  return (
    <div className="slide-fallback">
      <p className="slide-fallback-title">{slide.title || 'Untitled slide'}</p>
      {bullets.length > 0 && <ul>{bullets.map((b) => <li key={b}>{b}</li>)}</ul>}
    </div>
  );
}

// M2-4: slide list, live preview with layout picker, the slide's fields,
// version history, export and the AI chat (FR2.3, FR2.4, FR2.9).
export default function EditorPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const { presentation, setPresentation, slides, setSlides, state, reload } = usePresentation(id);
  const { saver, status: saveStatus } = useAutosave(saveField);
  const [busy, setBusy] = useState(false); // a structure or layout change is being saved
  const [error, setError] = useState('');
  const [fieldsKey, setFieldsKey] = useState(0); // remounts fields after outside changes
  const [historyOpen, setHistoryOpen] = useState(false);
  const [removing, setRemoving] = useState(null); // index of the slide to remove
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [exporting, setExporting] = useState(false);
  const deleted = useRef(false);
  const scriptRef = useRef(null);
  const [selection, setSelection] = useState(null); // selected script text, for the AI chat
  const [refreshing, setRefreshing] = useState(false);
  const [starting, setStarting] = useState(false); // "Write the script with AI" on an imported deck
  const [confirmWrite, setConfirmWrite] = useState(false);
  // FR2.4.1: the chat's open state is remembered for the browser session.
  const [chatOpen, setChatOpen] = useState(() => sessionStorage.getItem(PANEL_KEY) === '1');
  const { usage, refresh: refreshUsage } = useUsage();
  const [pageRef, pageWidth] = useElementWidth();
  const mode = editorLayout(pageWidth);
  const drawer = usesDrawer(mode);
  const toggleRef = useRef(null); // Refine with AI, or the "⋯" menu on phones: focus returns here
  const moreRef = useRef(null);

  const contexts = useMemo(() => (presentation ? deckContexts(slides, presentation) : []), [slides, presentation]);

  const index = Math.min(Math.max(0, (Number(params.get('slide')) || 1) - 1), Math.max(0, slides.length - 1));
  const slide = slides[index];
  const chat = useRefineChat(slide?.id);
  const slideId = slide?.id;
  useEffect(() => setSelection(null), [slideId]);
  usePageMeta({ title: presentation?.title ?? 'Editor', breadcrumb: [CRUMB, { label: presentation?.title ?? 'Presentation' }] });

  // Imported decks: the script job and slide images finish in the background.
  // Realtime pushes the presentation row; polling covers a dropped connection.
  const status = presentation?.status;
  const renderStatus = presentation?.render_status;
  const waiting = status === 'generating' || renderStatus === 'pending' || renderStatus === 'rendering';
  useEffect(() => {
    if (!waiting) return undefined;
    const poll = async () => {
      const { data } = await supabase.from('presentations').select(JOB_COLUMNS).eq('id', id).maybeSingle();
      if (data) setPresentation((p) => ({ ...p, ...data }));
    };
    const timer = setInterval(poll, POLL_MS);
    return () => clearInterval(timer);
  }, [waiting, id, setPresentation]);

  // The editor is hidden while the job writes, so a full reload loses nothing.
  const lastStatus = useRef(status);
  useEffect(() => {
    if (lastStatus.current === 'generating' && status && status !== 'generating') {
      reload().then(() => setFieldsKey((k) => k + 1));
      refreshUsage();
    }
    lastStatus.current = status;
  }, [status, reload, refreshUsage]);

  // Images arrive while the user may be editing: only image paths are merged in.
  useEffect(() => {
    if (renderStatus !== 'done') return;
    supabase.from('presentation_slides').select('id, image_path').eq('presentation_id', id).then(({ data }) => {
      if (!data) return;
      const paths = Object.fromEntries(data.map((r) => [r.id, r.image_path]));
      setSlides((list) => list.map((s) => (s.id in paths ? { ...s, image_path: paths[s.id] } : s)));
    });
  }, [renderStatus, id, setSlides]);

  if (state === 'not_found') return deleted.current ? <Navigate to="/presentations" replace /> : <NotFound />;
  if (state === 'error') {
    return (
      <div className="content-page content-narrow">
        <Alert kind="error">
          This presentation could not be loaded.{' '}
          <button type="button" className="link-button" onClick={reload}>Try again</button>
        </Alert>
      </div>
    );
  }
  if (state === 'loading') {
    return (
      <div className="content-page" aria-busy="true">
        <span className="skeleton skeleton-line short" />
        <div className="editor-grid">
          <div>{[0, 1, 2, 3].map((i) => <span key={i} className="skeleton skeleton-line" />)}</div>
          <section className="card editor-main"><span className="skeleton slide-frame" /></section>
        </div>
      </div>
    );
  }
  if (presentationPage(presentation) !== 'editor') return <Navigate to={presentationPath(presentation)} replace />;

  const isAi = presentation.source === 'ai';
  const ctx = contexts[index] || {};
  const drawn = isAi && slide?.layout ? compose(presentation.theme, slide.layout, slide, ctx) : null;
  const totalWords = slides.reduce((sum, s) => sum + wordCount(s.script), 0);

  const select = (i) => {
    saver.flush();
    setParams({ slide: String(i + 1) }, { replace: true });
  };

  const updateSlide = (slideId, patch) => setSlides((list) => list.map((s) => (s.id === slideId ? { ...s, ...patch } : s)));

  const change = (field, value) => {
    if (field === 'talking_points') {
      updateSlide(slide.id, { talking_points: value, points_stale: false });
      const filled = value.map((p) => p.trim()).filter(Boolean);
      if (filled.length >= 3) saver.change(`${slide.id}:talking_points`, filled);
      return;
    }
    updateSlide(slide.id, field === 'script' ? { script: value, points_stale: true } : { [field]: value });
    saver.change(`${slide.id}:${field}`, value);
  };

  // Saves a structure change; on failure the server's copy is loaded again.
  const structural = async (optimistic, write, after) => {
    setError('');
    setBusy(true);
    const before = slides;
    setSlides(optimistic);
    after?.();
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

  const move = (from, to) => {
    if (to < 0 || to >= slides.length || from === to) return;
    const next = arrayMove(slides, from, to);
    const follow = next.findIndex((s) => s.id === slide.id); // the open slide stays open
    structural(next, () => savePositions(id, next), () => select(follow));
  };

  const remove = () => {
    const target = slides[removing];
    setRemoving(null);
    if (!target || slides.length <= MIN_SLIDES) return;
    FIELDS.forEach((f) => saver.cancel(`${target.id}:${f}`));
    const next = slides.filter((s) => s.id !== target.id);
    const follow = Math.min(removing <= index && index > 0 ? index - 1 : index, next.length - 1);
    structural(next, async () => {
      const { error: err } = await supabase.from('presentation_slides').delete().eq('id', target.id);
      if (err) throw err;
      await savePositions(id, next);
    }, () => select(follow));
  };

  const add = async () => {
    if (slides.length >= MAX_SLIDES) return;
    setError('');
    setBusy(true);
    const position = Math.max(0, ...slides.map((s) => s.position)) + 1;
    const { data, error: err } = await supabase
      .from('presentation_slides')
      .insert({ presentation_id: id, user_id: user.id, position, title: 'New slide', layout: 'points' })
      .select(SLIDE_COLUMNS)
      .single();
    setBusy(false);
    if (err) {
      setError(STRUCTURE_ERROR);
      reload();
      return;
    }
    setSlides((list) => [...list, data]);
    select(slides.length);
  };

  // The current slide is snapshotted by change_slide_layout first (FR2.3.6).
  const changeLayout = async (to) => {
    if (to === slide.layout) return;
    setError('');
    setBusy(true);
    await saver.flush();
    if (saver.hasUnsaved()) {
      setBusy(false);
      setError(UNSAVED_ERROR);
      return;
    }
    const data = switchLayout(slide, to, ctx);
    const { error: err } = await supabase.rpc('change_slide_layout', { p_slide: slide.id, p_layout: to, p_layout_data: data });
    setBusy(false);
    if (err) {
      setError(LAYOUT_ERROR);
      reload();
      return;
    }
    updateSlide(slide.id, { layout: to, layout_data: data });
    setFieldsKey((k) => k + 1);
  };

  const changeLayoutData = (data) => {
    updateSlide(slide.id, { layout_data: data });
    saver.change(`${slide.id}:layout_data`, data);
  };

  const changeTheme = async (theme) => {
    const before = presentation.theme;
    setPresentation((p) => ({ ...p, theme }));
    const { error: err } = await supabase.from('presentations').update({ theme }).eq('id', id);
    if (err) {
      setPresentation((p) => ({ ...p, theme: before }));
      setError('The theme could not be changed. Try again.');
    }
  };

  // Throws on failure; the dialog shows the message.
  const restore = async (revisionId) => {
    await saver.flush();
    const { slide: row } = await apiPost(`/api/content/slides/${slide.id}/revisions/${revisionId}/restore`);
    updateSlide(row.id, row);
    setFieldsKey((k) => k + 1);
    setHistoryOpen(false);
    toast('Earlier version restored');
  };

  const exportDeck = async () => {
    setError('');
    setExporting(true);
    await saver.flush();
    try {
      await apiDownload(`/api/content/presentations/${id}/export.pptx`, 'presentation.pptx');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setExporting(false);
    }
  };

  const deleteDeck = async () => {
    setDeleting(true);
    saver.cancel(); // nothing left to save
    deleted.current = true;
    try {
      await apiDelete(`/api/content/presentations/${id}`);
      toast('Presentation deleted');
      navigate('/presentations', { replace: true });
    } catch (err) {
      deleted.current = false;
      setDeleting(false);
      setConfirmDelete(false);
      setError(errorMessage(err));
    }
  };

  const toggleChat = () => {
    const closing = chatOpen;
    sessionStorage.setItem(PANEL_KEY, closing ? '0' : '1');
    setChatOpen(!closing);
    // The drawer returns focus itself; the side panel's close button disappears.
    if (closing && !drawer) toggleRef.current?.focus();
  };

  const trackSelection = () => setSelection(selectionFrom(scriptRef.current));

  // Spec 6.4, step 1: pending edits are saved first, so the AI sees the latest text.
  const saveFirst = async () => {
    await saver.flush();
    if (saver.hasUnsaved()) throw new Error(UNSAVED_ERROR);
  };

  const sendMessage = async (message) => {
    try {
      await saveFirst();
      await chat.send(message, selection);
    } finally {
      refreshUsage();
    }
  };

  const applyProposal = async (messageId) => {
    await saveFirst();
    const row = await chat.apply(messageId);
    updateSlide(row.id, row);
    setFieldsKey((k) => k + 1);
    setSelection(null);
    toast('Change applied');
  };

  const refreshPoints = async () => {
    setError('');
    setRefreshing(true);
    try {
      await saveFirst();
      const out = await apiPost(`/api/content/slides/${slide.id}/points/refresh`);
      updateSlide(slide.id, { talking_points: out.talking_points, points_stale: out.points_stale });
      toast('Teleprompter points refreshed');
    } catch (err) {
      setError(err.code ? errorMessage(err) : err.message);
    } finally {
      setRefreshing(false);
      refreshUsage();
    }
  };

  // Imported decks (FR2.5.4): the script job from the editor, with the deck's
  // talk length or one suggested from the slide count.
  const writeScript = async () => {
    setConfirmWrite(false);
    setError('');
    setStarting(true);
    try {
      await saveFirst();
      await apiPost(`/api/content/presentations/${id}/script`);
      setPresentation((p) => ({ ...p, status: 'generating', job_progress: 5, job_label: 'Planning timing per slide', job_error: null }));
    } catch (err) {
      setError(err.code ? errorMessage(err) : err.message);
      if (err.code === 'job_in_progress' || err.code === 'invalid_state') reload();
    } finally {
      setStarting(false);
      refreshUsage();
    }
  };
  const generationsLeft = remaining(usage, 'generation');
  const talkMinutes = presentation.duration_min || suggestedMinutes(slides.length);
  const hasScripts = slides.some((s) => s.script.trim());

  const refinesLeft = remaining(usage, 'refine');
  const fieldsId = `${slide?.id}-${fieldsKey}`;
  const phone = mode === 'phone';
  // While an imported deck's script is written, the chat and export wait for it.
  const jobRunning = presentation.status === 'generating';
  const chatShown = chatOpen && Boolean(slide) && !jobRunning;
  const sideChat = chatShown && !drawer;
  // Where the header is short of room, Export moves into the "⋯" menu (and on
  // phones Refine with AI too), so no button wraps onto a row of its own.
  const exportInMenu = phone || (mode === 'medium' && sideChat) || (mode === 'narrow' && pageWidth < HEADER_FITS);
  const panel = slide && (
    <RefinePanel id="refine-panel" drawer={drawer} chat={chat} slideNumber={index + 1} selection={selection}
      onClearSelection={() => setSelection(null)} left={refinesLeft} resetsAt={usage?.refine?.resets_at}
      onSend={sendMessage} onApply={applyProposal} onClose={toggleChat} />
  );

  return (
    <div className={`editor-page mode-${mode} ${sideChat ? 'with-chat' : ''}`} ref={pageRef}>
      <div className="content-page editor-column">
      <div className="row-between editor-header">
        <div className="editor-heading">
          <h1>Slide {index + 1} of {slides.length}</h1>
          <SaveStatus status={saveStatus} />
          <p className="small muted editor-total">
            {totalWords > 0 ? `${totalWords} words · ${formatDeckTime(estSeconds(totalWords))}` : 'No script yet'}
          </p>
        </div>
        <div className="page-actions editor-actions">
          {!phone && !jobRunning && (
            <button type="button" ref={toggleRef} className={`btn btn-outline refine-toggle ${chatOpen ? 'active' : ''}`}
              aria-expanded={chatOpen} aria-controls="refine-panel" onClick={toggleChat}>
              <Sparkles size={16} aria-hidden="true" /> Refine with AI
            </button>
          )}
          {isAi && <EditorThemeSelect value={presentation.theme} onChange={changeTheme} />}
          {!exportInMenu && !jobRunning && (
            <button type="button" className="btn btn-outline" onClick={exportDeck} disabled={exporting}>
              <Download size={16} aria-hidden="true" /> {exporting ? 'Preparing…' : 'Export .pptx'}
            </button>
          )}
          <Link to={`/practice?presentation=${id}`} className="btn btn-primary">
            <Play size={16} aria-hidden="true" /> Practise this
          </Link>
          <MoreMenu label="More options for this presentation" icon={MoreHorizontal} className="icon-button editor-more"
            buttonRef={moreRef} items={[
              ...(phone && !jobRunning ? [{ label: chatOpen ? 'Close the AI chat' : 'Refine with AI', icon: Sparkles, onSelect: toggleChat }] : []),
              ...(exportInMenu && !jobRunning ? [{ label: exporting ? 'Preparing…' : 'Export .pptx', icon: Download, disabled: exporting, onSelect: exportDeck }] : []),
              { label: 'Delete presentation', icon: Trash2, danger: true, onSelect: () => setConfirmDelete(true) },
            ]} />
        </div>
      </div>

      {presentation.status === 'needs_script' && (
        isAi ? <Alert kind="info">Some slides don’t have a script yet. Write one for each slide.</Alert> : (
          <div className="alert alert-info write-banner">
            <div>
              <p>Some slides don’t have a script yet. Write them yourself, or let AI write a {talkMinutes}-minute script from your slides and notes.</p>
              <UsageHint usage={usage} id="write-usage" />
            </div>
            <button type="button" className="btn btn-primary btn-sm" disabled={starting || generationsLeft === 0}
              onClick={() => (hasScripts ? setConfirmWrite(true) : writeScript())} aria-describedby="write-usage">
              <Sparkles size={16} aria-hidden="true" /> {starting ? 'Starting…' : 'Write the script with AI'}
            </button>
          </div>
        )
      )}
      {!isAi && presentation.status === 'failed' && (
        <JobProgress presentation={presentation} onRetry={writeScript} retrying={starting}
          retryDisabled={generationsLeft === 0} />
      )}
      {error && <Alert kind="error">{error}</Alert>}

      {presentation.status === 'generating' ? <JobProgress presentation={presentation} /> : (
      <div className="editor-grid">
        <SlideRail slides={slides} current={index} onSelect={select} onMove={move} onRemove={setRemoving} onAdd={add}
          minSlides={MIN_SLIDES} maxSlides={MAX_SLIDES} locked={busy} fixed={!isAi}
          variant={{ wide: 'full', medium: 'compact' }[mode] ?? 'picker'} />

        {slide && (
          <section className="card editor-main" aria-label={`Slide ${index + 1}`}>
            <div className="preview-head">
              <h2 className="field-label">Preview</h2>
              <div className="preview-tools">
                {isAi && slide.layout && (
                  <label className="layout-select">
                    <span className="field-label">Layout</span>
                    <select value={slide.layout} onChange={(e) => changeLayout(e.target.value)} disabled={busy}>
                      {LAYOUTS.map((l) => <option key={l.key} value={l.key}>{l.name}</option>)}
                    </select>
                  </label>
                )}
                <button type="button" className="btn btn-outline btn-sm" onClick={async () => { await saver.flush(); setHistoryOpen(true); }}>
                  <History size={16} aria-hidden="true" /> History
                </button>
              </div>
            </div>

            {drawn && (
              <SlidePreview drawn={drawn} label={`Slide ${index + 1}: ${slide.title || 'Untitled'}, ${LAYOUT_NAME[slide.layout]} layout`} />
            )}
            {!drawn && slide.image_path && (
              <SlideImage key={slide.image_path} path={slide.image_path} alt={`Slide ${index + 1}: ${slide.title || 'Untitled'}`}>
                <TextSlide slide={slide} />
              </SlideImage>
            )}
            {!drawn && !slide.image_path && <TextSlide slide={slide} />}
            {!isAi && <RenderStatus presentation={presentation} />}
            {drawn?.overflow.length > 0 && (
              <p className="overflow-warning" role="status">
                <CircleAlert size={16} aria-hidden="true" /> Too much text for this layout. Shorten it, or choose another layout.
              </p>
            )}

            {isAi && slide.layout && (
              <div className="layout-fields" key={`lf-${fieldsId}`}>
                <LayoutFields layout={slide.layout} data={slide.layout_data} onChange={changeLayoutData}
                  defaults={{ subtitle: defaultSubtitle(ctx) }} />
              </div>
            )}

            <SlideFields slide={slide} fieldsKey={fieldsId} onChange={change} scriptRef={scriptRef} fixed={!isAi}
              onScriptSelect={trackSelection} pointsActions={{
                onRefresh: refreshPoints,
                refreshing,
                refreshDisabled: !slide.script.trim() || refinesLeft === 0,
                refreshHint: !slide.script.trim() ? 'Write a script first.'
                  : refinesLeft === 0 ? 'No refine messages left today.'
                    : refinesLeft !== null ? `Uses 1 of ${refinesLeft} refine messages left today` : '',
              }} />

            {!isAi && slide.speaker_notes && (
              <details className="speaker-notes" key={`notes-${slide.id}`}>
                <summary>Speaker notes from your file</summary>
                <p className="small speaker-notes-text">{slide.speaker_notes}</p>
                {!slide.script.trim() && (
                  <button type="button" className="btn btn-outline btn-sm" onClick={() => {
                    change('script', slide.speaker_notes);
                    setFieldsKey((k) => k + 1);
                  }}>
                    Use them as the script
                  </button>
                )}
              </details>
            )}
          </section>
        )}

      </div>
      )}
      </div>
      {sideChat && panel}
      {drawer && (
        <ChatDrawer open={chatShown} onClose={toggleChat} returnFocus={phone ? moreRef : toggleRef}>
          {panel}
        </ChatDrawer>
      )}

      <RevisionDialog open={historyOpen} slide={historyOpen ? slide : null} onClose={() => setHistoryOpen(false)} onRestore={restore} />

      <ConfirmDialog open={removing !== null} title={`Remove slide ${(removing ?? 0) + 1}?`} confirmLabel="Remove slide"
        onConfirm={remove} onCancel={() => setRemoving(null)}>
        <p>“{slides[removing]?.title || 'Untitled slide'}”, its script and its version history will be deleted.</p>
      </ConfirmDialog>

      <ConfirmDialog open={confirmWrite} title="Write the whole script with AI?" confirmLabel="Write the script"
        busy={starting} onConfirm={writeScript} onCancel={() => setConfirmWrite(false)}>
        <p>AI writes a new script for every slide, replacing what you’ve written so far. Each slide’s current version is
          kept in its History, so you can restore it. This uses 1 AI generation.</p>
      </ConfirmDialog>

      <ConfirmDialog open={confirmDelete} title="Delete this presentation?" confirmLabel="Delete presentation"
        busy={deleting} onConfirm={deleteDeck} onCancel={() => setConfirmDelete(false)}>
        <p>“{presentation.title}”, all {slides.length} slides, their scripts and history will be deleted. This can’t be undone.</p>
      </ConfirmDialog>
    </div>
  );
}
