import { useCallback, useEffect, useRef, useState } from 'react';
import { apiGet, apiPost } from '../lib/api';
import { supabase } from '../lib/supabase';
import { errorMessage } from '../lib/errorMessages';
import { replaceArea, setCompleted } from '../lib/exercises';
import { useToast } from '../components/Toast';

// M2-6: focus areas and exercises from GET /api/content/coaching (spec 6.9).
// Ticks go straight to user_exercises.completed_at (the only column the
// browser may change), shown at once and rolled back if the save fails.
export default function useCoaching(userId) {
  const toast = useToast();
  const [state, setState] = useState('loading'); // loading | ready | error
  const [source, setSource] = useState('profile');
  const [areas, setAreas] = useState([]);
  const [loadError, setLoadError] = useState(null);
  const [moreBusy, setMoreBusy] = useState(null); // area key while "Get 3 more" runs
  const saving = useRef(new Set());

  const load = useCallback(async () => {
    setState('loading');
    try {
      const body = await apiGet('/api/content/coaching');
      setSource(body.source);
      setAreas(body.focus_areas);
      setState('ready');
    } catch (err) {
      setLoadError(err);
      setState('error');
    }
  }, []);

  useEffect(() => {
    if (userId) load();
  }, [userId, load]);

  const toggle = useCallback(async (exerciseId, completed) => {
    if (saving.current.has(exerciseId)) return;
    saving.current.add(exerciseId);
    setAreas((list) => setCompleted(list, exerciseId, completed));
    const { data, error } = await supabase
      .from('user_exercises')
      .update({ completed_at: completed ? new Date().toISOString() : null })
      .eq('user_id', userId)
      .eq('exercise_id', exerciseId)
      .select('exercise_id');
    saving.current.delete(exerciseId);
    if (error || !data?.length) {
      setAreas((list) => setCompleted(list, exerciseId, !completed));
      toast('Your tick wasn’t saved. Check your connection and try again.', 'error');
    }
  }, [userId, toast]);

  const getMore = useCallback(async (key) => {
    setMoreBusy(key);
    try {
      const area = await apiPost(`/api/content/coaching/${encodeURIComponent(key)}/more`);
      setAreas((list) => replaceArea(list, area));
      const added = area.exercises.filter((e) => !e.completed).length;
      toast(`${added} new ${added === 1 ? 'exercise' : 'exercises'} added.`);
    } catch (err) {
      toast(errorMessage(err), 'error');
      // The catalogue ran out, or the list changed elsewhere: show the real state.
      if (err.code === 'no_more_exercises' || err.code === 'invalid_state') load();
    } finally {
      setMoreBusy(null);
    }
  }, [toast, load]);

  return { state, source, areas, loadError, reload: load, toggle, getMore, moreBusy };
}
