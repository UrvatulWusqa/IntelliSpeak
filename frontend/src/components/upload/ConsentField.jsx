import { Eye } from 'lucide-react';

export const CONSENT_TEXT = 'Only you can see this recording. It’s deleted after 14 days; your scores and report are kept.';

// FR4.1.5: the privacy notice and the required consent tick.
export default function ConsentField({ checked, onChange, disabled = false }) {
  return (
    <div className="consent-field">
      <p className="consent-notice">
        <Eye size={18} aria-hidden="true" />
        <span>{CONSENT_TEXT}</span>
      </p>
      <label className="checkbox consent-check">
        <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} disabled={disabled} />
        I agree to this recording being stored and analysed.
      </label>
    </div>
  );
}
