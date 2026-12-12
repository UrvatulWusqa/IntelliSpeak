import { useState } from 'react';
import useElementWidth from '../../hooks/useElementWidth';
import { paceBars } from '../../lib/report';

const HEIGHT = 170;
const AXIS = 22;

// Rounded top, square base: the data end is the top of the bar.
function barPath(x, y, w, h) {
  const r = Math.min(4, w / 2, h);
  return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
}

// Pace throughout your talk (FR9.7): one bar per segment, the fastest in the
// primary colour, the reading under the title, a hover label per bar and a
// hidden table with the same numbers for screen readers.
export default function PaceChart({ segments, fastest, reading }) {
  const [ref, width] = useElementWidth();
  const [hover, setHover] = useState(null);
  const { bars, ticks } = paceBars(segments, fastest);
  const plot = HEIGHT - AXIS;
  const slot = bars.length ? width / bars.length : 0;
  const gap = Math.max(2, Math.min(12, slot * 0.2));
  const barW = Math.max(1, slot - gap);
  const shown = hover != null ? bars[hover] : null;
  return (
    <div className="pace-chart">
      {reading && <p className="muted pace-reading">{reading}</p>}
      {bars.length ? (
        <div className="pace-plot" ref={ref} onMouseLeave={() => setHover(null)}>
          {width > 0 && (
            <svg width={width} height={HEIGHT} aria-hidden="true">
              <line x1={0} x2={width} y1={plot + 0.5} y2={plot + 0.5} className="pace-baseline" />
              {bars.map((b) => {
                const h = Math.max(2, b.height * (plot - 8));
                const x = b.i * slot + gap / 2;
                return (
                  <g key={b.i} onMouseEnter={() => setHover(b.i)}>
                    <rect x={b.i * slot} y={0} width={slot} height={plot} fill="transparent" />
                    <path d={barPath(x, plot - h, barW, h)}
                      className={`pace-bar${b.fastest ? ' fastest' : ''}${hover === b.i ? ' hovered' : ''}`} />
                  </g>
                );
              })}
              {ticks.map((t, i) => (
                <text key={t + i} x={[0, width / 2, width][i]} y={HEIGHT - 4} className="pace-tick"
                  textAnchor={['start', 'middle', 'end'][i]}>{t}</text>
              ))}
            </svg>
          )}
          {shown && (
            <div className="pace-tooltip" style={{ left: Math.min(Math.max(shown.i * slot + slot / 2, 70), width - 70) }}>
              <strong>{shown.wpm} wpm</strong>
              <span>{shown.range}{shown.fastest ? ' · fastest' : ''}</span>
            </div>
          )}
        </div>
      ) : (
        <p className="muted">There wasn’t enough speech to chart your pace.</p>
      )}
      {bars.length > 0 && (
        <table className="sr-only">
          <caption>Pace by section</caption>
          <thead><tr><th scope="col">Section</th><th scope="col">Words per minute</th></tr></thead>
          <tbody>
            {bars.map((b) => (
              <tr key={b.i}><th scope="row">{b.range}{b.fastest ? ' (fastest)' : ''}</th><td>{b.wpm}</td></tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
