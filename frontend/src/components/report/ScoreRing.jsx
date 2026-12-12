// The speech score as a ring (M9 Analysis summary). The number is the label;
// the ring only shows it.
export default function ScoreRing({ score, size = 84, label = 'Speech score' }) {
  const stroke = 6;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const value = score == null ? 0 : Math.max(0, Math.min(100, score));
  return (
    <div className="score-ring" style={{ width: size, height: size }} role="img"
      aria-label={score == null ? `${label} unavailable` : `${label} ${Math.round(score)} out of 100`}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--primary-soft)" strokeWidth={stroke} />
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--primary)" strokeWidth={stroke}
          strokeLinecap="round" strokeDasharray={`${(value / 100) * c} ${c}`}
          transform={`rotate(-90 ${size / 2} ${size / 2})`} />
      </svg>
      <span aria-hidden="true">{score == null ? '–' : Math.round(score)}</span>
    </div>
  );
}
