import { useRef } from 'react';
import { TABS } from '../../lib/report';

export const tabId = (key) => `report-tab-${key}`;
export const panelId = (key) => `report-panel-${key}`;

// The five report tabs (FR8.4) as ARIA tabs: arrow keys, Home and End move
// between them, and the URL keeps the choice so reloads open the same tab.
export default function ReportTabs({ active, onChange }) {
  const refs = useRef({});
  const move = (event, index) => {
    const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: TABS.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    const tab = TABS[(next + TABS.length) % TABS.length];
    onChange(tab.key);
    refs.current[tab.key]?.focus();
  };
  return (
    <div className="report-tabs" role="tablist" aria-label="Report sections">
      {TABS.map((t, i) => (
        <button key={t.key} type="button" role="tab" id={tabId(t.key)} aria-controls={panelId(t.key)}
          aria-selected={active === t.key} tabIndex={active === t.key ? 0 : -1}
          ref={(el) => { refs.current[t.key] = el; }}
          onClick={() => onChange(t.key)} onKeyDown={(e) => move(e, i)}>
          {t.label}
        </button>
      ))}
    </div>
  );
}
