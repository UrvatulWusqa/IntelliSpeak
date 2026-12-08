import { useEffect, useState } from 'react';
import { Link, Navigate } from 'react-router-dom';
import { BarChart3 } from 'lucide-react';
import { usePageMeta } from '../components/PageMeta';
import { useAuth } from '../context/AuthContext';
import { supabase } from '../lib/supabase';
import { REPORTABLE } from '../lib/report';

// "Reports" in the sidebar opens the newest report until Module 10 builds the
// list (spec 8.1).
export default function ReportsIndexPage() {
  usePageMeta({ title: 'Reports' });
  const { user } = useAuth();
  const [state, setState] = useState({ status: 'loading', id: null });

  useEffect(() => {
    if (!user?.id) return undefined;
    let live = true;
    supabase.from('sessions').select('id').in('status', [...REPORTABLE])
      .order('created_at', { ascending: false }).limit(1)
      .then(({ data, error }) => {
        if (!live) return;
        if (error) setState({ status: 'error', id: null });
        else setState({ status: data.length ? 'found' : 'empty', id: data[0]?.id ?? null });
      });
    return () => { live = false; };
  }, [user?.id]);

  if (state.status === 'found') return <Navigate to={`/reports/${state.id}`} replace />;
  return (
    <div className="page">
      <div className="card report-empty" aria-busy={state.status === 'loading'}>
        {state.status === 'loading' ? (
          <span className="skeleton skeleton-line" style={{ width: '50%' }} />
        ) : (
          <>
            <BarChart3 size={28} aria-hidden="true" />
            <h1>{state.status === 'error' ? 'We couldn’t load your reports' : 'No reports yet'}</h1>
            <p className="muted">
              {state.status === 'error'
                ? 'Check your connection and try again.'
                : 'Upload a recording of your talk and your first report appears here.'}
            </p>
            <Link to="/upload" className="btn btn-primary">Upload a video</Link>
          </>
        )}
      </div>
    </div>
  );
}
