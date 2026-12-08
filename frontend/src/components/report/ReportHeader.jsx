import { CheckCircle2, CircleAlert, Loader2 } from 'lucide-react';
import { formatDate, reportStatus, sessionMeta } from '../../lib/report';

const STATUS_ICON = { report_ready: CheckCircle2, failed: CircleAlert, partial_results: CircleAlert, processing: Loader2 };

// Title with the session switcher, "Uploaded recording · date · duration",
// the speech score marked "Speech only" until Module 8, and the status pill
// (FR4.6.1, FR4.6.2). Download comes with Module 9.
export default function ReportHeader({ session, sessions, score, onSwitch }) {
  const status = reportStatus(session.status);
  const Icon = STATUS_ICON[status.tone];
  const others = sessions.filter((s) => s.id !== session.id);
  return (
    <header className="report-header">
      <div className="report-title">
        <div className="report-title-row">
          <h1>{session.title}</h1>
          {others.length > 0 && (
            <select className="report-switcher" aria-label="Open another report" value="" onChange={(e) => e.target.value && onSwitch(e.target.value)}>
              <option value="">Other reports</option>
              {others.map((s) => (
                <option key={s.id} value={s.id}>{s.title} · {formatDate(s.created_at)}</option>
              ))}
            </select>
          )}
        </div>
        <p className="muted report-meta">
          {sessionMeta(session).split(' · ').map((part, i) => (
            <span key={part}>{i > 0 && ' · '}<span className="nowrap">{part}</span></span>
          ))}
        </p>
      </div>
      <div className="report-score-block">
        {score != null && (
          <div className="report-score">
            <span className="small muted">Speech only</span>
            <span><strong>{Math.round(score)}</strong><span className="muted">/100</span></span>
          </div>
        )}
        <span className={`status status-${status.tone}`}>
          {Icon && <Icon size={12} aria-hidden="true" />} {status.label}
        </span>
      </div>
    </header>
  );
}
