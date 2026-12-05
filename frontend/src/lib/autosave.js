// Debounced saving with retries (spec 6.5), independent of React so it can be
// tested with fake timers. Each key (for example "slide-id:title") keeps only
// its newest value: last write wins.
//
// status: 'idle' | 'saving' | 'saved' | 'retrying' | 'error'
//   saving   - a change is waiting for the debounce or being written
//   retrying - a write failed; trying again after 2, 4 and 8 seconds
//   error    - every retry failed; the value is kept and sent with the next change or flush

export function createAutosaver({ save, delay = 1000, retryDelays = [2000, 4000, 8000], onStatus = () => {} }) {
  const waiting = new Map(); // key -> { value, timer, attempt }
  const writing = new Set();
  const failed = new Map(); // key -> value, after the last retry
  const inFlight = new Set(); // write promises, so flush can wait for them
  let status = 'idle';

  function setStatus(next) {
    if (next !== status) {
      status = next;
      onStatus(next);
    }
  }

  function refresh() {
    const retrying = [...waiting.values()].some((w) => w.attempt > 0);
    if (failed.size && !waiting.size && !writing.size) setStatus('error');
    else if (retrying) setStatus('retrying');
    else if (waiting.size || writing.size) setStatus('saving');
    else setStatus(status === 'idle' ? 'idle' : 'saved');
  }

  function queue(key, value, wait, attempt) {
    clearTimeout(waiting.get(key)?.timer);
    const timer = setTimeout(() => write(key), wait);
    waiting.set(key, { value, timer, attempt });
  }

  function write(key) {
    const promise = send(key);
    inFlight.add(promise);
    promise.finally(() => inFlight.delete(promise));
    return promise;
  }

  async function send(key) {
    const entry = waiting.get(key);
    if (!entry) return;
    clearTimeout(entry.timer);
    waiting.delete(key);
    writing.add(key);
    refresh();
    try {
      await save(key, entry.value);
      failed.delete(key);
    } catch {
      // A newer change for this key replaces the failed one; otherwise retry it.
      if (!waiting.has(key)) {
        if (entry.attempt < retryDelays.length) queue(key, entry.value, retryDelays[entry.attempt], entry.attempt + 1);
        else failed.set(key, entry.value);
      }
    } finally {
      writing.delete(key);
      refresh();
    }
  }

  return {
    change(key, value) {
      failed.delete(key);
      queue(key, value, delay, 0);
      refresh();
    },
    // Sends everything now (slide change, page hide, before an AI request) and
    // resolves once every write, including ones already under way, has ended.
    // It never rejects: check hasUnsaved() afterwards.
    flush() {
      for (const [key, value] of failed) queue(key, value, 0, retryDelays.length);
      failed.clear();
      return Promise.all([...[...waiting.keys()].map(write), ...inFlight]);
    },
    // Drops a waiting change, e.g. after the server replaced the field. With no
    // key, drops every waiting change (the whole outline is being replaced).
    cancel(key) {
      const keys = key === undefined ? [...waiting.keys(), ...failed.keys()] : [key];
      for (const k of keys) {
        clearTimeout(waiting.get(k)?.timer);
        waiting.delete(k);
        failed.delete(k);
      }
      refresh();
    },
    hasUnsaved: () => waiting.size > 0 || writing.size > 0 || failed.size > 0,
    get status() {
      return status;
    },
  };
}
