import { describe, expect, it } from 'vitest';
import { addExchange, messagesLeft, proposalView, quote, selectionFrom, setProposalState } from './refine';

describe('selectionFrom', () => {
  it('reads the selected text with UTF-16 offsets', () => {
    const value = 'Hi 👋 there friend';
    expect(selectionFrom({ value, selectionStart: 6, selectionEnd: 11 })).toEqual({ start: 6, end: 11, text: 'there' });
  });
  it('ignores an empty or blank selection', () => {
    expect(selectionFrom({ value: 'abc', selectionStart: 1, selectionEnd: 1 })).toBeNull();
    expect(selectionFrom({ value: 'a   b', selectionStart: 1, selectionEnd: 4 })).toBeNull();
    expect(selectionFrom(null)).toBeNull();
  });
});

describe('quote', () => {
  it('collapses whitespace and shortens', () => {
    expect(quote('One\n two')).toBe('One two');
    expect(quote('x'.repeat(70), 10)).toBe(`${'x'.repeat(9)}…`);
  });
});

describe('proposalView', () => {
  const msg = (state, field = 'script') => ({ proposal: { field }, proposal_state: state });
  it('only a pending proposal can be applied', () => {
    expect(proposalView(msg('pending'))).toEqual({ label: 'Script', actionable: true, note: null });
    expect(proposalView(msg('applied', 'title'))).toMatchObject({ label: 'Title', actionable: false, note: 'Applied' });
    expect(proposalView(msg('discarded', 'bullets'))).toMatchObject({ label: 'On the slide', note: 'Discarded' });
    expect(proposalView(msg('stale')).note).toMatch(/changed/);
  });
});

describe('addExchange', () => {
  const old = { id: 'a', proposal: { field: 'title' }, proposal_state: 'pending' };
  const user = { id: 'u', role: 'user' };
  it('a new proposal closes older pending ones', () => {
    const next = addExchange([old], user, { id: 'r', proposal: { field: 'script' }, proposal_state: 'pending' });
    expect(next.map((m) => m.proposal_state ?? null)).toEqual(['discarded', null, 'pending']);
  });
  it('a question leaves them open', () => {
    const next = addExchange([old], user, { id: 'r', proposal: null, proposal_state: null });
    expect(next[0].proposal_state).toBe('pending');
  });
  it('sets one message state', () => {
    expect(setProposalState([old], 'a', 'applied')[0].proposal_state).toBe('applied');
  });
});

describe('messagesLeft', () => {
  it('pluralises and waits for usage', () => {
    expect(messagesLeft(12)).toBe('12 messages left today');
    expect(messagesLeft(1)).toBe('1 message left today');
    expect(messagesLeft(null)).toBeNull();
  });
});
