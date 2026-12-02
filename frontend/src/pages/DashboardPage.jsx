import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  BarChart3,
  CheckCircle2,
  Clock,
  FileVideo,
  Loader2,
  Mic,
  RefreshCw,
  Sparkles,
  TrendingDown,
  TrendingUp,
  Upload,
  Video,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { supabase } from '../lib/supabase';
import { Alert } from '../components/FormField';
import { useCooldown } from '../components/CooldownIndicator';
import {
  ACTIVE,
  COMPLETED,
  PERIODS,
  STATUS_LABEL,
  TYPE_LABEL,
  byNewest,
  coachingInsight,
  formatChange,
  formatPracticeTime,
  hasValidScore,
  inPeriod,
  relativeTime,
  reportReadyNotice,
  skillBreakdown,
  summarize,
} from '../lib/dashboard';

const SESSION_COLUMNS =
  'id, title, session_type, status, overall_score, duration_seconds, progress, progress_label, created_at, report_completed_at';

const QUICK_ACTIONS = [
  { title: 'Upload Recording', text: 'Analyze an existing presentation and get personalized feedback.', icon: Upload, to: '/upload', action: 'Upload Recording' },
  { title: 'Record a Presentation', text: 'Record your presentation and review your performance afterward.', icon: Video, to: '/start-recording', action: 'Start Recording', needsNoCooldown: true },
  { title: 'AI Practice', text: 'Rehearse your presentation with AI-assisted coaching.', icon: Sparkles, to: '/practice', action: 'Start Practice' },
];

const PERIOD_KEY = 'intellispeak.dashboardPeriod';

function useDashboardData(userId) {
  const [sessions, setSessions] = useState([]);
  const [results, setResults] = useState({});
  const [state, setState] = useState('loading'); // loading | ready | error

  const load = useCallback(async () => {
    const { data, error } = await supabase
      .from('sessions')
      .select(SESSION_COLUMNS)
      .order('created_at', { ascending: false })
      .limit(500);
    if (error) return setState('error');

    // Category scores for the most recent completed sessions only.
    const recentIds = data.filter((s) => COMPLETED.has(s.status)).slice(0, 6).map((s) => s.id);
    const bySession = {};
    if (recentIds.length) {
      const { data: rows, error: resultsError } = await supabase
        .from('analysis_results')
        .select('session_id, module, score')
        .eq('status', 'completed')
        .in('session_id', recentIds);
      if (resultsError) return setState('error');
      rows.forEach((r) => {
        if (r.score == null) return;
        bySession[r.session_id] = { ...bySession[r.session_id], [r.module]: Number(r.score) };
      });
    }
    setSessions(data);
    setResults(bySession);
    setState('ready');
  }, []);

  useEffect(() => {
    if (!userId) return undefined;
    load();
    // Status and progress changes arrive live while analysis jobs run (FR2.11).
    const channel = supabase
      .channel(`dashboard-sessions:${userId}`)
      .on('postgres_changes', { event: '*', schema: 'public', table: 'sessions', filter: `user_id=eq.${userId}` }, () => load())
      .subscribe();
    return () => {
      supabase.removeChannel(channel);
    };
  }, [userId, load]);

  return { sessions, results, state, reload: load };
}

function Change({ value, unit = '', label }) {
  const text = formatChange(value, unit);
  if (!text) return null;
  const Icon = value > 0 ? TrendingUp : value < 0 ? TrendingDown : null;
  return (
    <span className={`change ${value > 0 ? 'up' : value < 0 ? 'down' : ''}`}>
      {Icon && <Icon size={14} aria-hidden="true" />} {text} <span className="muted">{label}</span>
    </span>
  );
}

function StatTile({ label, icon: Icon, value, unit, change }) {
  return (
    <div className="stat-tile">
      <div className="stat-head">
        <span>{label}</span>
        <Icon size={16} aria-hidden="true" />
      </div>
      <div className="stat-value">
        {value}
        {unit && <span className="stat-unit">{unit}</span>}
      </div>
      {change}
    </div>
  );
}

function ScoreBar({ label, score }) {
  return (
    <li className="score-row">
      <span>{label}</span>
      <div
        className="score-bar"
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={score ?? undefined}
        aria-valuetext={score == null ? 'Unavailable' : `${Math.round(score)} out of 100`}
      >
        <span style={{ width: `${score ?? 0}%` }} />
      </div>
      <strong className="score-value">{score == null ? '–' : Math.round(score)}</strong>
    </li>
  );
}

