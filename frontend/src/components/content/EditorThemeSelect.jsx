import { THEMES } from './ThemePicker';

// The slide theme in the editor header: a select with a colour dot (spec 8.2).
export default function EditorThemeSelect({ value, onChange, disabled }) {
  const current = THEMES.find((t) => t.key === value) || THEMES[0];
  return (
    <label className="theme-select">
      <span className="sr-only">Slide theme</span>
      <span className="theme-dot" style={{ background: current.dark }} aria-hidden="true">
        <span style={{ background: current.accentOnDark }} />
      </span>
      <select value={current.key} onChange={(e) => onChange(e.target.value)} disabled={disabled}>
        {THEMES.map((t) => <option key={t.key} value={t.key}>{t.name}</option>)}
      </select>
    </label>
  );
}
