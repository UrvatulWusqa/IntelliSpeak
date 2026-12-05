import { Loader2, Plus } from 'lucide-react';
import { areaProgress, canGetMore, progressLabel } from '../../lib/exercises';

// M2-6: one focus area's exercises as a checklist (FR2.6.4, FR2.6.5).
export default function FocusAreaChecklist({ area, onToggle, onMore, moreBusy }) {
  const progress = areaProgress(area);
  const headingId = `area-${area.key}`;
  const allDone = progress.total > 0 && progress.done === progress.total;

  return (
    <section className="focus-area" aria-labelledby={headingId}>
      <div className="focus-area-head">
        <h2 id={headingId}>{area.name}</h2>
        <span className="small muted">{progressLabel(progress)}</span>
      </div>

      {progress.total === 0 ? (
        <p className="card muted small">No exercises for this area at your level yet.</p>
      ) : (
        <ul className="card exercise-list">
          {area.exercises.map((ex) => {
            const titleId = `ex-${ex.id}-title`;
            const howId = `ex-${ex.id}-how`;
            return (
              <li key={ex.id} className={ex.completed ? 'exercise done' : 'exercise'}>
                <label className="exercise-row">
                  <input type="checkbox" checked={ex.completed} aria-labelledby={titleId}
                    aria-describedby={howId} onChange={(e) => onToggle(ex.id, e.target.checked)} />
                  <span className="exercise-text">
                    <strong id={titleId}>{ex.title}</strong>
                    <span id={howId} className="muted">{ex.instructions}</span>
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      )}

      {canGetMore(area) && (
        <div className="focus-area-more">
          <p className="small muted">All done here. Keep going with the next set.</p>
          <button type="button" className="btn btn-outline" onClick={() => onMore(area.key)}
            disabled={moreBusy === area.key} aria-busy={moreBusy === area.key}>
            {moreBusy === area.key
              ? <Loader2 size={16} className="spin" aria-hidden="true" />
              : <Plus size={16} aria-hidden="true" />}
            Get 3 more
          </button>
        </div>
      )}
      {allDone && !area.more_available && (
        <p className="small muted focus-area-more">
          You’ve done every exercise for this area at your level. Nice work.
        </p>
      )}
    </section>
  );
}