function StatusBadge({ status }) {
  const Icon = status === 'report_ready' ? CheckCircle2 : status === 'processing' ? Loader2 : null;
  return (
    <span className={`status status-${status}`}>
      {Icon && <Icon size={12} aria-hidden="true" />} {STATUS_LABEL[status] ?? status}
    </span>
  );
}

function EmptyState({ icon: Icon, title, children }) {
  return (
    <div className="empty-state">
      <Icon size={28} aria-hidden="true" />
      <p><strong>{title}</strong></p>
      <p className="muted small">{children}</p>
    </div>
  );
}

export default function DashboardPage() {
  const { profile, user } = useAuth();
  const { active: cooldownActive } = useCooldown();
  const { sessions, results, state, reload } = useDashboardData(user?.id);
  const [period, setPeriod] = useState(() => window.localStorage.getItem(PERIOD_KEY) || '30');
  const firstName = (profile?.full_name || '').trim().split(/\s+/)[0] || user?.email?.split('@')[0];

  const changePeriod = (value) => {
    setPeriod(value);
    window.localStorage.setItem(PERIOD_KEY, value);
  };

  const view = useMemo(() => {
    const periodSessions = inPeriod(sessions, period);
    return {
      summary: summarize(sessions, period),
      skills: skillBreakdown(periodSessions, results),
      insight: coachingInsight(sessions, results),
      notice: reportReadyNotice(sessions),
      active: byNewest(sessions).filter((s) => ACTIVE.has(s.status)),
      recent: sessions.slice(0, 5),
    };
  }, [sessions, results, period]);

  const periodLabel = PERIODS.find((p) => p.value === period)?.label.toLowerCase();
  const vsLabel = period === 'all' ? '' : 'vs previous period';
  const practice = formatPracticeTime(view.summary.current.practiceSeconds);

  return (
    <div className="dashboard">
      <div className="page-heading">
        <h1>Welcome back, {firstName}!</h1>
        <p className="muted">Choose how you want to work on your presentation today.</p>
      </div>

      <section className="grid-3" aria-label="Quick actions">
        {QUICK_ACTIONS.map(({ title, text, icon: Icon, to, action, needsNoCooldown }) => {
          const locked = needsNoCooldown && cooldownActive;
          return (
            <article className="card quick-action" key={title}>
              <span className="quick-icon" aria-hidden="true"><Icon size={20} /></span>
              <h2>{title}</h2>
              <p className="muted small">{text}</p>
              {locked ? (
                <span className="quick-link disabled">Locked during cooldown</span>
              ) : (
                <Link to={to} className="quick-link">{action} <ArrowRight size={16} aria-hidden="true" /></Link>
              )}
            </article>
          );
        })}
      </section>

      {state === 'error' && (
        <Alert kind="error">
          Your dashboard data could not be loaded.{' '}
          <button type="button" className="link-button" onClick={reload}>Try again</button>
        </Alert>
      )}

      <div className="dashboard-grid">
        <div className="dashboard-main">
          <section className="card" aria-labelledby="progress-heading" aria-busy={state === 'loading'}>
            <div className="row-between">
              <div>
                <h2 id="progress-heading">Your progress</h2>
                <p className="muted small">Completed sessions from the {periodLabel}</p>
              </div>
              <label className="period-filter">
                <span className="sr-only">Period</span>
                <select value={period} onChange={(e) => changePeriod(e.target.value)}>
                  {PERIODS.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
                </select>
              </label>
            </div>
            <div className="grid-3 stat-grid">
              <StatTile label="Total sessions" icon={FileVideo} value={view.summary.current.total}
                change={view.summary.change && <Change value={view.summary.change.total} label={vsLabel} />} />
              <StatTile label="Average score" icon={BarChart3}
                value={view.summary.current.avgScore ?? '–'} unit={view.summary.current.avgScore != null ? '/100' : ''}
                change={view.summary.change && <Change value={view.summary.change.avgScore} unit=" points" label={vsLabel} />} />
              <StatTile label="Practice time" icon={Clock} value={practice.value} unit={practice.unit}
                change={view.summary.change && (
                  <Change value={Math.round(view.summary.change.practiceSeconds / 60)} unit=" min" label={vsLabel} />
                )} />
            </div>
          </section>

          <section className="card" aria-labelledby="skills-heading">
            <h2 id="skills-heading">Skill breakdown</h2>
            {view.skills ? (
              <>
                <p className="muted small">From “{view.skills.session.title}”, your latest completed analysis</p>
                <ul className="score-list">
                  {view.skills.scores.map((s) => <ScoreBar key={s.module} label={s.label} score={s.score} />)}
                </ul>
              </>
            ) : (
              <EmptyState icon={BarChart3} title="No completed analysis yet">
                Scores for speech, body language, facial attention and content appear after your first report.
              </EmptyState>
            )}
          </section>
        </div>

        <aside className="dashboard-side" aria-label="Activity">
          <section className="card" aria-labelledby="active-heading">
            <h2 id="active-heading">Active analysis</h2>
            <p className="muted small">Jobs keep running when you leave this page.</p>
            {view.active.length ? (
              <ul className="job-list">
                {view.active.map((s) => (
                  <li key={s.id}>
                    <div className="row-between tight">
                      <strong>{s.title}</strong>
                      <StatusBadge status={s.status} />
                    </div>
                    <span className="small muted">{s.progress_label || 'Queued'}</span>
                    <div className="score-bar thin" role="progressbar" aria-label={`${s.title} progress`}
                      aria-valuemin={0} aria-valuemax={100} aria-valuenow={s.progress}>
                      <span style={{ width: `${s.progress}%` }} />
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted small">No analysis is running right now.</p>
            )}
          </section>

          <section className="card insight" aria-labelledby="insight-heading">
            <p className="eyebrow"><Sparkles size={14} aria-hidden="true" /> Coaching insight</p>
            {view.insight ? (
              <>
                <h2 id="insight-heading">{view.insight.title}</h2>
                <p>{view.insight.text}</p>
              </>
            ) : (
              <>
                <h2 id="insight-heading">Insights unlock after two reports</h2>
                <p>Complete two analysed sessions and your coach will compare them here.</p>
              </>
            )}
          </section>

          {view.notice && (
            <section className="card report-notice" aria-label="Report ready">
              <CheckCircle2 size={22} aria-hidden="true" />
              <div>
                <strong>Your report is ready</strong>
                <p className="small muted">{view.notice.title} · {relativeTime(view.notice.report_completed_at)}</p>
              </div>
              <Link to={`/analysis/${view.notice.id}`} className="btn btn-sm btn-outline">View</Link>
            </section>
          )}
        </aside>
      </div>

      <section className="card" aria-labelledby="recent-heading">
        <div className="row-between">
          <div>
            <h2 id="recent-heading">Recent sessions</h2>
            <p className="muted small">Your latest recordings, uploads and practice sessions</p>
          </div>
          <Link to="/history" className="quick-link">View all <ArrowRight size={16} aria-hidden="true" /></Link>
        </div>
        {state === 'loading' ? (
          <p className="muted"><Loader2 size={16} className="spin" aria-hidden="true" /> Loading your sessions…</p>
        ) : view.recent.length === 0 ? (
          <EmptyState icon={Mic} title="No sessions yet">
            Your practice sessions, recordings and uploads will appear here.
          </EmptyState>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th scope="col">Session</th><th scope="col">Type</th><th scope="col">Date</th><th scope="col">Status</th><th scope="col">Score</th><th scope="col"><span className="sr-only">Action</span></th></tr>
              </thead>
              <tbody>
                {view.recent.map((s) => (
                  <tr key={s.id}>
                    <th scope="row">{s.title}</th>
                    <td><span className="type-pill">{TYPE_LABEL[s.session_type]}</span></td>
                    <td>{new Date(s.created_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })}</td>
                    <td><StatusBadge status={s.status} /></td>
                    <td>{hasValidScore(s) ? Math.round(s.overall_score) : '–'}</td>
                    <td>
                      {COMPLETED.has(s.status) ? (
                        <Link to={`/analysis/${s.id}`}>Open report</Link>
                      ) : s.status === 'processing' ? (
                        <span className="muted small"><RefreshCw size={12} aria-hidden="true" /> In progress</span>
                      ) : (
                        <span className="muted small">–</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
