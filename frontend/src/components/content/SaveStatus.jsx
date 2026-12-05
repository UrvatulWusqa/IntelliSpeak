import { CircleAlert, CircleCheck, Loader2 } from 'lucide-react';

const TEXT = {
  saving: { icon: Loader2, text: 'Saving…', spin: true },
  saved: { icon: CircleCheck, text: 'Saved' },
  retrying: { icon: CircleAlert, text: 'Not saved, retrying', warn: true },
  error: { icon: CircleAlert, text: 'Not saved. Check your connection.', warn: true },
};

// Autosave state (spec 6.5), announced politely to screen readers.
export default function SaveStatus({ status }) {
  const entry = TEXT[status];
  return (
    <span className={`save-status ${entry?.warn ? 'warn' : ''}`} aria-live="polite">
      {entry && (
        <>
          <entry.icon size={14} aria-hidden="true" className={entry.spin ? 'spin' : undefined} /> {entry.text}
        </>
      )}
    </span>
  );
}
