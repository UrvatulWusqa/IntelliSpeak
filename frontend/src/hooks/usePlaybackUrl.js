import { useCallback, useEffect, useRef, useState } from 'react';
import { apiGet } from '../lib/api';
import { refreshDelay } from '../lib/report';

// The signed viewing link from GET /api/recordings/{id}/playback (spec 5.1),
// fetched on the first play and again shortly before it expires.
// state: idle | loading | ready | gone | error.
export default function usePlaybackUrl(sessionId) {
  const [link, setLink] = useState(null);
  const [state, setState] = useState('idle');
  const [error, setError] = useState(null);
  const timer = useRef(null);
  const alive = useRef(true);

  const fetchLink = useCallback(async () => {
    clearTimeout(timer.current);
    try {
      const body = await apiGet(`/api/recordings/${sessionId}/playback`);
      if (!alive.current) return null;
      setLink(body);
      setState('ready');
      const wait = refreshDelay(body.expires_at);
      if (wait != null) timer.current = setTimeout(fetchLink, wait);
      return body;
    } catch (err) {
      if (!alive.current) return null;
      setError(err);
      setState(err.code === 'recording_deleted' ? 'gone' : 'error');
      return null;
    }
  }, [sessionId]);

  // Resolves to the link, or null when there isn't one.
  const load = useCallback(async () => {
    if (link && state === 'ready') return link;
    setState('loading');
    return fetchLink();
  }, [link, state, fetchLink]);

  useEffect(() => {
    alive.current = true;
    setLink(null);
    setState('idle');
    setError(null);
    return () => {
      alive.current = false;
      clearTimeout(timer.current);
    };
  }, [sessionId]);

  return { link, state, error, load };
}
