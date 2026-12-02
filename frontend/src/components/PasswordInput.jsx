import { useState } from 'react';
import { Check, Eye, EyeOff, X } from 'lucide-react';
import { checkPassword } from '../lib/password';

// FR1.2: masked by default, with a show/hide toggle.
export default function PasswordInput({ id, value, onChange, onBlur, autoComplete, placeholder, invalid, describedBy }) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="input-with-button">
      <input
        id={id}
        type={visible ? 'text' : 'password'}
        autoComplete={autoComplete}
        placeholder={placeholder}
        value={value}
        onChange={onChange}
        onBlur={onBlur}
        aria-invalid={invalid || undefined}
        aria-describedby={describedBy}
      />
      <button
        type="button"
        className="input-button"
        onClick={() => setVisible((v) => !v)}
        aria-label={visible ? 'Hide password' : 'Show password'}
        aria-pressed={visible}
      >
        {visible ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
      </button>
    </div>
  );
}

// Live checklist of the strength rules, shown while creating a password.
export function PasswordRules({ id, password }) {
  const { results } = checkPassword(password);
  return (
    <ul className="password-rules" id={id} aria-label="Password requirements">
      {results.map((r) => (
        <li key={r.id} className={r.ok ? 'ok' : ''}>
          {r.ok ? <Check size={14} aria-hidden="true" /> : <X size={14} aria-hidden="true" />}
          {r.label}
          <span className="sr-only">{r.ok ? ' (met)' : ' (not met)'}</span>
        </li>
      ))}
    </ul>
  );
}
