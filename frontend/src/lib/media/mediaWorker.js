// A promise wrapper around the media worker: run('audio', { file }, onProgress).
// terminate() stops any work in progress (Cancel) and rejects what's pending.

export class MediaError extends Error {
  constructor(code, detail = '') {
    super(detail || code);
    this.code = code;
  }
}

export function createMediaWorker(
  makeWorker = () => new Worker(new URL('./prepareRecording.worker.js', import.meta.url), { type: 'module' }),
) {
  let worker = null;
  let nextId = 1;
  const pending = new Map();

  const ensure = () => {
    if (worker) return worker;
    worker = makeWorker();
    worker.onmessage = ({ data }) => {
      const job = pending.get(data.id);
      if (!job) return;
      if (data.type === 'progress') {
        job.onProgress?.(data.value);
        return;
      }
      pending.delete(data.id);
      if (data.type === 'result') job.resolve(data.value);
      else job.reject(new MediaError(data.code, data.detail));
    };
    worker.onerror = (event) => {
      event.preventDefault?.();
      for (const job of pending.values()) job.reject(new MediaError('unreadable', 'worker error'));
      pending.clear();
    };
    return worker;
  };

  return {
    run(type, payload, onProgress) {
      const id = nextId++;
      return new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject, onProgress });
        ensure().postMessage({ id, type, ...payload });
      });
    },
    terminate() {
      worker?.terminate();
      worker = null;
      for (const job of pending.values()) job.reject(new MediaError('aborted'));
      pending.clear();
    },
  };
}
