import { formatResetTime } from '../../lib/errorMessages';
import { remaining } from '../../hooks/useUsage';

const NOUN = { generation: 'AI generations', refine: 'refine messages' };

// "Uses 1 of N AI generations left today", or the reset time once none are
// left (FR2.8.4). Shows nothing until usage has loaded.
export default function UsageHint({ usage, bucket = 'generation', id }) {
  const left = remaining(usage, bucket);
  if (left === null) return <span id={id} className="small muted" />;
  if (left === 0) {
    return (
      <span id={id} className="small usage-out">
        You’ve used today’s {NOUN[bucket]}. They reset at {formatResetTime(usage[bucket].resets_at)}.
      </span>
    );
  }
  return <span id={id} className="small muted">Uses 1 of {left} {NOUN[bucket]} left today</span>;
}
