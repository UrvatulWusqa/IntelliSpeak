import { readFileSync } from 'node:fs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WORD_LISTS_TIMEOUT_MS, briefWordsState, checkTopic, loadBriefWords } from './briefRules';

// When the word lists don't load (an error, or more than 5 seconds), the brief is
// checked without them and the server's checks decide (FR2.2.1). Its own file, so
// the lists start unloaded.
const texts = () => ['english.txt', 'roman_urdu.txt', 'stopwords.txt']
  .map((name) => readFileSync(new URL(`./briefWords/${name}`, import.meta.url), 'utf-8'));

afterEach(() => vi.useRealTimers());

describe('without the word lists', () => {
  it('can not check a brief before loading has been tried', () => {
    expect(briefWordsState()).toBe('loading');
    expect(() => checkTopic('Climate change in Pakistan')).toThrow(/loadBriefWords/);
  });

  it('checks without them after a loading error', async () => {
    await expect(loadBriefWords({ load: () => Promise.reject(new Error('offline')) })).resolves.toBe(false);
    expect(briefWordsState()).toBe('unavailable');
    // The checks that need the lists are skipped: the server decides.
    expect(checkTopic('Dalloway zdfsew')).toBeNull();
    expect(checkTopic('Web3 and money')).toBeNull();
    // The rest still run.
    expect(checkTopic('asdfgh')).toBe('topic_gibberish');
    expect(checkTopic('aaaaaa bbbbbb')).toBe('topic_repeats');
    expect(checkTopic('123 456')).toBe('topic_needs_words');
    expect(checkTopic('a123$ b45%')).toBe('topic_gibberish');
  });

  it('reads lists with CRLF line ends', async () => {
    vi.resetModules(); // a fresh copy of the rules, with no lists loaded
    const fresh = await import('./briefRules');
    const crlf = texts().map((t) => t.replace(/\n/g, '\r\n'));
    await expect(fresh.loadBriefWords({ load: () => Promise.resolve(crlf) })).resolves.toBe(true);
    expect(fresh.checkTopic('Climate change in Pakistan')).toBeNull();
    expect(fresh.checkTopic('Dalloway zdfsew')).toBe('topic_unrecognised');
  });

  it('gives up after the timeout, and uses the lists if they arrive later', async () => {
    vi.useFakeTimers();
    let arrive;
    const late = new Promise((resolve) => { arrive = resolve; });
    const result = loadBriefWords({ load: () => late });
    await vi.advanceTimersByTimeAsync(WORD_LISTS_TIMEOUT_MS);
    await expect(result).resolves.toBe(false);
    expect(WORD_LISTS_TIMEOUT_MS).toBe(5000);
    expect(briefWordsState()).toBe('unavailable');

    arrive(texts());
    await vi.runAllTimersAsync();
    expect(briefWordsState()).toBe('ready');
    expect(checkTopic('Dalloway zdfsew')).toBe('topic_unrecognised');
  });
});
