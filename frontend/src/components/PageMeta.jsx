import { createContext, useContext, useEffect } from 'react';

// Pages tell the app layout their title and breadcrumb (FR2.7.2). Inner pages
// pass a breadcrumb such as [{ label: 'Presentations', to: '/presentations' },
// { label: 'Import PPTX' }]; top-level pages pass none and get no back link.
export const PageMetaContext = createContext(() => {});

export function usePageMeta({ title, breadcrumb } = {}) {
  const setMeta = useContext(PageMetaContext);
  // Compare by value, so pages can pass a new array on every render.
  const crumbs = JSON.stringify(breadcrumb ?? null);
  useEffect(() => {
    setMeta({ title, breadcrumb: JSON.parse(crumbs) });
    return () => setMeta(null);
  }, [setMeta, title, crumbs]);
}
