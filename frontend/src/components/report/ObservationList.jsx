import { Play } from 'lucide-react';
import { formatClock } from '../../lib/report';

// Timestamped observations (FR9.5, FR9.6): number, "mm:ss · text", and a play
// control that opens the recording there. Disabled, with the reason, once the
// recording has been deleted.
export default function ObservationList({ observations, onPlay, disabledReason, playing }) {
  if (!observations.length) {
    return <p className="muted">Nothing stood out enough to point to a moment. Your key metrics are below.</p>;
  }
  return (
    <>
      {disabledReason && <p className="small muted observation-note">{disabledReason}</p>}
      <ol className="observation-list">
        {observations.map((o, i) => {
          const time = formatClock(o.t);
          return (
            <li key={`${o.t}-${o.type}`} className={playing === i ? 'playing' : undefined}>
              <span className="observation-number" aria-hidden="true">{i + 1}</span>
              <p><span className="observation-time">{time}</span> · {o.text}</p>
              <button type="button" className="icon-button observation-play" onClick={() => onPlay(o, i)}
                disabled={Boolean(disabledReason)} aria-label={`Play from ${time}`}>
                <Play size={16} aria-hidden="true" />
              </button>
            </li>
          );
        })}
      </ol>
    </>
  );
}
