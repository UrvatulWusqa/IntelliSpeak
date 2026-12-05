import { Plus, RefreshCw, X } from 'lucide-react';

const MIN = 3;
const MAX = 5;
const MAX_LENGTH = 60;

// Teleprompter points (spec 6.6), folded under the script and editable by hand
// (agreed in Phase 5): 3 to 5 lines of up to 60 characters. Editing the script
// marks them out of date, with Refresh (1 refine message, FR2.3.4).
export default function TalkingPoints({ points, stale, onChange, onRefresh, refreshing, refreshDisabled, refreshHint }) {
  const list = points || [];
  const filled = list.filter((p) => p.trim()).length;
  const tooFew = list.length > 0 && filled < MIN;
  const outOfDate = stale && filled > 0;

  const set = (i, value) => onChange(list.map((p, j) => (j === i ? value : p)));
  const remove = (i) => onChange(list.filter((_, j) => j !== i));
  const add = () => onChange([...list, '']);

  return (
    <details className="talking-points">
      <summary>
        Teleprompter points ({filled})
        <span className={outOfDate ? 'points-stale' : 'muted'}>
          {' · '}{outOfDate ? 'May be out of date: the script changed' : 'created from your script'}
        </span>
      </summary>
      <p className="small muted">Short cues shown while you practise. Keep 3 to 5, each under {MAX_LENGTH} characters.</p>
      {list.length === 0 && <p className="small muted">No points yet. They are written with the script.</p>}
      {onRefresh && (outOfDate || list.length === 0) && (
        <p className="points-refresh">
          <button type="button" className="btn btn-outline btn-sm" onClick={onRefresh} disabled={refreshing || refreshDisabled}
            aria-describedby="points-refresh-hint">
            <RefreshCw size={14} aria-hidden="true" className={refreshing ? 'spin' : undefined} />
            {refreshing ? ' Refreshing…' : ' Refresh from the script'}
          </button>
          <span className="small muted" id="points-refresh-hint">{refreshHint}</span>
        </p>
      )}
      <ol className="points-list">
        {list.map((point, i) => (
          // eslint-disable-next-line react/no-array-index-key -- points have no ids; order is the identity
          <li key={i}>
            <label className="sr-only" htmlFor={`point-${i}`}>Point {i + 1}</label>
            <input id={`point-${i}`} value={point} maxLength={MAX_LENGTH} onChange={(e) => set(i, e.target.value)} />
            <button type="button" className="icon-button" aria-label={`Remove point ${i + 1}`}
              disabled={list.length <= MIN} onClick={() => remove(i)}>
              <X size={16} aria-hidden="true" />
            </button>
          </li>
        ))}
      </ol>
      {tooFew && <p className="field-error" role="alert">Keep at least {MIN} points; they aren’t saved until then.</p>}
      {list.length < MAX && (
        <button type="button" className="link-button add-slide" onClick={add}>
          <Plus size={16} aria-hidden="true" /> Add point
        </button>
      )}
    </details>
  );
}
