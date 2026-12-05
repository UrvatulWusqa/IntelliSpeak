import { CircleAlert, RefreshCw } from 'lucide-react';
import { jobErrorMessage } from '../../lib/errorMessages';

// The script job (FR2.2.7, FR2.2.8): a live progress bar and step label while
// generating; the reason and a Retry button once it has failed. `compact` is
// the one-line version for the Presentations list.
export default function JobProgress({ presentation, onRetry, retrying = false, retryDisabled = false, compact = false }) {
  const { status, title, job_progress: progress = 0, job_label: label } = presentation;

  if (status === 'failed') {
    const message = jobErrorMessage(presentation);
    if (compact) return <span className="small job-error">{message}</span>;
    return (
      <div className="alert alert-error job-failed" role="alert">
        <CircleAlert size={18} aria-hidden="true" />
        <div>
          <p><strong>The script could not be written.</strong> {message}</p>
          <p className="small">
            Your {presentation.source === 'import' ? 'slides are' : 'outline is'} kept, and this didn’t use one of your
            AI generations.
          </p>
        </div>
        {onRetry && (
          <button type="button" className="btn btn-outline btn-sm" onClick={onRetry} disabled={retrying || retryDisabled}>
            <RefreshCw size={16} aria-hidden="true" className={retrying ? 'spin' : undefined} />
            {retrying ? 'Starting…' : 'Retry'}
          </button>
        )}
      </div>
    );
  }

  if (status !== 'generating') return null;

  const bar = (
    <div className="score-bar thin job-bar" role="progressbar" aria-label={`Writing the script for ${title}`}
      aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress} aria-valuetext={`${progress}%, ${label || 'starting'}`}>
      <span style={{ width: `${Math.max(progress, 3)}%` }} />
    </div>
  );
  if (compact) return <span className="job-compact">{bar}<span className="small muted">{label}</span></span>;

  return (
    <section className="card job-progress" aria-labelledby="job-heading">
      <div className="row-between tight">
        <h2 id="job-heading">Writing your script</h2>
        <span className="small muted">{progress}%</span>
      </div>
      {bar}
      <p className="small muted" aria-live="polite">{label || 'Getting started'}</p>
      <p className="small muted">
        This usually takes under a minute. You can leave this page: the script keeps being written, and you’ll get a
        notification when it’s ready.
      </p>
    </section>
  );
}
