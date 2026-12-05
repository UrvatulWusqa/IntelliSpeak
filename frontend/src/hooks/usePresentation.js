import { useCallback, useEffect, useRef, useState } from 'react';
import { supabase } from '../lib/supabase';

const SLIDE_COLUMNS = 'id, position, title, bullets, script, talking_points, points_stale, layout, layout_data, word_count, '
  + 'image_path, speaker_notes';

// One presentation and its slides (spec 8.3), with live updates to the
// presentation row (status, job progress, totals). RLS returns nothing for
// someone else's presentation, which shows as not found.
export default function usePresentation(id) {
  const [presentation, setPresentation] = useState(null);
  const [slides, setSlides] = useState([]);
  const [state, setState] = useState('loading'); // loading | ready | not_found | error
  // Only the newest load may apply its reply. Otherwise an older, slower reply
  // (React runs the mount effect twice in development, and reloads can overlap)
  // lands after the user has typed and puts the old text back.
  const latest = useRef(0);

  const load = useCallback(async () => {
    const request = ++latest.current;
    const [deck, rows] = await Promise.all([
      supabase.from('presentations').select('*').eq('id', id).maybeSingle(),
      supabase.from('presentation_slides').select(SLIDE_COLUMNS).eq('presentation_id', id).order('position'),
    ]);
    if (request !== latest.current) return;
    if (deck.error || rows.error) return setState('error');
    if (!deck.data) return setState('not_found');
    setPresentation(deck.data);
    setSlides(rows.data);
    setState('ready');
  }, [id]);

  useEffect(() => {
    setState('loading');
    load();
    const channel = supabase
      .channel(`presentation:${id}`)
      .on('postgres_changes', { event: 'UPDATE', schema: 'public', table: 'presentations', filter: `id=eq.${id}` },
        ({ new: row }) => setPresentation((current) => ({ ...current, ...row })))
      .on('postgres_changes', { event: 'DELETE', schema: 'public', table: 'presentations', filter: `id=eq.${id}` },
        () => setState('not_found'))
      .subscribe();
    return () => {
      latest.current += 1; // a load still in flight no longer applies
      supabase.removeChannel(channel);
    };
  }, [id, load]);

  return { presentation, setPresentation, slides, setSlides, state, reload: load };
}
