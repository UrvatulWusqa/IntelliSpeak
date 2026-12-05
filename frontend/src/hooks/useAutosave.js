import { useEffect, useRef, useState } from 'react';
import { createAutosaver } from '../lib/autosave';

// One autosaver per page (spec 6.5). `save(key, value)` does the Supabase write.
// Pending changes are sent when the page is hidden or left, and the browser
// warns before closing only while something is unsaved.
export default function useAutosave(save) {
  const [status, setStatus] = useState('idle');
  const saveRef = useRef(save);
  saveRef.current = save;
  const saverRef = useRef(null);
  if (!saverRef.current) {
    saverRef.current = createAutosaver({ save: (...args) => saveRef.current(...args), onStatus: setStatus });
  }
  const saver = saverRef.current;

  useEffect(() => {
    const onHide = () => document.visibilityState === 'hidden' && saver.flush();
    const warn = (e) => {
      if (!saver.hasUnsaved()) return;
      saver.flush();
      e.preventDefault();
      e.returnValue = '';
    };
    document.addEventListener('visibilitychange', onHide);
    window.addEventListener('beforeunload', warn);
    return () => {
      document.removeEventListener('visibilitychange', onHide);
      window.removeEventListener('beforeunload', warn);
      saver.flush(); // leaving the page inside the app
    };
  }, [saver]);

  return { saver, status };
}
