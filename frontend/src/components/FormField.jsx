import { CircleAlert, CircleCheck, Info, TriangleAlert } from 'lucide-react';

// UI-5.2: errors appear as text with an icon directly below the field.
export default function FormField({ id, label, error, hint, children }) {
  return (
    <div className={`field ${error ? 'field-invalid' : ''}`}>
      {label && <label htmlFor={id}>{label}</label>}
      {children}
      {error ? (
        <p className="field-error" id={`${id}-error`} role="alert">
          <CircleAlert size={14} aria-hidden="true" /> {error}
        </p>
      ) : (
        hint && <p className="field-hint" id={`${id}-hint`}>{hint}</p>
      )}
    </div>
  );
}

// UI-5.4: errors and warnings differ by icon and wording, not only by colour.
const ALERT_ICONS = { error: CircleAlert, warning: TriangleAlert, info: Info, success: CircleCheck };
const ALERT_PREFIX = { error: 'Error', warning: 'Warning', info: 'Note', success: 'Success' };

export function Alert({ kind = 'error', children }) {
  const Icon = ALERT_ICONS[kind];
  return (
    <div className={`alert alert-${kind}`} role={kind === 'error' ? 'alert' : 'status'}>
      <Icon size={18} aria-hidden="true" />
      <div>
        <span className="sr-only">{ALERT_PREFIX[kind]}: </span>
        {children}
      </div>
    </div>
  );
}
