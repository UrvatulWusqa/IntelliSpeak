import { useCallback, useEffect, useRef, useState } from 'react';
import { supabase } from '../lib/supabase';

export const STALL_MS = 3000;

export const SESSION_COLUMNS =
  'id, title, session_type, status, overall_score, duration_seconds, progress, progress_label, created_at, '
  + 'report_completed_at, media_status, retention_expires_at';

// The report's session row, kept live through Realtime while analysis runs
// (spec 8.3). state: loading | ready | missing | error.
export default function useSessionProgress(sessionId) {
  const [session, setSession] = useState(null);
  const [state, setState] = useState('loading');
  const latest = useRef(0);

  const load = useCallback(async () => {
    const request = ++latest.current;
    const { data, error } = await supabase.from('sessions').select(SESSION_COLUMNS).eq('id', sessionId).maybeSingle();
    if (request !== latest.current) return;
    if (error) return setState('error');
    setSession(data);
    setState(data ? 'ready' : 'missing');
  }, [sessionId]);

  useEffect(() => {
    if (!sessionId) return undefined;
    setState('loading');
    setSession(null);
    load();
    // Progress and status changes arrive as the run moves through its steps.
    const channel = supabase
      .channel(`report-session:${sessionId}`)
      .on('postgres_changes', { event: '*', schema: 'public', table: 'sessions', filter: `id=eq.${sessionId}` }, (payload) => {
        if (payload.eventType === 'DELETE') {
          latest.current += 1;
          setSession(null);
          setState('missing');
          return;
        }
        if (!payload.new?.id) return load();
        latest.current += 1; // a slower load must not undo the newer row
        setSession((s) => (s ? { ...s, ...payload.new } : payload.new));
        setState('ready');
      })
      .subscribe();
    return () => {
      latest.current += 1;
      supabase.removeChannel(channel);
    };
  }, [sessionId, load]);

  // Safety net for a missed Realtime event: a session still at 95% ("Saving
  // results") after 3 s is read again, once per stall.
  const stalled = session?.status === 'processing' && (session?.progress ?? 0) >= 95;
  useEffect(() => {
    if (!stalled) return undefined;
    const timer = setTimeout(load, STALL_MS);
    return () => clearTimeout(timer);
  }, [stalled, session?.progress, session?.progress_label, load]);

  // The page also updates the row itself after Retry, before Realtime confirms.
  const patch = useCallback((changes) => setSession((s) => (s ? { ...s, ...changes } : s)), []);

  return { session, state, reload: load, patch };
}
