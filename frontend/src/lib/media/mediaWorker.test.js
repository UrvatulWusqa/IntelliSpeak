import { describe, expect, it, vi } from 'vitest';
import { createMediaWorker } from './mediaWorker';

function fakeWorker() {
  const w = { sent: [], terminate: vi.fn(), postMessage(m) { w.sent.push(m); } };
  w.reply = (data) => w.onmessage({ data });
  return w;
}

describe('media worker client', () => {
  it('matches replies to jobs and passes progress on', async () => {
    const w = fakeWorker();
    const client = createMediaWorker(() => w);
    const progress = [];
    const a = client.run('audio', { file: 'f' }, (p) => progress.push(p));
    const b = client.run('probe', { file: 'g' });
    expect(w.sent).toEqual([{ id: 1, type: 'audio', file: 'f' }, { id: 2, type: 'probe', file: 'g' }]);
    w.reply({ id: 2, type: 'result', value: { duration: 3 } });
    w.reply({ id: 1, type: 'progress', value: 0.4 });
    w.reply({ id: 1, type: 'error', code: 'no_audio', detail: 'x' });
    await expect(b).resolves.toEqual({ duration: 3 });
    await expect(a).rejects.toMatchObject({ code: 'no_audio' });
    expect(progress).toEqual([0.4]);
  });

  it('creates the worker once and rejects pending jobs on terminate', async () => {
    const make = vi.fn(fakeWorker);
    const client = createMediaWorker(make);
    const a = client.run('probe', {});
    client.run('probe', {}).catch(() => {});
    expect(make).toHaveBeenCalledTimes(1);
    const w = make.mock.results[0].value;
    client.terminate();
    expect(w.terminate).toHaveBeenCalled();
    await expect(a).rejects.toMatchObject({ code: 'aborted' });
  });

  it('fails pending jobs when the worker crashes', async () => {
    const w = fakeWorker();
    const client = createMediaWorker(() => w);
    const a = client.run('probe', {});
    w.onerror({ preventDefault() {} });
    await expect(a).rejects.toMatchObject({ code: 'unreadable' });
  });
});
