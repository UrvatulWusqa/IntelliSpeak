import { useCallback, useEffect, useRef, useState } from 'react';
import { supabase } from '../lib/supabase';

// The speech result row (spec 6.13, in analysis_results.metrics), the speech
// run's error code, and the titles of the recommended exercises. Loaded again
// whenever the session's status changes, so a finished run shows at once.
// state: idle | loading | ready | error.
export default function useSpeechResult(sessionId, status) {
  const [data, setData] = useState({ row: null, run: null, exercises: {} });
  const [state, setState] = useState('idle');
  const latest = useRef(0);

  const load = useCallback(async () => {
    const request = ++latest.current;
    setState((s) => (s === 'ready' ? s : 'loading'));
    const [result, run] = await Promise.all([
      supabase.from('analysis_results').select('status, score, metrics, error_message, scoring_version, updated_at')
        .eq('session_id', sessionId).eq('module', 'speech').maybeSingle(),
      supabase.from('analysis_module_runs').select('status, error_code, attempts')
        .eq('session_id', sessionId).eq('module', 'speech').maybeSingle(),
    ]);
    if (request !== latest.current) return;
    if (result.error || run.error) return setState('error');

    const ids = [...new Set((result.data?.metrics?.recommendations ?? []).flatMap((r) => r.exercises ?? []))];
    let exercises = {};
    if (ids.length) {
      // Titles are a nicety: without them the links still work.
      const { data: rows } = await supabase.from('exercise_catalog').select('id, title').in('id', ids);
      if (request !== latest.current) return;
      exercises = Object.fromEntries((rows ?? []).map((r) => [r.id, r.title]));
    }
    setData({ row: result.data, run: run.data, exercises });
    setState('ready');
  }, [sessionId]);

  useEffect(() => {
    if (!sessionId || !status) return undefined;
    load();
    return () => { latest.current += 1; };
  }, [sessionId, status, load]);

  const row = data.row;
  return {
    state,
    result: row?.status === 'completed' ? row.metrics : null,
    // Unavailable results keep the reason; a run that never saved one has its error code.
    reason: row?.metrics?.unavailable_reason ?? row?.error_message ?? data.run?.error_code ?? null,
    quality: row?.metrics?.quality ?? null,
    run: data.run,
    exercises: data.exercises,
    reload: load,
  };
}
