import LinesField from './LinesField';
import { LIMITS } from '../../lib/slideLayouts';

function TextInput({ id, label, value, max, onChange, hint, multiline = false }) {
  const Tag = multiline ? 'textarea' : 'input';
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <Tag id={id} value={value || ''} maxLength={max} rows={multiline ? 2 : undefined}
        onChange={(e) => onChange(e.target.value)} aria-describedby={hint ? `${id}-hint` : undefined} />
      {hint && <p className="field-hint" id={`${id}-hint`}>{hint}</p>}
    </div>
  );
}

function Column({ side, label, column, onChange }) {
  const col = column || { heading: '', items: [] };
  return (
    <fieldset className="column-fields">
      <legend className="field-label">{label}</legend>
      <TextInput id={`${side}-heading`} label="Heading" value={col.heading} max={LIMITS.heading}
        onChange={(heading) => onChange({ ...col, heading })} />
      <LinesField id={`${side}-items`} label="Items, one per line" value={col.items} maxLines={3} maxLength={LIMITS.item}
        rows={3} onChange={(items) => onChange({ ...col, items })} />
    </fieldset>
  );
}

// The fields of the current layout, under the preview (spec 8.2, FR2.9.3).
// Points and section slides use the title and bullets only.
export default function LayoutFields({ layout, data, onChange, defaults = {} }) {
  const d = data || {};
  const set = (field) => (value) => onChange({ ...d, [field]: value });
  switch (layout) {
    case 'title':
      return (
        <TextInput id="lf-subtitle" label="Subtitle" value={d.subtitle} max={LIMITS.subtitle} onChange={set('subtitle')}
          hint={defaults.subtitle ? `Left empty, it shows “${defaults.subtitle}”.` : undefined} />
      );
    case 'two_column':
      return (
        <div className="grid-2 two-column-fields">
          <Column side="left" label="Left card" column={d.left} onChange={set('left')} />
          <Column side="right" label="Right card" column={d.right} onChange={set('right')} />
        </div>
      );
    case 'statement':
      return (
        <>
          <TextInput id="lf-quote" label="Key message" value={d.quote} max={LIMITS.quote} onChange={set('quote')} multiline />
          <TextInput id="lf-label" label="Small label (optional)" value={d.label} max={LIMITS.label} onChange={set('label')} />
        </>
      );
    case 'closing':
      return (
        <div className="grid-2 form-grid">
          <TextInput id="lf-cta" label="Call to action" value={d.cta} max={LIMITS.cta} onChange={set('cta')} />
          <TextInput id="lf-signoff" label="Sign-off" value={d.sign_off} max={LIMITS.sign_off} onChange={set('sign_off')}
            hint="Left empty, it shows “Thank you · Questions?”." />
        </div>
      );
    default:
      return null;
  }
}
