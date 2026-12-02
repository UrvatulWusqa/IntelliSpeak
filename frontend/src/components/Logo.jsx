// The IntelliSpeak mark from the mockups: a small sound-wave in the brand colour.
export function LogoMark({ size = 28 }) {
  const bars = [
    [2, 11, 10],
    [7, 6, 20],
    [12, 2, 28],
    [17, 6, 20],
    [22, 11, 10],
  ];
  return (
    <svg width={size} height={size} viewBox="0 0 24 32" aria-hidden="true" focusable="false">
      {bars.map(([x, y, h]) => (
        <rect key={x} x={x - 1.25} y={y} width="2.5" height={h} rx="1.25" fill="currentColor" />
      ))}
    </svg>
  );
}

export default function Logo({ tagline = false }) {
  return (
    <div className="logo">
      <div className="logo-row">
        <span className="logo-mark"><LogoMark /></span>
        <span className="logo-text">IntelliSpeak</span>
      </div>
      {tagline && <p className="logo-tagline">Speak Better. Grow Faster.</p>}
    </div>
  );
}
