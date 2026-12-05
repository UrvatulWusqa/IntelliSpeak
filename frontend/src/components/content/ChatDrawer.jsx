import { useEffect, useRef } from 'react';

const FOCUSABLE = 'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), '
  + 'select:not([disabled]), [tabindex]:not([tabindex="-1"])';

// The AI chat as a drawer from the right, below 1,024 px (M2-4). A modal
// <dialog> keeps focus inside, closes on Esc and dims the page behind it; on
// close, focus goes back to the control that opened it (`returnFocus`). Tab
// wraps around inside it, rather than leaving for the browser's own controls.
export default function ChatDrawer({ open, onClose, returnFocus, children }) {
  const ref = useRef(null);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return undefined;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) {
      dialog.close();
      returnFocus?.current?.focus();
    }
    return undefined;
  }, [open, returnFocus]);

  // Leaving drawer mode while open (window widened): close the modal so the
  // page isn't left inert.
  useEffect(() => () => ref.current?.open && ref.current.close(), []);

  const wrapTab = (e) => {
    const dialog = ref.current;
    if (e.key !== 'Tab' || e.target.closest('dialog') !== dialog) return; // not inside a nested dialog
    const items = [...dialog.querySelectorAll(FOCUSABLE)]
      .filter((el) => el.getClientRects().length && el.closest('dialog') === dialog);
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };

  return (
    <dialog ref={ref} className="chat-drawer" aria-label="Refine with AI"
      onCancel={(e) => {
        if (e.target !== e.currentTarget) return; // Esc in a dialog inside the drawer
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => e.target === e.currentTarget && onClose()} onKeyDown={wrapTab}>
      {open && children}
    </dialog>
  );
}
