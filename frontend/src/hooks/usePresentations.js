import { useCallback, useEffect, useState } from 'react';
import { supabase } from '../lib/supabase';

const COLUMNS = 'id, title, status, source, slide_count, est_seconds, duration_min, job_progress, job_label, updated_at';
const byNewest = (a, b) => new Date(b.updated_at) - new Date(a.updated_at);

// The user's presentations, newest change first (FR2.1.1), kept live (FR2.1.4).
export default function usePresentations(userId) {
  const [presentations, setPresentations] = useState([]);
  const [state, setState] = useState('loading'); // loading | ready | error

  const load = useCallback(async () => {
    setState('loading');
    const { data, error } = await supabase.from('presentations').select(COLUMNS).order('updated_at', { ascending: false });
    if (error) return setState('error');
    setPresentations(data);
    setState('ready');
  }, []);

  useEffect(() => {
    if (!userId) return undefined;
    load();
    const channel = supabase
      .channel(`presentations:${userId}`)
      .on('postgres_changes', { event: '*', schema: 'public', table: 'presentations', filter: `user_id=eq.${userId}` },
        ({ eventType, new: row, old }) => {
          setPresentations((list) => {
            const rest = list.filter((p) => p.id !== (row?.id ?? old?.id));
            return eventType === 'DELETE' ? rest : [...rest, row].sort(byNewest);
          });
        })
      .subscribe();
    return () => {
      supabase.removeChannel(channel);
    };
  }, [userId, load]);

  return { presentations, state, reload: load };
}
