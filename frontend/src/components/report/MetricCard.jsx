import EvidenceChip from './EvidenceChip';

// One Key metrics card (M9): label, value, evidence chip, and an optional
// detail line and note (the filler split, possible hesitations).
export default function MetricCard({ label, value, chip, detail, note }) {
  return (
    <li className="metric-card">
      <span className="metric-label">{label}</span>
      <strong className="metric-value">{value ?? '–'}</strong>
      {value == null ? <span className="small muted">Not measured</span> : detail && <span className="small muted">{detail}</span>}
      {value != null && <EvidenceChip kind={chip} />}
      {note && (
        <span className="metric-note small">
          {note.text} <EvidenceChip kind={note.chip} />
        </span>
      )}
    </li>
  );
}
