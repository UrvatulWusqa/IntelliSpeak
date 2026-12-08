import { Link } from 'react-router-dom';
import { Dumbbell } from 'lucide-react';
import { exerciseCount } from '../../lib/report';

// Coaching recommendations (FR9.8): numbered, each with its exercises.
export default function RecommendationList({ recommendations, exercises }) {
  if (!recommendations.length) {
    return <p className="muted">No changes to suggest this time. Keep practising the way you are.</p>;
  }
  return (
    <ol className="recommendation-list">
      {recommendations.map((r, i) => {
        const ids = r.exercises ?? [];
        const titles = ids.map((id) => exercises[id]).filter(Boolean);
        return (
          <li key={r.trigger ?? r.title}>
            <span className="recommendation-number" aria-hidden="true">{String(i + 1).padStart(2, '0')}</span>
            <div>
              <h3>{r.title}</h3>
              <p className="muted">{r.text}</p>
              {ids.length > 0 && (
                <p className="recommendation-practise small">
                  <Link to="/exercises"><Dumbbell size={14} aria-hidden="true" /> {exerciseCount(ids.length)}</Link>
                  {titles.length > 0 && <span className="muted">{titles.join(' · ')}</span>}
                </p>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
