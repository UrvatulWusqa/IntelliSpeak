import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ChevronRight, FileText, Plus, Search } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import usePresentations from '../hooks/usePresentations';
import { usePageMeta } from '../components/PageMeta';
import { Alert } from '../components/FormField';
import PresentationStatusBadge from '../components/content/PresentationStatusBadge';
import JobProgress from '../components/content/JobProgress';
import { matchesSearch, presentationMeta, presentationPath } from '../lib/presentationStatus';
import { relativeTime } from '../lib/dashboard';

const capitalise = (text) => text.charAt(0).toUpperCase() + text.slice(1);

function HeaderActions() {
  return (
    <div className="page-actions">
      <Link to="/presentations/import" className="btn btn-outline">Import PPTX</Link>
      <Link to="/presentations/new" className="btn btn-primary"><Plus size={18} aria-hidden="true" /> New presentation</Link>
    </div>
  );
}

// M2-1: the user's presentations, newest change first, with live status (FR2.1).
export default function PresentationsPage() {
  usePageMeta({ title: 'Presentations' });
  const { user } = useAuth();
  const { presentations, state, reload } = usePresentations(user?.id);
  const [query, setQuery] = useState('');
  const shown = useMemo(() => presentations.filter((p) => matchesSearch(p, query)), [presentations, query]);
  const count = presentations.length;

  return (
    <div className="content-page content-wide">
      <div className="row-between page-top">
        <div className="page-heading">
          <h1>Presentations</h1>
          <p className="muted">Scripts and slides you can practise with.</p>
        </div>
        {count > 0 && <HeaderActions />}
      </div>

      {state === 'error' && (
        <Alert kind="error">
          Your presentations could not be loaded.{' '}
          <button type="button" className="link-button" onClick={reload}>Try again</button>
        </Alert>
      )}

      {state === 'loading' && (
        <section className="card list-card" aria-busy="true" aria-label="Loading presentations">
          {[0, 1, 2].map((i) => (
            <div className="list-row" key={i}>
              <div className="list-row-text">
                <span className="skeleton skeleton-line" />
                <span className="skeleton skeleton-line short" />
              </div>
            </div>
          ))}
        </section>
      )}

      {state === 'ready' && count === 0 && (
        <section className="card empty-state presentations-empty">
          <FileText size={32} aria-hidden="true" />
          <p><strong>No presentations yet</strong></p>
          <p className="muted">Create one from a topic with AI, or import a PowerPoint you already have.</p>
          <HeaderActions />
        </section>
      )}

      {state === 'ready' && count > 0 && (
        <section className="card list-card" aria-labelledby="presentations-count">
          <div className="list-head">
            <span id="presentations-count" className="muted">{count} {count === 1 ? 'presentation' : 'presentations'}</span>
            <label className="search-field">
              <Search size={16} aria-hidden="true" />
              <span className="sr-only">Search presentations by title</span>
              <input type="search" placeholder="Search" value={query} onChange={(e) => setQuery(e.target.value)} />
            </label>
          </div>
          {shown.length === 0 ? (
            <p className="muted list-empty" role="status">No presentations match “{query.trim()}”.</p>
          ) : (
            <ul className="presentation-list">
              {shown.map((p) => (
                <li key={p.id}>
                  <Link to={presentationPath(p)} className="list-row">
                    <span className="list-row-text">
                      <strong>{p.title}</strong>
                      <span className="small muted">{presentationMeta(p)}</span>
                      {p.status === 'generating' && <JobProgress presentation={p} compact />}
                    </span>
                    <PresentationStatusBadge status={p.status} />
                    <span className="small muted list-time">{capitalise(relativeTime(p.updated_at))}</span>
                    <ChevronRight size={18} aria-hidden="true" className="muted" />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}
