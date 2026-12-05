import design from '../../../../shared/slide-design/themes.json';

export const THEMES = design.order.map((key) => ({ key, ...design.themes[key] }));

// Swatch radios for the slide theme (M2-2, FR2.9.1).
export default function ThemePicker({ value, onChange }) {
  return (
    <fieldset className="field theme-picker">
      <legend className="field-label">Slide theme</legend>
      <div className="theme-options">
        {THEMES.map((t) => (
          <label key={t.key} className={`theme-option ${value === t.key ? 'selected' : ''}`}>
            <input type="radio" name="theme" value={t.key} checked={value === t.key} onChange={() => onChange(t.key)} />
            <span className="theme-swatch" style={{ background: t.dark }} aria-hidden="true">
              <span style={{ background: t.accentOnDark }} />
            </span>
            <span className="theme-name">{t.name}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
