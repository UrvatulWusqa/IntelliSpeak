import { useCallback, useEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { ArrowRight, FileQuestion, Loader2, RotateCcw } from 'lucide-react';
import { usePageMeta } from '../components/PageMeta';
import { Alert } from '../components/FormField';
import MetricCard from '../components/report/MetricCard';
import ObservationList from '../components/report/ObservationList';
import PaceChart from '../components/report/PaceChart';
import QualityBanner from '../components/report/QualityBanner';
import RecommendationList from '../components/report/RecommendationList';
import RecordingPlayer from '../components/report/RecordingPlayer';
import ReportHeader from '../components/report/ReportHeader';
import ReportTabs, { panelId, tabId } from '../components/report/ReportTabs';
import ScoreRing from '../components/report/ScoreRing';
import { useAuth } from '../context/AuthContext';
import usePlaybackUrl from '../hooks/usePlaybackUrl';
import useSessionProgress from '../hooks/useSessionProgress';
import useSpeechResult from '../hooks/useSpeechResult';
import { apiPost } from '../lib/api';
import { supabase } from '../lib/supabase';
import { uploadErrorMessage } from '../lib/media/uploadMessages';
import {
  FINISHED,
  RECORDING_DELETED,
  TABS,
  canRetry,
  mediaGone,
  metricCards,
  parseTab,
  reasonMessage,
  seekTime,
} from '../lib/report';

const CRUMBS = [{ label: 'Dashboard', to: '/dashboard' }, { label: 'Report' }];

const COMING = {
  body: 'It will look at your posture, gestures and movement in the video.',
  face: 'It will look at your eye contact and facial expression.',
  content: 'It will compare what you said with your script and check how your talk is structured.',
};

// Finished sessions for the header's switcher (FR4.6.1).
function useReportSessions(userId) {
  const [sessions, setSessions] = useState([]);
  useEffect(() => {
    if (!userId) return undefined;
    let live = true;
    supabase.from('sessions').select('id, title, created_at').in('status', [...FINISHED])
      .order('created_at', { ascending: false }).limit(50)
      .then(({ data }) => { if (live && data) setSessions(data); });
    return () => { live = false; };
  }, [userId]);
  return sessions;
}

function Skeleton() {
  return (
    <div className="card report-skeleton" aria-busy="true" aria-label="Loading report">
      <span className="skeleton skeleton-line" style={{ width: '40%' }} />
      <span className="skeleton skeleton-line" style={{ width: '70%' }} />
      <span className="skeleton skeleton-line" style={{ width: '55%' }} />
    </div>
  );
}

function NotFound({ error }) {
  return (
    <div className="page">
      <div className="card report-empty">
        <FileQuestion size={28} aria-hidden="true" />
        <h1>{error ? 'We couldn’t load this report' : 'We couldn’t find that report'}</h1>
        <p className="muted">
          {error ? 'Check your connection and try again.' : 'It may have been deleted, or it belongs to another account.'}
        </p>
        <Link to="/dashboard" className="btn btn-primary">Go to the Dashboard</Link>
      </div>
    </div>
  );
}

// Live progress while the run works (spec 6.1), through Realtime.
function Processing({ session }) {
  const waiting = session.status === 'pending';
  const progress = waiting ? 0 : session.progress ?? 5;
  const label = waiting ? 'Waiting for the upload to finish' : session.progress_label || 'Waiting to start';
  return (
    <section className="card report-processing" aria-labelledby="processing-heading">
      <h2 id="processing-heading">
        <Loader2 size={18} className="spin" aria-hidden="true" /> Analysing your recording
      </h2>
      <p className="stage-label" aria-live="polite">{label}</p>
      <div className="score-bar" role="progressbar" aria-label="Analysis progress" aria-valuemin={0} aria-valuemax={100}
        aria-valuenow={progress}>
        <span style={{ width: `${progress}%` }} />
      </div>
      <p className="muted small">
        This usually takes a minute or two. You can leave this page: the Dashboard shows progress, and you’ll get a
        notification when the report is ready.
      </p>
    </section>
  );
}

// Speech results missing (spec 8.3): the reason, and Retry while the audio is stored.
function Unavailable({ session, speech, onRetry, retrying, retryError }) {
  const retryable = canRetry(session, speech.reason);
  return (
    <section className="card report-unavailable" aria-labelledby="unavailable-heading">
      <h2 id="unavailable-heading">Speech results aren’t available</h2>
      <p>{reasonMessage(speech.reason)}</p>
      {retryable ? (
        <p className="muted small">Your audio is still stored, so you can run the analysis again.</p>
      ) : mediaGone(session) ? (
        <p className="muted small">The recording was deleted after 14 days, so it can’t be analysed again. Upload it again to try.</p>
      ) : (
        <p className="muted small">Try recording again in a quieter place, closer to the microphone.</p>
      )}
      {retryError && <Alert kind="error">{retryError}</Alert>}
      <div className="report-actions">
        {retryable && (
          <button type="button" className="btn btn-primary" onClick={onRetry} disabled={retrying}>
            {retrying ? <Loader2 size={16} className="spin" aria-hidden="true" /> : <RotateCcw size={16} aria-hidden="true" />}
            {retrying ? 'Starting again…' : 'Retry analysis'}
          </button>
        )}
        <Link to="/upload" className="btn btn-outline">Upload a new video</Link>
      </div>
    </section>
  );
}

function SpeechTab({ session, result, exercises }) {
  const playback = usePlaybackUrl(session.id);
  const [seek, setSeek] = useState(null);
  const [playing, setPlaying] = useState(null);
  const gone = mediaGone(session) || playback.state === 'gone';

  const play = async (o, i) => {
    setPlaying(i);
    const link = await playback.load();
    if (link) setSeek({ time: seekTime(o.t), at: Date.now() });
  };
  const close = () => { setSeek(null); setPlaying(null); };

  return (
    <div className="speech-tab">
      <div className="speech-top">
        <section className="card speech-evidence" aria-labelledby="evidence-heading">
          <p className="eyebrow">Speech &amp; Voice</p>
          <h2 id="evidence-heading">Delivery evidence</h2>
          <p className="muted">Measured transcript and timing signals</p>
          <QualityBanner quality={result.quality} />
          <div className="inner-card speech-summary">
            <h3 className="eyebrow">Analysis summary</h3>
            <div className="speech-summary-body">
              <ScoreRing score={result.score} />
              <div>
                <p className="speech-summary-title">Speech &amp; vocal delivery</p>
                <p className="muted">{result.summary}</p>
              </div>
            </div>
          </div>
          <div className="inner-card">
            <h3>Timestamped observations</h3>
            {seek && playback.link && !gone && <RecordingPlayer link={playback.link} seek={seek} onClose={close} />}
            {playback.state === 'error' && (
              <Alert kind="error">Playback isn’t available right now. Try again in a minute.</Alert>
            )}
            <ObservationList observations={result.observations ?? []} onPlay={play}
              disabledReason={gone ? RECORDING_DELETED : null} playing={seek ? playing : null} />
          </div>
        </section>
        <section className="card key-metrics" aria-labelledby="metrics-heading">
          <h2 id="metrics-heading">Key metrics</h2>
          <ul className="metric-list">
            {metricCards(result.metrics).map(({ key, ...card }) => <MetricCard key={key} {...card} />)}
          </ul>
        </section>
      </div>
      <div className="speech-bottom">
        <section className="card" aria-labelledby="pace-heading">
          <h2 id="pace-heading">Pace throughout your talk</h2>
          <PaceChart segments={result.pace_segments ?? []} fastest={result.pace_fastest_segment} reading={result.pace_reading} />
        </section>
        <section className="card" aria-labelledby="recs-heading">
          <h2 id="recs-heading">Coaching recommendations</h2>
          <RecommendationList recommendations={result.recommendations ?? []} exercises={exercises} />
        </section>
      </div>
    </div>
  );
}

// Until Module 9 builds the Overview, it shows the speech summary and strengths.
function OverviewTab({ result, onOpenSpeech }) {
  return (
    <section className="card overview-card" aria-labelledby="overview-heading">
      <h2 id="overview-heading">Overview</h2>
      <div className="speech-summary-body">
        <ScoreRing score={result.score} />
        <div>
          <p className="speech-summary-title">Speech &amp; vocal delivery</p>
          <p className="muted">{result.summary}</p>
        </div>
      </div>
      {result.strengths?.length > 0 && (
        <>
          <h3>What went well</h3>
          <ul className="strength-list">{result.strengths.map((s) => <li key={s}>{s}</li>)}</ul>
        </>
      )}
      <p className="muted small">The full Overview, with every part of your delivery, comes with Module 9.</p>
      <button type="button" className="btn btn-outline" onClick={onOpenSpeech}>
        Open Speech &amp; Voice <ArrowRight size={16} aria-hidden="true" />
      </button>
    </section>
  );
}

function ComingSoon({ tab }) {
  const t = TABS.find((x) => x.key === tab);
  return (
    <section className="card report-coming" aria-labelledby="coming-heading">
      <h2 id="coming-heading">{t.label}</h2>
      <p>Coming with Module {t.module}. {COMING[tab]}</p>
    </section>
  );
}

// M8 report shell with the Speech & Voice tab (Module 4 spec 2.6, 8.3).
export default function ReportPage() {
  const { sessionId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const { user } = useAuth();
  const tab = parseTab(location.search);
  const { session, state, patch } = useSessionProgress(sessionId);
  const speech = useSpeechResult(sessionId, session?.status);
  const sessions = useReportSessions(user?.id);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState(null);
  usePageMeta({ title: session?.title ?? 'Report', breadcrumb: CRUMBS });

  useEffect(() => { setRetryError(null); }, [sessionId]);

  const setTab = useCallback((key) => {
    navigate({ search: key === 'speech' ? '' : `?tab=${key}` }, { replace: true });
  }, [navigate]);

  const retry = async () => {
    setRetrying(true);
    setRetryError(null);
    try {
      await apiPost(`/api/recordings/${sessionId}/retry`);
      patch({ status: 'processing', progress: 5, progress_label: 'Waiting to start', overall_score: null });
    } catch (err) {
      setRetryError(err.code === 'recording_deleted' ? RECORDING_DELETED : uploadErrorMessage(err.code, err.data));
    } finally {
      setRetrying(false);
    }
  };

  if (state === 'missing' || state === 'error') return <NotFound error={state === 'error'} />;
  if (state === 'loading' || !session) return <div className="page"><Skeleton /></div>;

  const finished = FINISHED.has(session.status);
  const result = speech.result;
  const switchTo = (id) => navigate({ pathname: `/reports/${id}`, search: location.search });

  let panel;
  if (!finished) panel = <Processing session={session} />;
  else if (COMING[tab]) panel = <ComingSoon tab={tab} />;
  else if (speech.state === 'loading' || speech.state === 'idle') panel = <Skeleton />;
  else if (speech.state === 'error') panel = <Alert kind="error">We couldn’t load the results. Check your connection and reload the page.</Alert>;
  else if (!result) {
    panel = <Unavailable session={session} speech={speech} onRetry={retry} retrying={retrying} retryError={retryError} />;
  } else if (tab === 'overview') panel = <OverviewTab result={result} onOpenSpeech={() => setTab('speech')} />;
  else panel = <SpeechTab session={session} result={result} exercises={speech.exercises} />;

  return (
    <div className="page report-page">
      <ReportHeader session={session} sessions={sessions} score={result?.score ?? null} onSwitch={switchTo} />
      {finished && <ReportTabs active={tab} onChange={setTab} />}
      <div {...(finished ? { role: 'tabpanel', id: panelId(tab), 'aria-labelledby': tabId(tab), tabIndex: 0 } : {})}
        className="report-panel">
        {panel}
      </div>
    </div>
  );
}
