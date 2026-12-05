import { useEffect, useRef, useState } from 'react';

// A "more options" button with a small menu; closes on a click outside or Esc.
// items: [{ label, icon: Icon, onSelect, disabled }]
export default function MoreMenu({ label, icon: Icon, items, disabled = false, className = 'icon-button', buttonRef }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const close = (e) => ref.current && !ref.current.contains(e.target) && setOpen(false);
    const onKey = (e) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  return (
    <div className="popover-anchor" ref={ref}>
      <button type="button" ref={buttonRef} className={className} aria-haspopup="menu" aria-expanded={open} disabled={disabled}
        aria-label={label} onClick={() => setOpen((o) => !o)}>
        <Icon size={16} aria-hidden="true" />
      </button>
      {open && (
        <div className="popover menu outline-menu" role="menu">
          {items.map((item) => (
            <button key={item.label} type="button" role="menuitem" disabled={item.disabled}
              className={item.danger ? 'menu-danger' : undefined}
              onClick={() => { setOpen(false); item.onSelect(); }}>
              {item.icon && <item.icon size={16} aria-hidden="true" />} {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
