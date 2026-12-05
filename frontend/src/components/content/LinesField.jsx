import { useState } from 'react';
import { CircleAlert } from 'lucide-react';

// One item per line (slide bullets, column items). Keeps the raw text while the
// user types, so blank lines and Enter work, and passes the lines on only when
// they are within the limits. Remount it (key) when the value changes elsewhere.
export default function LinesField({ id, label, value, maxLines, maxLength, onChange, hint, rows = 4 }) {
  const [text, setText] = useState(() => (value || []).join('\n'));
  const [error, setError] = useState('');

  const update = (next) => {
    setText(next);
    const lines = next.split('\n');
    const filled = lines.filter((l) => l.trim());
    if (filled.length > maxLines) return setError(`Use up to ${maxLines} lines.`);
    if (filled.some((l) => l.trim().length > maxLength)) return setError(`Keep each line under ${maxLength} characters.`);
    setError('');
    return onChange(filled.map((l) => l.trim()));
  };

  const described = error ? `${id}-error` : hint ? `${id}-hint` : undefined;
  return (
    <div className={`field ${error ? 'field-invalid' : ''}`}>
      <label htmlFor={id}>{label}</label>
      <textarea id={id} rows={rows} value={text} onChange={(e) => update(e.target.value)}
        aria-invalid={Boolean(error)} aria-describedby={described} />
      {error ? (
        <p className="field-error" id={`${id}-error`} role="alert"><CircleAlert size={14} aria-hidden="true" /> {error}</p>
      ) : hint && <p className="field-hint" id={`${id}-hint`}>{hint}</p>}
    </div>
  );
}
