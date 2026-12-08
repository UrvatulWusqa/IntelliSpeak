// Says whether a number was measured directly or estimated (FR9.3).
export default function EvidenceChip({ kind = 'Measured' }) {
  return <span className={`evidence-chip ${kind === 'Estimated' ? 'estimated' : ''}`}>{kind}</span>;
}
