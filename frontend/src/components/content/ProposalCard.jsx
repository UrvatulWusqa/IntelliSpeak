import { CircleCheck } from 'lucide-react';
import { proposalView } from '../../lib/refine';

// One AI reply with its proposed change shown as before and after (FR2.4.4,
// FR2.4.5). Apply and Discard only while the proposal is pending.
export default function ProposalCard({ message, busy, onApply, onDiscard }) {
  const view = proposalView(message);
  const { before, after } = message.proposal;
  return (
    <div className="proposal">
      <p className="small muted proposal-label">Proposed change · {view.label}</p>
      <p className="proposal-text">
        <del aria-label={`Before: ${before}`}>{before}</del>
        <ins aria-label={`After: ${after}`}>{after}</ins>
      </p>
      {view.actionable ? (
        <div className="proposal-actions">
          <button type="button" className="btn btn-primary btn-sm" onClick={onApply} disabled={busy}>
            {busy === 'apply' ? 'Applying…' : 'Apply'}
          </button>
          <button type="button" className="btn btn-outline btn-sm" onClick={onDiscard} disabled={busy}>
            {busy === 'discard' ? 'Discarding…' : 'Discard'}
          </button>
        </div>
      ) : (
        <p className={`small proposal-note ${message.proposal_state}`}>
          {message.proposal_state === 'applied' && <CircleCheck size={14} aria-hidden="true" />} {view.note}
        </p>
      )}
    </div>
  );
}
