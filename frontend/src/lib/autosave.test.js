import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createAutosaver } from './autosave';

describe('createAutosaver', () => {
  let saves;
  let statuses;
  let fail;
  let saver;

  beforeEach(() => {
    vi.useFakeTimers();
    saves = [];
    statuses = [];
    fail = 0;
    saver = createAutosaver({
      save: async (key, value) => {
        if (fail > 0) {
          fail -= 1;
          throw new Error('offline');
        }
        saves.push([key, value]);
      },
      onStatus: (s) => statuses.push(s),
    });
  });

  afterEach(() => vi.useRealTimers());

  it('waits one second after the last change and saves only the newest value', async () => {
    saver.change('s1:title', 'A');
    await vi.advanceTimersByTimeAsync(600);
    saver.change('s1:title', 'AB');
    await vi.advanceTimersByTimeAsync(999);
    expect(saves).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    expect(saves).toEqual([['s1:title', 'AB']]);
    expect(statuses).toEqual(['saving', 'saved']);
    expect(saver.hasUnsaved()).toBe(false);
  });

  it('keeps keys separate', async () => {
    saver.change('s1:title', 'One');
    saver.change('s2:title', 'Two');
    await vi.advanceTimersByTimeAsync(1000);
    expect(saves).toEqual([['s1:title', 'One'], ['s2:title', 'Two']]);
  });

  it('flush sends waiting changes at once', async () => {
    saver.change('s1:title', 'Now');
    await saver.flush();
    expect(saves).toEqual([['s1:title', 'Now']]);
    await vi.advanceTimersByTimeAsync(5000);
    expect(saves).toHaveLength(1); // the debounce timer was cleared
  });

  it('retries after 2, 4 and 8 seconds, then reports an error and keeps the value', async () => {
    fail = 4;
    saver.change('s1:title', 'Kept');
    await vi.advanceTimersByTimeAsync(1000);
    expect(saver.status).toBe('retrying');
    await vi.advanceTimersByTimeAsync(2000 + 4000);
    expect(saves).toEqual([]);
    await vi.advanceTimersByTimeAsync(8000);
    expect(saver.status).toBe('error');
    expect(saver.hasUnsaved()).toBe(true);
    await saver.flush(); // back online
    expect(saves).toEqual([['s1:title', 'Kept']]);
    expect(saver.status).toBe('saved');
  });

  it('a retry succeeds without losing the value', async () => {
    fail = 1;
    saver.change('s1:title', 'Second time lucky');
    await vi.advanceTimersByTimeAsync(1000 + 2000);
    expect(saves).toEqual([['s1:title', 'Second time lucky']]);
    expect(saver.status).toBe('saved');
  });

  it('a newer change replaces a failed one instead of retrying it', async () => {
    fail = 1;
    saver.change('s1:title', 'Old');
    await vi.advanceTimersByTimeAsync(1000);
    saver.change('s1:title', 'New');
    await vi.advanceTimersByTimeAsync(10_000);
    expect(saves).toEqual([['s1:title', 'New']]);
  });

  it('cancel drops a waiting change', async () => {
    saver.change('s1:title', 'Never');
    saver.cancel('s1:title');
    await vi.advanceTimersByTimeAsync(2000);
    expect(saves).toEqual([]);
    expect(saver.hasUnsaved()).toBe(false);
  });

  it('cancel with no key drops every waiting and failed change', async () => {
    fail = 4;
    saver.change('s1:title', 'Failed');
    await vi.advanceTimersByTimeAsync(1000 + 2000 + 4000 + 8000);
    saver.change('s2:title', 'Waiting');
    saver.cancel();
    await vi.advanceTimersByTimeAsync(5000);
    expect(saves).toEqual([]);
    expect(saver.hasUnsaved()).toBe(false);
  });

  it('flush waits for a write that is already under way', async () => {
    let release;
    const slow = createAutosaver({
      save: (key, value) => new Promise((resolve) => { release = () => { saves.push([key, value]); resolve(); }; }),
    });
    slow.change('s1:title', 'Slow');
    await vi.advanceTimersByTimeAsync(1000); // the write has started
    let flushed = false;
    const done = slow.flush().then(() => { flushed = true; });
    await vi.advanceTimersByTimeAsync(0);
    expect(flushed).toBe(false);
    release();
    await done;
    expect(saves).toEqual([['s1:title', 'Slow']]);
    expect(slow.hasUnsaved()).toBe(false);
  });

  it('flush resolves even when the write fails, leaving it unsaved', async () => {
    fail = 1;
    saver.change('s1:title', 'Offline');
    await saver.flush();
    expect(saver.hasUnsaved()).toBe(true);
    expect(saver.status).toBe('retrying'); // a fresh change still gets its retries
  });
});
