import { describe, expect, it } from 'vitest';
import { checkPassword, passwordError } from './password';
import { formatHHMM } from './format';

describe('password rules', () => {
  it.each([
    ['', false],
    ['short1A', false],
    ['alllowercase1', false],
    ['ALLUPPERCASE1', false],
    ['NoDigitsHere', false],
    ['Good-pass1', true],
    [`A1${'a'.repeat(71)}`, false], // over 72 characters
  ])('%s → valid %s', (pw, valid) => {
    expect(checkPassword(pw).valid).toBe(valid);
  });

  it('explains what is wrong', () => {
    expect(passwordError('')).toBe('Password is required.');
    expect(passwordError('weak')).toMatch(/requirements/);
    expect(passwordError('Good-pass1')).toBe('');
  });
});

describe('cooldown format', () => {
  it('shows hours and minutes, rounding up', () => {
    expect(formatHHMM(12 * 3_600_000)).toBe('12:00');
    expect(formatHHMM(4 * 3_600_000 + 32 * 60_000)).toBe('04:32');
    expect(formatHHMM(1)).toBe('00:01');
  });
});
