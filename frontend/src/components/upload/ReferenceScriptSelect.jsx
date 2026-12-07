// FR4.1.4: an optional Module 2 presentation to compare the talk with later (Module 7).
export default function ReferenceScriptSelect({ presentations, state, value, onChange, disabled = false }) {
  const loading = state === 'loading';
  return (
    <div className="field">
      <label htmlFor="reference-script">
        Reference script <span className="optional">Optional</span>
      </label>
      <select id="reference-script" value={value} onChange={(e) => onChange(e.target.value)}
        disabled={disabled || loading} aria-describedby="reference-script-hint">
        <option value="">{loading ? 'Loading your presentations…' : 'No reference script'}</option>
        {presentations.map((p) => (
          <option key={p.id} value={p.id}>{p.title}</option>
        ))}
      </select>
      <p className="field-hint" id="reference-script-hint">
        {state === 'error'
          ? 'We couldn’t load your presentations. You can still upload without one.'
          : 'Pick the presentation you were giving, so a later version can compare what you said with your script.'}
      </p>
    </div>
  );
}
