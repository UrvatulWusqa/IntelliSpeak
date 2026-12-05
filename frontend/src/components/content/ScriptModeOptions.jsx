import UsageHint from './UsageHint';
import { remaining } from '../../hooks/useUsage';
import { DURATIONS, SCRIPT_MODES } from '../../lib/importFile';

// M2-5: how the script is made (FR2.5.4). Radio cards; "Write it with AI"
// adds the talk length its word budgets are based on (spec 6.1).
export default function ScriptModeOptions({ value, onChange, duration, onDuration, usage, notesCount, disabled = false }) {
  const left = remaining(usage, 'generation');
  const outOfGenerations = left === 0;

  return (
    <fieldset className="script-modes" disabled={disabled}>
      <legend>How should we make the script?</legend>
      {SCRIPT_MODES.map((mode) => {
        const off = mode.key === 'ai' && outOfGenerations;
        const selected = value === mode.key;
        return (
          <div key={mode.key} className={`mode-card ${selected ? 'selected' : ''} ${off ? 'off' : ''}`}>
            <label className="mode-option">
              <input type="radio" name="script-mode" value={mode.key} checked={selected} disabled={off}
                onChange={() => onChange(mode.key)} aria-describedby={`mode-${mode.key}-hint`} />
              <span>
                <span className="mode-label">{mode.label}</span>
                <span id={`mode-${mode.key}-hint`} className="small muted mode-hint">
                  {mode.key === 'notes' && notesCount === 0 ? 'Your file has no speaker notes, so every slide starts empty.' : mode.hint}
                  {mode.key === 'ai' && left > 0 && ` ${left} left today.`}
                  {mode.key === 'ai' && outOfGenerations && <> <UsageHint usage={usage} /></>}
                </span>
              </span>
            </label>
            {mode.key === 'ai' && selected && (
              <label className="mode-length">
                <span className="field-label">Talk length</span>
                <select value={duration} onChange={(e) => onDuration(Number(e.target.value))}>
                  {DURATIONS.map((m) => <option key={m} value={m}>{m} minutes</option>)}
                </select>
              </label>
            )}
          </div>
        );
      })}
    </fieldset>
  );
}
