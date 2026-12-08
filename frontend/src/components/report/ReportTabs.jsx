import { useCallback, useLayoutEffect, useRef, useState } from 'react';
import { TABS } from '../../lib/report';

export const tabId = (key) => `report-tab-${key}`;
export const panelId = (key) => `report-panel-${key}`;

const EDGE = 40; // the fade's width: keep the active tab clear of it

// The five report tabs (FR8.4) as ARIA tabs: arrow keys, Home and End move
// between them, and the URL keeps the choice so reloads open the same tab.
// When they don't fit, the row scrolls, fades on the side with more tabs, and
// keeps the active tab in view.
export default function ReportTabs({ active, onChange }) {
  const refs = useRef({});
  const list = useRef(null);
  const [fade, setFade] = useState({ left: false, right: false });

  const measure = useCallback(() => {
    const el = list.current;
    if (!el) return;
    const left = el.scrollLeft > 2;
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 2;
    setFade((f) => (f.left === left && f.right === right ? f : { left, right }));
  }, []);

  useLayoutEffect(() => {
    const el = list.current;
    const tab = refs.current[active];
    if (el && tab) {
      const start = tab.offsetLeft;
      const end = start + tab.offsetWidth;
      if (start < el.scrollLeft + EDGE) el.scrollLeft = Math.max(0, start - EDGE);
      else if (end > el.scrollLeft + el.clientWidth - EDGE) el.scrollLeft = end - el.clientWidth + EDGE;
    }
    measure();
  }, [active, measure]);

  useLayoutEffect(() => {
    const el = list.current;
    if (!el) return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [measure]);

  const move = (event, index) => {
    const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: TABS.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    const tab = TABS[(next + TABS.length) % TABS.length];
    onChange(tab.key);
    refs.current[tab.key]?.focus({ preventScroll: true });
  };
  return (
    <div className={`report-tabs-wrap${fade.left ? ' fade-left' : ''}${fade.right ? ' fade-right' : ''}`}>
      <div className="report-tabs" role="tablist" aria-label="Report sections" ref={list} onScroll={measure}>
        {TABS.map((t, i) => (
          <button key={t.key} type="button" role="tab" id={tabId(t.key)} aria-controls={panelId(t.key)}
            aria-selected={active === t.key} tabIndex={active === t.key ? 0 : -1}
            ref={(el) => { refs.current[t.key] = el; }}
            onClick={() => onChange(t.key)} onKeyDown={(e) => move(e, i)}>
            {t.label}
          </button>
        ))}
      </div>
    </div>
  );
}
