import { useCallback, useEffect, useState } from 'react';
import { apiGet } from '../lib/api';

// Today's AI use (GET /usage, FR2.8.4). Call refresh() after every AI action.
export default function useUsage() {
  const [usage, setUsage] = useState(null);

  const refresh = useCallback(async () => {
    try {
      setUsage(await apiGet('/api/content/usage'));
    } catch {
      setUsage(null); // the hint is left out rather than showing a wrong number
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  return { usage, refresh };
}

export function remaining(usage, bucket) {
  const b = usage?.[bucket];
  return b ? Math.max(0, b.limit - b.used) : null;
}
