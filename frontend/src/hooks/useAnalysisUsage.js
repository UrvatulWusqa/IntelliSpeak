import { useEffect, useState } from 'react';
import { apiGet } from '../lib/api';

// This month's analyses against the Modal allowance (GET /api/analysis/usage).
// null until read, or when it can't be read: the page then says nothing and
// the server's own check (analysis_busy) still applies.
export default function useAnalysisUsage() {
  const [usage, setUsage] = useState(null);
  useEffect(() => {
    let live = true;
    apiGet('/api/analysis/usage').then((u) => { if (live) setUsage(u); }).catch(() => {});
    return () => { live = false; };
  }, []);
  return usage;
}
