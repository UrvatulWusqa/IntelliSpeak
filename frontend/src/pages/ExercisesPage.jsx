import { Link } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import useCoaching from '../hooks/useCoaching';
import { usePageMeta } from '../components/PageMeta';
import { Alert } from '../components/FormField';
import FocusAreaChecklist from '../components/content/FocusAreaChecklist';
import { errorMessage } from '../lib/errorMessages';
import { overallProgress, percent, progressLabel, SOURCE_NOTES } from '../lib/exercises';

function LoadingAreas() {
  return (
    <div className="content-page" aria-busy="true" aria-label="Loading exercises">
      {[0, 1, 2].map((i) => (
        <section className="focus-area" key={i}>
          <span className="skeleton skeleton-line short" />
          <div className="card exercise-list">
            {[0, 1, 2].map((j) => (
              <div className="exercise-row" key={j}>
                <span className="skeleton exercise-box" />
                <span className="exercise-text">
                  <span className="skeleton skeleton-line short" />
                  <span className="skeleton skeleton-line" />
                </span>
              </div>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}

// M2-6: checklists for the user's focus areas (FR2.6).
export default function ExercisesPage() {
  usePageMeta({ title: 'Exercises' });
  const { user } = useAuth();
  const { state, source, areas, loadError, reload, toggle, getMore, moreBusy } = useCoaching(user?.id);
  const overall = overallProgress(areas);

  return (
    <div className="content-page content-narrow exercises-page">
      <div className="row-between page-top">
        <div className="page-heading">
          <h1>Exercises</h1>
          <p className="muted">Picked for your focus areas. Tick each one off when you have done it.</p>
        </div>
        {state === 'ready' && overall.total > 0 && (
          <div className="exercises-overall">
            <span id="overall-progress" aria-live="polite"><strong>{progressLabel(overall)}</strong></span>
            <div className="score-bar thin" role="progressbar" aria-labelledby="overall-progress"
              aria-valuemin={0} aria-valuemax={overall.total} aria-valuenow={overall.done}>
              <span style={{ width: `${percent(overall)}%` }} />
            </div>
          </div>
        )}
      </div>

      {state === 'error' && (
        <Alert kind="error">
          {errorMessage(loadError)}{' '}
          <button type="button" className="link-button" onClick={reload}>Try again</button>
        </Alert>
      )}

      {state === 'loading' && <LoadingAreas />}

      {state === 'ready' && areas.map((area) => (
        <FocusAreaChecklist key={area.key} area={area} onToggle={toggle} onMore={getMore} moreBusy={moreBusy} />
      ))}

      {state === 'ready' && (
        <p className="small muted exercises-source">
          {SOURCE_NOTES[source] ?? SOURCE_NOTES.profile}
          {source === 'profile' && (
            <> You can change your feedback preferences in your <Link to="/profile">profile</Link>.</>
          )}
        </p>
      )}
    </div>
  );
}
