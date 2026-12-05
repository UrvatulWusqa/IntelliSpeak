// Single choice as a row of pill buttons with aria-pressed (spec 8.2).
export default function ChipGroup({ id, label, options, value, onChange, error }) {
  return (
    <div className={`field ${error ? 'field-invalid' : ''}`}>
      <span className="field-label" id={`${id}-label`}>{label}</span>
      <div className="chips" role="group" aria-labelledby={`${id}-label`}>
        {options.map((o) => (
          <button key={o.value} type="button" className={`chip ${value === o.value ? 'selected' : ''}`}
            aria-pressed={value === o.value} onClick={() => onChange(o.value)}>
            {o.label}
          </button>
        ))}
      </div>
      {error && <p className="field-error" role="alert">{error}</p>}
    </div>
  );
}
