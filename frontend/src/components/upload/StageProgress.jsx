import { STAGE_LABELS, overallProgress } from '../../lib/media/uploadMessages';

// One bar for the whole job (FR4.1.6), with the current stage and its percentage.
export default function StageProgress({ status, progress, compressed }) {
  const label = STAGE_LABELS[status] ?? 'Working';
  const pct = progress == null ? null : Math.round(progress * 100);
  const overall = Math.round(overallProgress(status, progress, compressed) * 100);
  const text = pct == null ? label : `${label} ${pct}%`;
  return (
    <div className="stage-progress">
      <div className="row-between tight">
        <span className="stage-label" aria-live="polite">{text}</span>
        <span className="small muted">{overall}%</span>
      </div>
      <div className="score-bar" role="progressbar" aria-label="Upload progress" aria-valuemin={0} aria-valuemax={100}
        aria-valuenow={overall} aria-valuetext={`${overall}%, ${text}`}>
        <span style={{ width: `${Math.max(overall, 2)}%` }} />
      </div>
    </div>
  );
}
