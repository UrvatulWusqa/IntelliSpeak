import { Alert } from '../FormField';
import { qualityNotes } from '../../lib/report';

// Audio quality warnings above the summary (spec 6.3, 8.3).
export default function QualityBanner({ quality }) {
  const notes = qualityNotes(quality);
  if (!notes.length) return null;
  return (
    <Alert kind="warning">
      <strong>Audio quality</strong>
      {notes.length === 1 ? <p className="quality-note">{notes[0]}</p> : (
        <ul className="quality-notes">{notes.map((n) => <li key={n}>{n}</li>)}</ul>
      )}
    </Alert>
  );
}
