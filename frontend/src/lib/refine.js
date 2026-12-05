// AI chat helpers (spec 6.4, FR2.4). Kept out of the components so they can be tested.

export const MAX_MESSAGE = 500;
export const QUICK_PROMPTS = ['Make it shorter', 'Simpler words', 'Fix grammar'];
export const PANEL_KEY = 'intellispeak.refineOpen';

// The script text the user has selected, with offsets as the textarea counts
// them (UTF-16), or null when nothing is selected.
export function selectionFrom(textarea) {
  if (!textarea) return null;
  const { selectionStart: start, selectionEnd: end, value } = textarea;
  if (start == null || end == null || end <= start) return null;
  const text = value.slice(start, end);
  return text.trim() ? { start, end, text } : null;
}

// A short quote for chips and bubbles: "Think about bed. One video…"
export function quote(text, max = 60) {
  const clean = (text || '').replace(/\s+/g, ' ').trim();
  return clean.length > max ? `${clean.slice(0, max - 1).trimEnd()}…` : clean;
}

const FIELD_LABEL = { title: 'Title', bullets: 'On the slide', script: 'Script' };

// How a proposal card shows for its state.
export function proposalView(message) {
  const state = message.proposal_state;
  return {
    label: FIELD_LABEL[message.proposal?.field] ?? 'Change',
    actionable: state === 'pending',
    note: {
      applied: 'Applied',
      discarded: 'Discarded',
      stale: 'This part of the script has changed. Ask again.',
    }[state] ?? null,
  };
}

// Adds a saved exchange to the list. A new proposal closes older pending ones,
// as the server does (agreed in Phase 6).
export function addExchange(messages, userMessage, reply) {
  const closed = reply.proposal
    ? messages.map((m) => (m.proposal_state === 'pending' ? { ...m, proposal_state: 'discarded' } : m))
    : messages;
  return [...closed, userMessage, reply];
}

export function setProposalState(messages, id, state) {
  return messages.map((m) => (m.id === id ? { ...m, proposal_state: state } : m));
}

// "12 messages left today", or null before usage loads.
export function messagesLeft(left) {
  if (left === null || left === undefined) return null;
  return `${left} ${left === 1 ? 'message' : 'messages'} left today`;
}
